"""Incremental learning: knowledge units, comparison with earlier items, scores, and the pages."""
import json

import pytest

from app import db, learn, novelty

from conftest import make_item


def U(statement, importance=2, concept=None, start=None):
    return {"concept": concept, "statement": statement, "importance": importance, "start_seconds": start}


def add(uid, title, units, category="AI System Design", watch="to_watch", **extra):
    iid = make_item(uid, title, category, watch=watch, **extra)
    novelty.save_units(uid, iid, units)
    return iid


# ---------- units and labels (pure) ----------

def test_clean_units_dedupes_clamps_and_checks_timestamps():
    out = novelty.clean_units([
        U("Semantic caches skip repeated LLM calls.", 5, "Semantic Caching", 30),
        U("semantic caches skip repeated llm calls.", 2),          # duplicate (case-insensitive)
        U("too short"),                                           # not a real idea
        U("Cache keys should include the tenant id.", 0, None, 9999),  # importance clamped, bad timestamp dropped
        "not a dict"], duration=600)
    assert [(u["statement"][:15], u["importance"], u["start_seconds"], u["concept"]) for u in out] == [
        ("Semantic caches", 3, 30, "semantic caching"), ("Cache keys shou", 1, None, None)]


def test_clean_labels_never_trusts_an_overlap_it_cannot_point_to():
    raw = [{"n": 1, "label": "known", "match": "E2"},
           {"n": 2, "label": "Builds-On", "match": "e1", "note": "adds numbers"},
           {"n": 3, "label": "known", "match": None},      # claims known but no evidence -> new
           {"n": 4, "label": "contradicts", "match": "E9"},  # match out of range -> new
           {"n": 5, "label": "banana", "match": "E1"},       # unknown label -> new
           {"n": 1, "label": "new"},                         # duplicate n ignored
           {"n": 99, "label": "known", "match": "E1"}]       # no such unit
    out = novelty.clean_labels(raw, n_new=6, n_existing=3)
    assert out[1] == {"label": "known", "match": 1, "note": None}
    assert out[2]["label"] == "builds_on" and out[2]["match"] == 0 and out[2]["note"] == "adds numbers"
    assert out[3]["label"] == out[4]["label"] == out[5]["label"] == "new"
    assert 6 not in out and 99 not in out  # unlabelled -> treated as new later


def test_notes_never_show_internal_reference_numbers():
    # Real case: "Calls semantic cache value dubious, unlike E3's positive framing"
    assert novelty.readable_note("Calls semantic cache value dubious, unlike E3's positive framing") == \
        "Calls semantic cache value dubious, unlike the earlier source's positive framing"
    assert novelty.readable_note("Adds numbers to E12 and N4") == "Adds numbers to the earlier source and the earlier source"
    assert novelty.readable_note("  ") is None


# ---------- scores (worked example) ----------

def test_score_math_worked_example():
    new = [
        {"importance": 3, "label": "new"},                                                   # 3 x 1.0
        {"importance": 2, "label": "builds_on"},                                             # 2 x 0.5
        {"importance": 1, "label": "known", "match_item_id": 7, "match_watch": "watched"},   # 1 x 0
        {"importance": 2, "label": "known", "match_item_id": 8, "match_watch": "to_watch"},  # 2 x 0.5 (saved, not learned)
        {"importance": 2, "label": "new", "user_known": 1},                                  # 2 x 0 (I already know this)
    ]
    existing = [{"importance": 3, "watch_status": "watched", "item_id": 7},   # 3 x 1.0
                {"importance": 2, "watch_status": "to_watch", "item_id": 8},  # 2 x 0.5
                {"importance": 1, "user_known": 1, "item_id": 9}]             # 1 x 1.0
    s = novelty.compute(new, existing)
    assert s["pct_new"] == 50          # (3 + 1 + 0 + 1 + 0) / 10
    assert s["topic_growth"] == 100    # 5 gained / 5 already held
    assert s["counts"] == {"new": 1, "builds_on": 1, "known": 3, "contradicts": 0}
    assert s["known_but_unwatched_items"] == [8] and s["earlier_items"] == 3


def test_first_item_in_a_topic_is_all_new_without_an_ai_call(user, model):
    iid = add(user, "First talk", [U("Idea one is about caching.", 3), U("Idea two is about routing.", 1)])
    assert novelty.ensure(user, iid)
    s = novelty.load(db.get_item(user, iid))
    assert s["pct_new"] == 100 and s["topic_growth"] is None
    assert not [c for c in model.calls if "compare what a new source" in c["system"]]


# ---------- comparison with earlier items ----------

def test_compares_only_with_earlier_items_in_the_same_topic_and_user(user, model):
    a = add(user, "Earlier same topic", [U("Semantic caching skips repeated LLM calls.", 3)], watch="watched")
    add(user, "Other topic", [U("Tennis forehand grips matter a lot.", 3)], category="Sports")
    other_user = db.register_user("other@example.com", "O", "scrypt$1$1$1$00$00")
    add(other_user, "Someone else's", [U("Private idea of another user here.", 3)])
    new = add(user, "New talk", [U("A semantic cache serves similar questions.", 3), U("Use CDC to invalidate caches.", 2)])
    add(user, "Saved later", [U("Something saved after the new talk.", 3)])
    novelty.ensure(user, new)
    prompt = next(c["prompt"] for c in model.calls if "compare what a new source" in c["system"])
    assert "Semantic caching skips repeated LLM calls." in prompt
    for absent in ("Tennis", "Private idea", "saved after"):
        assert absent not in prompt, absent
    units = novelty.units_for_item(user, new)
    first = next(u for u in units if u["statement"].startswith("A semantic cache"))
    assert first["label"] == "known" and first["match_item_id"] == a
    s = novelty.load(db.get_item(user, new))
    assert s["pct_new"] == 40 and s["topic_growth"] == 67  # 2 of 5 weight new; 2 gained / 3 held


