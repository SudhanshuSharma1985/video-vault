"""Learning, not just collecting: watch status, flashcards with spaced repetition,
learning paths and the weekly digest."""
import json
import logging
import re
import threading
from datetime import datetime, timedelta, timezone

from . import db, llm, wiki

log = logging.getLogger("vault.learn")

WATCH_STATES = ("to_watch", "watching", "watched")
WATCH_LABELS = {"to_watch": "To watch", "watching": "Watching", "watched": "Watched"}
LEVELS = ("beginner", "intermediate", "advanced")
RATINGS = {0: "Again", 1: "Hard", 2: "Good", 3: "Easy"}
TS_FMT = "%Y-%m-%d %H:%M:%S"  # same format as SQLite CURRENT_TIMESTAMP (UTC), so strings compare


def now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def ts(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime(TS_FMT)


def parse_ts(s: str) -> datetime:
    return datetime.strptime(s[:19], TS_FMT).replace(tzinfo=timezone.utc)


# ---------------- watch status ----------------

def set_watch(uid: int, item_id: int, status: str) -> bool:
    """Set an item's watch status. Returns True when it just became 'watched'."""
    if status not in WATCH_STATES:
        raise ValueError(status)
    item = db.get_item(uid, item_id)
    if not item:
        return False
    became_watched = status == "watched" and item.get("watch_status") != "watched"
    with db.connect() as c:
        c.execute("UPDATE items SET watch_status=?, watched_at=? WHERE id=? AND user_id=?",
                  (status, ts(now()) if status == "watched" else None, item_id, uid))
    return became_watched


# ---------------- spaced repetition (SM-2) ----------------

def schedule(card: dict, rating: int, at: datetime | None = None) -> dict:
    """Next review for a card after a rating (0 again, 1 hard, 2 good, 3 easy).

    A simplified SM-2, as used by Anki: intervals grow by the card's ease factor; "again" sends the
    card back for another look in 10 minutes and lowers its ease.
    """
    at = at or now()
    ease = float(card.get("ease") or 2.5)
    interval = float(card.get("interval_days") or 0)
    reps = int(card.get("reps") or 0)
    lapses = int(card.get("lapses") or 0)

    if rating == 0:
        return {"ease": round(max(1.3, ease - 0.2), 2), "interval_days": 0, "reps": 0,
                "lapses": lapses + 1, "due": ts(at + timedelta(minutes=10))}
    if rating == 1:
        interval = 1 if reps == 0 else max(interval + 1, interval * 1.2)
        ease = max(1.3, ease - 0.15)
    elif rating == 2:
        interval = 1 if reps == 0 else 3 if reps == 1 else interval * ease
    elif rating == 3:
        interval = 4 if reps == 0 else max(interval + 1, interval * ease * 1.3)
        ease = ease + 0.15
    else:
        raise ValueError(rating)
    interval = round(min(interval, 3650), 2)
    return {"ease": round(ease, 2), "interval_days": interval, "reps": reps + 1, "lapses": lapses,
            "due": ts(at + timedelta(days=interval))}


def human_interval(days: float) -> str:
    if days <= 0:
        return "10 min"
    if days < 1.5:
        return "1 day"
    if days < 30:
        return f"{round(days)} days"
    if days < 365:
        return f"{round(days / 30)} mo"
    return f"{days / 365:.1f} yr"


def rating_previews(card: dict) -> dict[int, str]:
    """What each button would schedule, e.g. {0: '10 min', 2: '3 days'}."""
    return {r: human_interval(schedule(card, r)["interval_days"]) for r in RATINGS}


# ---------------- flashcards ----------------

CARD_SYSTEM = """You write spaced-repetition flashcards that help someone remember and understand what
they learned from a talk or article. Test understanding of the important ideas (why, how, trade-offs,
numbers that matter), never trivia (speaker names, dates, video length). Reply with JSON only."""

CARD_PROMPT = """Source: "{title}" by {channel}

Brief: {brief}

Key points:
{points}

Outline (with timestamps in seconds):
{outline}

Write {n} flashcards. Return {{"cards": [{{"question": str, "answer": str, "start_seconds": int or null}}]}}.
- question: one specific question that has one clear answer.
- answer: 1-3 sentences, self-contained (understandable months later without the video).
- start_seconds: where in the video this is explained (from the outline), or null."""


def cards_for_item(uid: int, item_id: int) -> list[dict]:
    with db.connect() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM flashcards WHERE user_id=? AND item_id=? ORDER BY id", (uid, item_id))]


def generate_cards(uid: int, item_id: int, replace: bool = False) -> int:
    """Ask the model for flashcards for one item. Returns how many were added."""
    item = db.get_item(uid, item_id)
    if not item or item["status"] != "done":
        return 0
    existing = cards_for_item(uid, item_id)
    if existing and not replace:
        return 0
    if not llm.configured():
        db.update_item(item_id, cards_status="failed", cards_error="Add OPENROUTER_API_KEY to .env first.")
        return 0
    db.update_item(item_id, cards_status="generating", cards_error=None)
    n_points = len(item.get("key_points") or [])
    outline = "\n".join(
        f"- [{s['start_seconds']}s] {s.get('title', '')}: {s.get('summary', '')}"
        if isinstance(s.get("start_seconds"), int) else f"- {s.get('title', '')}: {s.get('summary', '')}"
        for s in item.get("sections") or [])
    prompt = CARD_PROMPT.format(
        title=item.get("title") or "", channel=item.get("channel") or "", brief=item.get("brief") or "",
        points="\n".join(f"- {p}" for p in item.get("key_points") or []) or "-",
        outline=outline or "-", n="4-8" if n_points >= 6 else "3-5")
    # Incremental learning: don't make cards for what the learner already knows from earlier items.
    from . import novelty
    known = [u["statement"] for u in novelty.units_for_item(uid, item_id)
             if u.get("user_known") or (u.get("label") == "known" and novelty.unit_novelty(u) == 0)]
    if known:
        prompt += ("\n\nThe learner ALREADY KNOWS these points from earlier sources; do not make cards about them, "
                   "focus on what is new:\n" + "\n".join(f"- {s}" for s in known[:40]))
    try:
        data = llm.chat_json(CARD_SYSTEM, prompt, max_tokens=2500, timeout=120)
    except Exception as e:  # noqa: BLE001
        log.exception("flashcards for item %s failed", item_id)
        db.update_item(item_id, cards_status="failed", cards_error=str(e)[:300])
        return 0
    cards = clean_cards(data.get("cards"), item.get("duration_seconds"))
    with db.connect() as c:
        if replace:
            c.execute("DELETE FROM flashcards WHERE user_id=? AND item_id=?", (uid, item_id))
        c.executemany(
            "INSERT INTO flashcards (user_id, item_id, question, answer, start_seconds, due) VALUES (?, ?, ?, ?, ?, ?)",
            [(uid, item_id, q, a, s, ts(now())) for q, a, s in cards])
    db.update_item(item_id, cards_status="ready" if cards else "failed",
                   cards_error=None if cards else "The model didn't return usable cards.")
    return len(cards)


def clean_cards(raw, duration: int | None) -> list[tuple[str, str, int | None]]:
    """Validate the model's cards: drop empty/duplicate ones, keep timestamps inside the video."""
    out, seen = [], set()
    for c in raw if isinstance(raw, list) else []:
        if not isinstance(c, dict):
            continue
        q, a = str(c.get("question") or "").strip(), str(c.get("answer") or "").strip()
        if len(q) < 5 or not a or q.lower() in seen:
            continue
        seen.add(q.lower())
        s = c.get("start_seconds")
        s = int(s) if isinstance(s, (int, float)) and s >= 0 and (not duration or s <= duration) else None
        out.append((q[:500], a[:1500], s))
    return out[:10]


def due_cards(uid: int, limit: int = 1) -> list[dict]:
    with db.connect() as c:
        return [dict(r) for r in c.execute(
            """SELECT f.*, i.title AS item_title, i.video_id, i.source, i.id AS item_id
               FROM flashcards f JOIN items i ON i.id = f.item_id
               WHERE f.user_id=? AND f.due <= ? ORDER BY f.due, f.id LIMIT ?""", (uid, ts(now()), limit))]


def card_counts(uid: int) -> dict:
    with db.connect() as c:
        due = c.execute("SELECT COUNT(*) FROM flashcards WHERE user_id=? AND due <= ?", (uid, ts(now()))).fetchone()[0]
        total = c.execute("SELECT COUNT(*) FROM flashcards WHERE user_id=?", (uid,)).fetchone()[0]
        nxt = c.execute("SELECT MIN(due) FROM flashcards WHERE user_id=? AND due > ?", (uid, ts(now()))).fetchone()[0]
        today = c.execute("SELECT COUNT(*) FROM reviews WHERE user_id=? AND reviewed_at >= ?",
                          (uid, ts(now() - timedelta(hours=24)))).fetchone()[0]
    return {"due": due, "total": total, "next_due": nxt, "reviewed_24h": today}


def review(uid: int, card_id: int, rating: int) -> bool:
    with db.connect() as c:
        r = c.execute("SELECT * FROM flashcards WHERE id=? AND user_id=?", (card_id, uid)).fetchone()
        if not r:
            return False
        nxt = schedule(dict(r), rating)
        c.execute("""UPDATE flashcards SET ease=?, interval_days=?, reps=?, lapses=?, due=?, last_reviewed=?
                     WHERE id=?""", (nxt["ease"], nxt["interval_days"], nxt["reps"], nxt["lapses"], nxt["due"],
                                     ts(now()), card_id))
        c.execute("INSERT INTO reviews (user_id, card_id, rating) VALUES (?, ?, ?)", (uid, card_id, rating))
    return True


def delete_card(uid: int, card_id: int) -> None:
    with db.connect() as c:
        c.execute("DELETE FROM flashcards WHERE id=? AND user_id=?", (card_id, uid))


# ---------------- learning paths ----------------

PATH_SYSTEM = """You design learning paths. Given the videos and articles someone saved on a topic,
you order them so a learner builds up from fundamentals to advanced material, each step preparing for
the next. Judge difficulty from the content, not the title. Reply with JSON only."""

PATH_PROMPT = """Topic: {path}

Sources:
{sources}

Order ALL of these sources (each exactly once) into a learning path from basics to advanced.
Return {{"intro": str, "steps": [{{"source": int, "level": "beginner"|"intermediate"|"advanced",
"why": str, "learn": str}}], "gaps": str}}
- intro: 1-2 sentences on how the path is built up.
- why: one sentence on why this comes at this point (what it builds on / prepares for).
- learn: one sentence on what the learner gets out of it.
- gaps: one or two sentences on what's missing from this path (a prerequisite or next step worth
  finding), or "" if nothing important is missing."""


def get_path(uid: int, cat_id: int) -> dict | None:
    with db.connect() as c:
        r = c.execute("SELECT * FROM learning_paths WHERE category_id=? AND user_id=?", (cat_id, uid)).fetchone()
    if not r:
        return None
    p = dict(r)
    p["steps"] = json.loads(p.get("steps") or "[]")
    p["item_ids"] = json.loads(p.get("item_ids") or "[]")
    return p


def _save_path(uid: int, cat_id: int, **fields) -> None:
    for k in ("steps", "item_ids"):
        if k in fields and not isinstance(fields[k], str):
            fields[k] = json.dumps(fields[k])
    with db.connect() as c:
        c.execute("INSERT OR IGNORE INTO learning_paths (category_id, user_id) VALUES (?, ?)", (cat_id, uid))
        if fields:
            c.execute(f"UPDATE learning_paths SET {', '.join(f'{k}=?' for k in fields)} WHERE category_id=?",
                      (*fields.values(), cat_id))


def order_steps(raw_steps, n_sources: int) -> list[dict]:
    """Validate the model's ordering: every source exactly once (missing ones appended), known levels."""
    steps, used = [], set()
    for s in raw_steps if isinstance(raw_steps, list) else []:
        if not isinstance(s, dict):
            continue
        try:
            n = int(s.get("source"))
        except (TypeError, ValueError):
            continue
        if not 1 <= n <= n_sources or n in used:
            continue
        used.add(n)
        level = str(s.get("level") or "").lower()
        steps.append({"source": n, "level": level if level in LEVELS else "intermediate",
                      "why": str(s.get("why") or "")[:400], "learn": str(s.get("learn") or "")[:400]})
    for n in range(1, n_sources + 1):
        if n not in used:
            steps.append({"source": n, "level": "intermediate", "why": "", "learn": ""})
    return steps


def build_path(uid: int, cat_id: int) -> None:
    items = db.items_in_topic(uid, cat_id)
    if len(items) < 2:
        _save_path(uid, cat_id, status="none", steps=[], item_ids=[i["id"] for i in items], error=None)
        return
    if not llm.configured():
        _save_path(uid, cat_id, status="failed", error="Add OPENROUTER_API_KEY to .env first.")
        return
    _save_path(uid, cat_id, status="building", error=None)
    blocks = []
    for n, it in enumerate(items, 1):
        pts = "\n".join(f"  - {p}" for p in (it.get("key_points") or [])[:8])
        dur = f", {wiki.fmt_ts(it['duration_seconds'])}" if it.get("duration_seconds") else ""
        blocks.append(f'[{n}] "{it.get("title")}" by {it.get("channel") or "?"}{dur}\n'
                      f"  Brief: {it.get('brief') or '-'}\n{pts}")
    try:
        data = llm.chat_json(PATH_SYSTEM, PATH_PROMPT.format(path=db.category_path(uid, cat_id),
                                                             sources="\n\n".join(blocks)),
                             max_tokens=3000, timeout=120)
    except Exception as e:  # noqa: BLE001
        log.exception("learning path %s failed", cat_id)
        _save_path(uid, cat_id, status="failed", error=str(e)[:300])
        return
    steps = [dict(s, item_id=items[s["source"] - 1]["id"]) for s in order_steps(data.get("steps"), len(items))]
    for s in steps:
        s.pop("source")
    _save_path(uid, cat_id, status="ready", error=None, intro=str(data.get("intro") or "")[:600],
               gaps=str(data.get("gaps") or "")[:600], steps=steps, item_ids=sorted(i["id"] for i in items),
               updated_at=ts(now()))


def path_view(uid: int, cat_id: int) -> dict | None:
    """The path with items resolved, plus whether the topic's items changed since it was built."""
    p = get_path(uid, cat_id)
    if not p:
        return None
    current = sorted(i["id"] for i in db.items_in_topic(uid, cat_id))
    p["outdated"] = p["status"] == "ready" and current != sorted(p["item_ids"])
    p["n_items"] = len(current)
    resolved = []
    for s in p["steps"]:
        it = db.get_item(uid, s["item_id"])
        if it:
            resolved.append(dict(s, item=it))
    p["steps"] = resolved
    p["done"] = sum(1 for s in resolved if s["item"].get("watch_status") == "watched")
    return p


def path_positions(uid: int) -> dict[int, dict]:
    """item_id -> {position, level, cat_id} from ready paths; a sub-topic's path wins over its parent's."""
    with db.connect() as c:
        rows = c.execute("""SELECT lp.category_id, lp.steps, cat.parent_id FROM learning_paths lp
                            JOIN categories cat ON cat.id = lp.category_id
                            WHERE lp.user_id=? AND lp.status='ready'""", (uid,)).fetchall()
    out: dict[int, dict] = {}
    for r in sorted(rows, key=lambda r: r["parent_id"] is not None):  # parents first, sub-topics overwrite
        for pos, s in enumerate(json.loads(r["steps"] or "[]"), 1):
            out[s["item_id"]] = {"position": pos, "level": s.get("level"), "cat_id": r["category_id"]}
    return out


# ---------------- to-watch queue ----------------

def watch_queue(uid: int) -> dict:
    """Everything not yet watched: 'watching' first, then grouped by topic, in learning-path order."""
    items = [i for i in db.list_items(uid) if i.get("watch_status") != "watched" and i["status"] == "done"]
    full = {i["id"]: db.get_item(uid, i["id"]) for i in items}
    pos = path_positions(uid)
    watching = [full[i["id"]] for i in items if i.get("watch_status") == "watching"]
    groups: dict = {}
    for i in items:
        if i.get("watch_status") != "to_watch":
            continue
        it = full[i["id"]]
        p = pos.get(it["id"])
        if p:
            # Keep a learning path together, even when it spans several sub-topics.
            key, cat_id = db.category_path(uid, p["cat_id"]), p["cat_id"]
        else:
            key, cat_id = it.get("category") or "Unsorted", it.get("category_id")
        g = groups.setdefault(key, {"label": key, "cat_id": cat_id, "items": []})
        g["items"].append(dict(it, path=pos.get(it["id"])))
    for g in groups.values():
        # Path order first; items not in a path after them, oldest saved first.
        g["items"].sort(key=lambda it: (it["path"] is None, (it["path"] or {}).get("position", 0), it["created_at"]))
        g["has_path"] = any(it["path"] for it in g["items"])
    ordered = sorted(groups.values(), key=lambda g: (g["label"] == "Unsorted", g["label"].lower()))
    total_seconds = sum(full[i["id"]].get("duration_seconds") or 0 for i in items)
    total_words = sum(full[i["id"]].get("word_count") or 0 for i in items if full[i["id"]]["source"] != "youtube")
    return {"watching": watching, "groups": ordered, "count": len(items), "total_seconds": total_seconds,
            "total_words": total_words}


# ---------------- weekly digest ----------------

DIGEST_SYSTEM = """You write a short, friendly weekly digest for someone's personal learning library.
Be specific (mention actual ideas, not just titles), encouraging but not cheesy. Markdown only, no HTML."""

DIGEST_PROMPT = """Period: {start} to {end}

Numbers: saved {n_saved}, finished (watched or read) {n_watched}, flashcard reviews {n_reviews}, flashcards due now {n_due},
still in the queue {n_queue} ({queue_hours} hours of video plus articles and papers).

New topics created this week: {new_topics}

Sources (cite as [S1], [S2]; you may only refer to these):
{sources}

Write the digest:
# Your week in Video Vault
One or two sentences with the week's numbers.

## Highlights
2-4 of the most interesting ideas from what was saved or finished this week, each in 1-2 sentences, citing [S#].
(If nothing was saved or finished this week, skip this section.)

## What you're focusing on
1-2 sentences on the themes this week shows. Mention new topics if any.

## What to watch next
3-5 picks from the "to watch" / "to read" sources (videos, articles or papers), one line each: [S#] and why now (builds on this week, is a
beginner step of a learning path, or fills a gap). If none are left to watch, suggest what kind of
video to look for next.

## Review
One line about flashcards (how many are due; encourage a short session if any are due).

Keep it under 350 words."""


def latest_digest(uid: int) -> dict | None:
    with db.connect() as c:
        r = c.execute("SELECT * FROM digests WHERE user_id=? ORDER BY id DESC LIMIT 1", (uid,)).fetchone()
    return _digest_row(r)


def list_digests(uid: int, limit: int = 20) -> list[dict]:
    with db.connect() as c:
        rows = c.execute("SELECT * FROM digests WHERE user_id=? ORDER BY id DESC LIMIT ?", (uid, limit)).fetchall()
    return [_digest_row(r) for r in rows]


def get_digest(uid: int, digest_id: int) -> dict | None:
    with db.connect() as c:
        return _digest_row(c.execute("SELECT * FROM digests WHERE id=? AND user_id=?", (digest_id, uid)).fetchone())


def _digest_row(r) -> dict | None:
    if not r:
        return None
    d = dict(r)
    d["sources"] = json.loads(d.get("sources") or "[]")
    d["stats"] = json.loads(d.get("stats") or "{}")
    return d


def mark_digest_seen(uid: int, digest_id: int) -> None:
    with db.connect() as c:
        c.execute("UPDATE digests SET seen=1 WHERE id=? AND user_id=?", (digest_id, uid))


def digest_due(uid: int) -> bool:
    """A new digest is due when there's something in the library and the last one is 7+ days old."""
    if not db.total_items(uid):
        return False
    last = latest_digest(uid)
    return not last or parse_ts(last["created_at"]) <= now() - timedelta(days=7)


def build_digest(uid: int) -> int | None:
    end = now()
    start = end - timedelta(days=7)
    s, e = ts(start), ts(end)
    with db.connect() as c:
        saved = [r[0] for r in c.execute(
            "SELECT id FROM items WHERE user_id=? AND status='done' AND created_at >= ? ORDER BY created_at", (uid, s))]
        watched = [r[0] for r in c.execute(
            "SELECT id FROM items WHERE user_id=? AND watched_at >= ? ORDER BY watched_at", (uid, s))]
        n_reviews = c.execute("SELECT COUNT(*) FROM reviews WHERE user_id=? AND reviewed_at >= ?", (uid, s)).fetchone()[0]
        new_cats = [r[0] for r in c.execute(
            "SELECT id FROM categories WHERE user_id=? AND created_at >= ?", (uid, s))]
    queue = watch_queue(uid)
    pos = path_positions(uid)
    # Candidates for "what to watch next": currently watching, then first items of each topic group.
    candidates = [i["id"] for i in queue["watching"]]
    for g in queue["groups"]:
        candidates += [i["id"] for i in g["items"][:2]]
    ids = list(dict.fromkeys(saved + watched + candidates))[:18]
    items = [db.get_item(uid, i) for i in ids]
    items = [i for i in items if i]
    stats = {"saved": len(saved), "watched": len(watched), "reviews": n_reviews,
             "due": card_counts(uid)["due"], "queue": queue["count"],
             "queue_hours": round(queue["total_seconds"] / 3600, 1),
             "new_topics": [db.category_path(uid, c) for c in new_cats]}

    if not llm.configured() or not items:
        content = ("# Your week in Video Vault\n\nA quiet week: nothing new was saved or finished. "
                   "Save something new and the next digest will have more to say.")
    else:
        blocks = []
        for n, it in enumerate(items, 1):
            tags = []
            if it["id"] in saved:
                tags.append("saved this week")
            if it["id"] in watched:
                tags.append("finished this week")
            if it.get("watch_status") != "watched":
                verb = "watch" if it["source"] == "youtube" else "read"
                tags.append(f"to {verb}" if it.get("watch_status") == "to_watch" else f"currently {verb}ing")
            p = pos.get(it["id"])
            if p:
                tags.append(f"step {p['position']} ({p['level']}) of a learning path")
            dur = f", {wiki.fmt_ts(it['duration_seconds'])}" if it.get("duration_seconds") else ""
            kind = {"youtube": "video", "paper": "paper"}.get(it["source"], "article")
            blocks.append(f'[S{n}] {kind} "{it.get("title")}" ({it.get("category") or "unsorted"}{dur}) [{", ".join(tags)}]\n'
                          f"  {it.get('brief') or ''}")
        try:
            content = llm.chat_text(DIGEST_SYSTEM, DIGEST_PROMPT.format(
                start=start.strftime("%d %b"), end=end.strftime("%d %b %Y"), n_saved=len(saved),
                n_watched=len(watched), n_reviews=n_reviews, n_due=stats["due"], n_queue=stats["queue"],
                queue_hours=stats["queue_hours"], new_topics=", ".join(stats["new_topics"]) or "none",
                sources="\n".join(blocks)), max_tokens=1500, timeout=120)
        except Exception:  # noqa: BLE001
            log.exception("digest for user %s failed", uid)
            return None
    with db.connect() as c:
        return c.execute("""INSERT INTO digests (user_id, period_start, period_end, content, sources, stats)
                            VALUES (?, ?, ?, ?, ?, ?)""",
                         (uid, s, e, content, json.dumps([i["id"] for i in items]), json.dumps(stats))).lastrowid


def render_digest(uid: int, d: dict) -> str:
    """Single citations become the item's title as a link; groups become numbered links."""
    items = [db.get_item(uid, i) for i in d["sources"]]

    def title_link(m):
        n = int(m.group(1))
        it = items[n - 1] if 0 < n <= len(items) else None
        if not it:
            return ""
        title = re.sub(r"[\[\]]", "", it.get("title") or "this video")
        return f"[{title}](/items/{it['id']})"
    text = re.sub(r"\[S(\d+)\](?!\()", title_link, d.get("content") or "")

    def cite(letter, n, sec):
        it = items[n - 1] if letter == "S" and 0 < n <= len(items) else None
        return f"[{n}](/items/{it['id']})" if it else None
    return wiki.to_html(wiki.rewrite_citations(text, cite))


_digest_lock = threading.Lock()


def run_digest_scheduler(stop: threading.Event, every_seconds: int = 3600) -> None:
    """Background loop: write a digest for every user whose last one is a week old."""
    while not stop.is_set():
        try:
            with _digest_lock:
                with db.connect() as c:
                    uids = [r[0] for r in c.execute("SELECT id FROM users WHERE password_hash IS NOT NULL")]
                for uid in uids:
                    if llm.configured() and digest_due(uid):
                        did = build_digest(uid)
                        log.info("weekly digest %s written for user %s", did, uid)
        except Exception:  # noqa: BLE001
            log.exception("digest scheduler")
        stop.wait(every_seconds)
