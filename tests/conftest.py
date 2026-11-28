"""Test setup: a throwaway database per test and a fake model, so tests are free and repeatable.

Environment variables are set BEFORE the app is imported, so the real .env (real key, real
database) is never used: python-dotenv doesn't override variables that are already set.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["DATABASE_PATH"] = str(Path(tempfile.mkdtemp()) / "test.db")
os.environ["OPENROUTER_API_KEY"] = "test-key-not-real"
os.environ["SESSION_SECRET"] = "test-secret"
os.environ["REGISTRATION_OPEN"] = "1"

import pytest  # noqa: E402

from app import db, learn, llm  # noqa: E402


class FakeModel:
    """Stands in for OpenRouter. Picks a canned reply by looking at the system prompt."""

    def __init__(self):
        self.calls = []
        self.replies = {}

    def __call__(self, system, prompt, max_tokens, timeout, json_mode):
        self.calls.append({"system": system, "prompt": prompt, "max_tokens": max_tokens})
        for key, reply in self.replies.items():
            if key in system:
                return reply(prompt) if callable(reply) else reply
        if "flashcards" in system:
            return json.dumps({"cards": [
                {"question": "Why use a semantic cache?", "answer": "To skip LLM calls for repeated questions.", "start_seconds": 60},
                {"question": "What must never be cached?", "answer": "Live prices and user-specific actions.", "start_seconds": None},
                {"question": "Why use a semantic cache?", "answer": "duplicate, should be dropped", "start_seconds": 5},
            ]})
        if "learning paths" in system:
            return json.dumps({"intro": "From basics to advanced.", "gaps": "",
                               "steps": [{"source": 2, "level": "beginner", "why": "start", "learn": "a"},
                                         {"source": 1, "level": "advanced", "why": "then", "learn": "b"}]})
        if "infographics" in system:
            return json.dumps({
                "headline": "Production LLM systems need more than an API call",
                "big_idea": "Wrap the model with gateways, caches and guardrails.",
                "stats": [{"value": "50,000", "label": "requests per day"}, {"value": "7 days", "label": "made up number"}],
                "sections": [{"icon": "🛡️", "title": "Guardrails", "text": "Block prompt injection."},
                             {"icon": "⚡", "title": "Semantic cache", "text": "Skip repeated calls."},
                             {"icon": "🔁", "title": "Fallbacks", "text": "Switch provider on outages."}],
                "flow": {"title": "Request path", "steps": [{"label": "Gateway"}, {"label": "Cache"}, {"label": "LLM"}]},
                "compare": None,
                "takeaways": ["Cap tokens", "Cache FAQs", "Monitor P95"]})
        if "weekly digest" in system:
            return "# Your week in Video Vault\n\nYou saved [S1].\n\n## What to watch next\n- [S1, S2]"
        if "This is a research paper" in prompt:
            return json.dumps({"category": "LLM Breakthroughs", "subcategory": "Transformers", "brief": "A paper.",
                               "key_points": ["Problem", "Method", "Results: 41.8 BLEU", "Limits"], "sections": [],
                               "mentions": [], "tags": ["paper"], "detected_title": "Attention Is All You Need",
                               "detected_authors": "Ashish Vaswani, Noam Shazeer"})
        if "file videos" in system:
            return json.dumps({"category": "AI System Design", "subcategory": "Caching", "confidence": "high"})
        if "compare what a new source teaches" in system:
            # Default: the first new unit is already known (matches E1); everything else is new.
            return json.dumps({"labels": [{"n": 1, "label": "known", "match": "E1"}]})
        return json.dumps({"category": "AI System Design", "subcategory": "Caching", "brief": "b",
                           "key_points": ["k"], "sections": [], "mentions": [], "tags": ["t"],
                           "knowledge_units": [
                               {"concept": "semantic caching", "statement": "A semantic cache answers similar questions without an LLM call.",
                                "importance": 3, "start_seconds": 60},
                               {"concept": "cache invalidation", "statement": "Invalidate cached answers with change-data-capture events.",
                                "importance": 2, "start_seconds": 120}]})


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "vault.db"))
    db.init_db()
    return tmp_path / "vault.db"


@pytest.fixture()
def model(monkeypatch):
    fake = FakeModel()
    monkeypatch.setattr(llm, "_chat", fake)
    return fake


@pytest.fixture()
def user(fresh_db):
    return db.register_user("learner@example.com", "Learner", "scrypt$1$1$1$00$00")


def make_item(uid, title="A talk", category=None, watch="to_watch", duration=600, key_points=None, **extra):
    vid = (title.replace(" ", "") + "xxxxxxxxxxx")[:11]
    iid = db.create_item(uid, f"https://www.youtube.com/watch?v={vid}", "youtube", vid)
    fields = dict(title=title, channel="Chan", status="done", brief=f"About {title}", duration_seconds=duration,
                  key_points=key_points or ["point one", "point two"], sections=[], watch_status=watch)
    fields.update(extra)  # callers may override any field, e.g. sections or mentions
    if category:
        fields["category_id"] = db.ensure_category(uid, category)
    db.update_item(iid, **fields)
    return iid


@pytest.fixture()
def client(fresh_db, model, monkeypatch):
    """A signed-in test client. The weekly-digest background thread is switched off."""
    monkeypatch.setattr(learn, "run_digest_scheduler", lambda stop, every_seconds=3600: None)
    from fastapi.testclient import TestClient
    from app import main
    with TestClient(main.app) as c:
        r = c.post("/register", data={"name": "T", "email": "me@example.com", "password": "password123",
                                      "confirm": "password123"}, follow_redirects=False)
        assert r.status_code == 303
        c.uid = db.get_user_by_email("me@example.com")["id"]
        yield c
