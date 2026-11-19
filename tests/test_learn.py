"""Unit tests for the learning features: spaced repetition, flashcards, learning paths, queue, digest."""
from datetime import datetime, timedelta, timezone

from app import db, learn

from conftest import make_item

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


def due_in_days(result):
    return (learn.parse_ts(result["due"]) - T0) / timedelta(days=1)


# ---------- SM-2 ----------

def test_new_card_good_then_good_grows_1_3_then_ease():
    card = {"ease": 2.5, "interval_days": 0, "reps": 0, "lapses": 0}
    r1 = learn.schedule(card, 2, T0)
    assert r1["interval_days"] == 1 and r1["reps"] == 1 and due_in_days(r1) == 1
    r2 = learn.schedule(r1, 2, T0)
    assert r2["interval_days"] == 3 and r2["reps"] == 2
    r3 = learn.schedule(r2, 2, T0)
    assert r3["interval_days"] == 7.5  # 3 × ease 2.5


def test_again_resets_and_lowers_ease_and_counts_lapse():
    card = {"ease": 2.5, "interval_days": 10, "reps": 4, "lapses": 0}
    r = learn.schedule(card, 0, T0)
    assert r["reps"] == 0 and r["lapses"] == 1 and r["ease"] == 2.3
    assert learn.parse_ts(r["due"]) - T0 == timedelta(minutes=10)


def test_ease_never_drops_below_1_3():
    card = {"ease": 1.35, "interval_days": 0, "reps": 0, "lapses": 0}
    for _ in range(5):
        card = learn.schedule(card, 0, T0)
    assert card["ease"] == 1.3


def test_easy_beats_good_and_raises_ease():
    card = {"ease": 2.5, "interval_days": 0, "reps": 0, "lapses": 0}
    assert learn.schedule(card, 3, T0)["interval_days"] == 4
    seasoned = {"ease": 2.5, "interval_days": 10, "reps": 3, "lapses": 0}
    good, easy = learn.schedule(seasoned, 2, T0), learn.schedule(seasoned, 3, T0)
    assert easy["interval_days"] > good["interval_days"] and easy["ease"] == 2.65


def test_hard_always_moves_forward():
    seasoned = {"ease": 2.5, "interval_days": 2, "reps": 3, "lapses": 0}
    assert learn.schedule(seasoned, 1, T0)["interval_days"] >= 3


def test_interval_is_capped_at_ten_years():
    card = {"ease": 3.0, "interval_days": 3000, "reps": 10, "lapses": 0}
    assert learn.schedule(card, 3, T0)["interval_days"] == 3650


def test_rating_previews_are_human_readable():
    p = learn.rating_previews({"ease": 2.5, "interval_days": 0, "reps": 0, "lapses": 0})
    assert p == {0: "10 min", 1: "1 day", 2: "1 day", 3: "4 days"}


# ---------- flashcards ----------

def test_clean_cards_drops_duplicates_empties_and_bad_timestamps():
    raw = [{"question": "What is X?", "answer": "X.", "start_seconds": 30},
           {"question": "what is x?", "answer": "dup"},
           {"question": "Hi", "answer": "too short a question"},
           {"question": "No answer here?", "answer": ""},
           {"question": "Out of range?", "answer": "y", "start_seconds": 9999},
           "not a dict"]
    assert learn.clean_cards(raw, duration=600) == [("What is X?", "X.", 30), ("Out of range?", "y", None)]
    assert learn.clean_cards(None, 600) == []


def test_generate_cards_stores_cleaned_cards_due_now(user, model):
    iid = make_item(user, "Caching talk")
    assert learn.generate_cards(user, iid) == 2  # third card was a duplicate
    cards = learn.cards_for_item(user, iid)
    assert [c["start_seconds"] for c in cards] == [60, None]
    assert learn.card_counts(user)["due"] == 2
    assert db.get_item(user, iid)["cards_status"] == "ready"
    # A second run without replace does nothing (no duplicate cards, no model call).
    calls = len(model.calls)
    assert learn.generate_cards(user, iid) == 0 and len(model.calls) == calls


def test_generate_cards_failure_is_recorded(user, model):
    def boom(prompt):
        raise RuntimeError("model down")
    model.replies["flashcards"] = boom
    iid = make_item(user, "Talk")
    assert learn.generate_cards(user, iid) == 0
    item = db.get_item(user, iid)
    assert item["cards_status"] == "failed" and "model down" in item["cards_error"]


