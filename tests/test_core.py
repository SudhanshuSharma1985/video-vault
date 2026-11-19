"""Regression tests for earlier features (from docs/aidlc/02-construction/test-plan.md)."""
import pytest

from app import db, ingest, llm, wiki

from conftest import make_item


@pytest.mark.parametrize("url", [
    "https://www.youtube.com/watch?v=S6jy0T85DFs&t=2s",
    "https://youtu.be/S6jy0T85DFs?t=3",
    "https://m.youtube.com/watch?feature=x&v=S6jy0T85DFs",
    "youtube.com/shorts/S6jy0T85DFs",
    "https://www.youtube.com/embed/S6jy0T85DFs",
])
def test_t1_1_youtube_url_forms(url):  # T-1.1
    assert ingest.youtube_id(ingest.normalize_url(url)) == "S6jy0T85DFs"


def test_t1_1_non_youtube():
    assert ingest.youtube_id("https://example.com/watch?v=S6jy0T85DFs") is None


def test_t1_2_finds_videos_in_html():  # T-1.2
    html = ('<iframe src="https://www.youtube.com/embed/aaaaaaaaaaa?x"></iframe>'
            '<a href="https://youtu.be/bbbbbbbbbbb">x</a><a href="https://youtu.be/aaaaaaaaaaa">dup</a>')
    assert ingest.youtube_ids_in_html(html) == ["aaaaaaaaaaa", "bbbbbbbbbbb"]


def test_t2_9_json_repair_and_empty_reply():  # T-2.9
    assert llm._extract_json('{"a": "x" "b": [1, 2') == {"a": "x", "b": [1, 2]}
    assert llm._extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    with pytest.raises(llm.LLMError):
        llm._extract_json(None)


def test_t5_1_citations_render_and_bad_ones_drop(user):  # T-5.1, T-5.3
    a = make_item(user, "First talk")
    b = make_item(user, "Second talk")
    html, sources = wiki.render_topic_page(user, {
        "content": "Cache [S1 14:20] and guard [S1, S2 3:05]. Bad [S9]. <script>x</script>",
        "sources": [a, b]})
    assert "t=860s" in html and "1 · 14:20" in html and "2 · 3:05" in html
    assert "[S9]" not in html and "<script>" not in html and "&lt;script&gt;" in html
    assert [s["item"]["id"] for s in sources] == [a, b]


def test_t5_2_wiki_links(user):  # T-5.2
    cid = db.ensure_category(user, "Agentic Systems")
    resolve = wiki.topic_link_resolver(user)
    out = wiki.rewrite_wiki_links("See [[agentic systems]] and [[Nope]].", resolve)
    assert f"(/topics/{cid})" in out and "**Nope**" in out


def test_t5_7_odd_search_input_does_not_crash(user):  # T-5.7
    make_item(user, "Talk")
    for q in ['"weird (syntax', "OR AND NOT", "c++ / c#", ""]:
        fq = wiki._fts_query(q.split())
        if fq:
            db.search_chunks(user, fq, 5)


@pytest.mark.parametrize("start", ["", "change-me"])
def test_missing_session_secret_is_generated_and_saved(tmp_path, monkeypatch, start):
    """A fresh clone must never sign cookies with a known default secret (ADR-021)."""
    from app import main
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (tmp_path / ".env.local").write_text("OPENROUTER_API_KEY=x\n", encoding="utf-8")
    monkeypatch.setattr(main, "BASE", app_dir)
    monkeypatch.setenv("SESSION_SECRET", start)
    secret = main._ensure_session_secret()
    assert len(secret) == 64 and secret not in ("change-me", "dev-secret-change-me")
    saved = (tmp_path / ".env.local").read_text(encoding="utf-8")
    assert f"SESSION_SECRET={secret}" in saved and "OPENROUTER_API_KEY=x" in saved
    # Next start reuses it instead of making a new one.
    assert main._ensure_session_secret() == secret


def test_t3_3_items_are_private(user):  # T-3.3
    other = db.register_user("other@example.com", "O", "scrypt$1$1$1$00$00")
    iid = make_item(user, "Mine")
    assert db.get_item(other, iid) is None
    assert db.list_items(other) == []