def test_watching_an_earlier_item_and_i_already_know_update_scores(user, model):
    earlier = add(user, "Earlier", [U("Semantic caching skips repeated LLM calls.", 3)])  # saved, not watched
    new = add(user, "New", [U("A semantic cache serves similar questions.", 2), U("CDC invalidates caches.", 2)])
    novelty.ensure(user, new)
    assert novelty.load(db.get_item(user, new))["pct_new"] == 75     # known from an unwatched item counts half
    learn.set_watch(user, earlier, "watched")
    novelty.recalc_dependents(user, earlier)
    assert novelty.load(db.get_item(user, new))["pct_new"] == 50     # now truly known
    cdc = next(u for u in novelty.units_for_item(user, new) if u["statement"].startswith("CDC"))
    assert novelty.set_user_known(user, cdc["id"], True) == new
    assert novelty.load(db.get_item(user, new))["pct_new"] == 0
    other = db.register_user("x@example.com", "X", "scrypt$1$1$1$00$00")
    assert novelty.set_user_known(other, cdc["id"], False) is None   # not your unit


def test_candidates_keep_the_prompt_small_and_relevant():
    new = [U("Semantic cache invalidation with CDC events.")]
    existing = [{"id": i, "item_id": 1, "concept": None, "statement": f"Unrelated fact number {i} about tennis."}
                for i in range(200)]
    existing.append({"id": 999, "item_id": 2, "concept": "semantic cache", "statement": "Semantic cache invalidation rules."})
    picked = novelty.candidates(new, existing, limit=10)
    assert len(picked) == 10 and picked[0]["id"] == 999


def test_flashcards_skip_what_you_already_know(user, model):
    add(user, "Earlier", [U("Semantic caching skips repeated LLM calls.", 3)], watch="watched")
    new = add(user, "New", [U("A semantic cache serves similar questions.", 2), U("CDC invalidates caches.", 2)])
    novelty.ensure(user, new)
    learn.generate_cards(user, new)
    prompt = next(c["prompt"] for c in model.calls if "flashcards" in c["system"])
    assert "ALREADY KNOWS" in prompt and "A semantic cache serves similar questions." in prompt
    assert "- CDC invalidates caches." not in prompt.split("ALREADY KNOWS")[1]


def test_old_items_without_units_get_them_extracted(user, model):
    model.replies["break a talk, article or paper"] = json.dumps(
        {"knowledge_units": [U("Extracted idea from the transcript text.", 3)]})
    iid = make_item(user, "Old item", "AI System Design", transcript="[0:00:01] hello world")
    assert novelty.backfill(user) == 1
    assert [u["statement"] for u in novelty.units_for_item(user, iid)] == ["Extracted idea from the transcript text."]


# ---------- pages ----------

def test_item_page_card_chips_and_known_button(client, model):
    add(client.uid, "Earlier talk", [U("Semantic caching skips repeated LLM calls.", 3)], watch="watched")
    new = add(client.uid, "New talk", [U("A semantic cache serves similar questions.", 3, start=60),
                                       U("CDC invalidates caches.", 2, start=125)])
    client.post(f"/items/{new}/novelty")  # runs in the background task
    page = client.get(f"/items/{new}").text
    assert "new to you" in page and "Adds about <strong>+" in page and "Earlier talk" in page
    assert "Skip to the new parts" in page and "t=125s" in page and "I already know this" in page
    assert "🧠 40% new" in client.get("/").text
    unit = next(u for u in novelty.units_for_item(client.uid, new) if u["statement"].startswith("CDC"))
    r = client.post(f"/units/{unit['id']}/known", data={"known": "1"}, follow_redirects=False)
    assert r.headers["location"] == f"/items/{new}#novelty"
    assert novelty.load(db.get_item(client.uid, new))["pct_new"] == 0
    assert client.post("/units/999999/known", data={"known": "1"}).status_code == 404


def test_full_pipeline_saves_units_from_the_summary_and_scores(client, model, monkeypatch):
    from app import main, ingest
    monkeypatch.setattr("app.wiki.build_topic_page", lambda uid, cid: None)
    monkeypatch.setattr(ingest, "fetch", lambda url, max_bytes=0: (url, "text/html", b"<html></html>"))
    monkeypatch.setattr(ingest, "page_metadata_and_text", lambda url, html: {
        "title": "Caching article", "authors": None, "channel": "blog", "channel_url": None, "thumbnail": None,
        "description": None, "published": None, "duration_seconds": None, "text": "Long article text " * 50})
    iid = db.create_item(client.uid, "https://blog.example/caching", "web", None)
    main.process_item(iid)
    it = db.get_item(client.uid, iid)
    assert it["status"] == "done" and it["novelty_status"] == "ready"
    assert len(novelty.units_for_item(client.uid, iid)) == 2  # straight from the summary, no extra call
    assert not [c for c in model.calls if "break a talk" in c["system"]]