def test_review_reschedules_and_logs(user, model):
    iid = make_item(user, "Talk")
    learn.generate_cards(user, iid)
    card = learn.due_cards(user, 1)[0]
    assert learn.review(user, card["id"], 2)
    assert learn.card_counts(user) == {**learn.card_counts(user), "due": 1, "reviewed_24h": 1}


def test_cannot_review_someone_elses_card(user, model):
    other = db.register_user("other@example.com", "O", "scrypt$1$1$1$00$00")
    iid = make_item(user, "Talk")
    learn.generate_cards(user, iid)
    card = learn.due_cards(user, 1)[0]
    assert learn.review(other, card["id"], 3) is False


# ---------- learning paths ----------

def test_order_steps_uses_each_source_once_and_appends_missing():
    raw = [{"source": 2, "level": "BEGINNER"}, {"source": 2, "level": "advanced"}, {"source": 9},
           {"source": "x"}, {"source": 1, "level": "expert"}]
    steps = learn.order_steps(raw, 3)
    assert [s["source"] for s in steps] == [2, 1, 3]
    assert [s["level"] for s in steps] == ["beginner", "intermediate", "intermediate"]


def test_build_path_orders_items_and_detects_changes(user, model):
    a = make_item(user, "Advanced thing", "Topic")
    b = make_item(user, "Basics first", "Topic")
    cat = db.ensure_category(user, "Topic")
    learn.build_path(user, cat)
    view = learn.path_view(user, cat)
    assert view["status"] == "ready" and [s["item"]["id"] for s in view["steps"]] == [b, a]
    assert view["outdated"] is False and view["done"] == 0
    make_item(user, "New one", "Topic")
    assert learn.path_view(user, cat)["outdated"] is True


def test_path_needs_two_items(user, model):
    make_item(user, "Only one", "Solo")
    cat = db.ensure_category(user, "Solo")
    learn.build_path(user, cat)
    assert learn.get_path(user, cat)["status"] == "none" and not model.calls


# ---------- watch status and queue ----------

def test_set_watch_reports_first_time_watched(user):
    iid = make_item(user, "Talk")
    assert learn.set_watch(user, iid, "watching") is False
    assert learn.set_watch(user, iid, "watched") is True
    assert db.get_item(user, iid)["watched_at"]
    assert learn.set_watch(user, iid, "watched") is False  # already watched


def test_queue_groups_by_topic_in_path_order(user, model):
    a = make_item(user, "Advanced thing", "Topic")
    b = make_item(user, "Basics first", "Topic")
    w = make_item(user, "Half way", "Other", watch="watching")
    make_item(user, "Seen it", "Other", watch="watched")
    learn.build_path(user, db.ensure_category(user, "Topic"))
    q = learn.watch_queue(user)
    assert [i["id"] for i in q["watching"]] == [w]
    topic = next(g for g in q["groups"] if g["label"] == "Topic")
    assert [i["id"] for i in topic["items"]] == [b, a] and topic["has_path"]
    assert q["count"] == 3  # the watched one is excluded


def test_queue_keeps_a_parent_topic_path_together(user, model):
    """A path built for a top-level topic spans its sub-topics; the queue must not split it."""
    parent = db.ensure_category(user, "AI System Design")
    adv = make_item(user, "Advanced thing")
    basic = make_item(user, "Basics first")
    db.update_item(adv, category_id=db.ensure_category(user, "Agents", parent_id=parent))
    db.update_item(basic, category_id=db.ensure_category(user, "Fundamentals", parent_id=parent))
    learn.build_path(user, parent)
    groups = learn.watch_queue(user)["groups"]
    assert len(groups) == 1 and groups[0]["label"] == "AI System Design"
    assert [i["id"] for i in groups[0]["items"]] == [basic, adv]


# ---------- digest ----------

def test_digest_due_rules(user, model):
    assert learn.digest_due(user) is False  # empty library
    make_item(user, "Talk")
    assert learn.digest_due(user) is True
    did = learn.build_digest(user)
    assert did and learn.digest_due(user) is False
    with db.connect() as c:
        c.execute("UPDATE digests SET created_at=? WHERE id=?",
                  (learn.ts(learn.now() - timedelta(days=8)), did))
    assert learn.digest_due(user) is True


def test_digest_counts_and_renders_titles_as_links(user, model):
    iid = make_item(user, "Caching talk")
    learn.set_watch(user, iid, "watched")
    d = learn.get_digest(user, learn.build_digest(user))
    assert d["stats"]["saved"] == 1 and d["stats"]["watched"] == 1
    html = learn.render_digest(user, d)
    assert f'<a href="/items/{iid}">Caching talk</a>' in html  # [S1] -> title link
    assert "[S" not in html
