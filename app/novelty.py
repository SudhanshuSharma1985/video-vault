"""Incremental learning: how much does a new item add to what you already have on its topic?

1. Every item is broken into small "knowledge units" (one idea each, weighted by importance).
2. A new item's units are compared with the units of items saved EARLIER in the same top-level topic
   (and anything you marked "I already know"). The model labels each new unit:
   new / builds_on / known / contradicts, pointing at the earlier unit it matches.
3. Scores are computed in code from those labels, so they're consistent and explainable:
   - % new to you        = importance-weighted novelty of this item's units
   - + % to the topic    = that new knowledge relative to what the topic already holds
   Earlier items you haven't watched/read yet count as only half "known": saved isn't learned.
"""
import json
import logging
import re
from datetime import datetime, timezone

from . import db, llm

log = logging.getLogger("vault.novelty")

LABELS = ("new", "builds_on", "known", "contradicts")
# How much of an earlier item you're assumed to have actually learned, by its status.
LEARNED = {"watched": 1.0, "watching": 0.75, "to_watch": 0.5}
MAX_CANDIDATES = 120

STOP = set("""a an and are as at be by can do for from has have how in is it its of on or that the
their this to was we what when which with you your not no more less than into via vs""".split())


# ---------------- units ----------------

def clean_units(raw, duration: int | None = None) -> list[dict]:
    """Validate the model's units: one idea each, deduplicated, sane importance and timestamps."""
    out, seen = [], set()
    for u in raw if isinstance(raw, list) else []:
        if not isinstance(u, dict):
            continue
        statement = " ".join(str(u.get("statement") or "").split())
        if len(statement) < 12 or statement.lower() in seen:
            continue
        seen.add(statement.lower())
        try:
            imp = int(u["importance"]) if u.get("importance") is not None else 2  # 0 means minor, not missing
        except (TypeError, ValueError):
            imp = 2
        s = u.get("start_seconds")
        s = int(s) if isinstance(s, (int, float)) and s >= 0 and (not duration or s <= duration) else None
        concept = " ".join(str(u.get("concept") or "").lower().split())[:60] or None
        out.append({"concept": concept, "statement": statement[:300], "importance": min(3, max(1, imp)),
                    "start_seconds": s})
    return out[:50]


def save_units(uid: int, item_id: int, raw_units, duration: int | None = None) -> int:
    """Replace an item's units (e.g. after re-summarizing). Returns how many were stored."""
    units = clean_units(raw_units, duration)
    with db.connect() as c:
        c.execute("DELETE FROM knowledge_units WHERE user_id=? AND item_id=?", (uid, item_id))
        c.executemany(
            "INSERT INTO knowledge_units (user_id, item_id, concept, statement, importance, start_seconds) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [(uid, item_id, u["concept"], u["statement"], u["importance"], u["start_seconds"]) for u in units])
    return len(units)


EXTRACT_SYSTEM = """You break a talk, article or paper into small, self-contained knowledge units.
Reply with JSON only."""

EXTRACT_PROMPT = """Source: "{title}" ({kind})

{content}

Return {{"knowledge_units": [...]}}: 15-40 units covering ALL substantive content, each
{{"concept": "2-5 word lowercase concept name", "statement": "one specific fact, technique, number,
trade-off or claim, max 30 words, understandable on its own", "importance": 3 core | 2 useful | 1 minor,
"start_seconds": int or null (from the [h:mm:ss] timestamps for videos; null otherwise)}}.
One idea per unit. Skip sponsor or promotional content."""


def extract_units(uid: int, item_id: int) -> int:
    """For items summarized before this feature existed: read the units from the full text."""
    item = db.get_item(uid, item_id)
    if not item or not (item.get("transcript") or item.get("brief")):
        return 0
    content = item.get("transcript") or "\n".join([item.get("brief") or "", *(item.get("key_points") or [])])
    kind = {"youtube": "video transcript", "paper": "research paper"}.get(item["source"], "article")
    data = llm.chat_json(EXTRACT_SYSTEM, EXTRACT_PROMPT.format(title=item.get("title") or "", kind=kind,
                                                               content=content[:400_000]),
                         max_tokens=5000, timeout=180)
    return save_units(uid, item_id, data.get("knowledge_units"), item.get("duration_seconds"))


def units_for_item(uid: int, item_id: int) -> list[dict]:
    """This item's units, with where each 'known'/'builds_on'/'contradicts' match came from."""
    with db.connect() as c:
        rows = c.execute(
            """SELECT u.*, m.statement AS match_statement, m.start_seconds AS match_start,
                      mi.id AS match_item_id, mi.title AS match_title, mi.source AS match_source,
                      mi.video_id AS match_video_id, mi.watch_status AS match_watch, m.user_known AS match_user_known
               FROM knowledge_units u
               LEFT JOIN knowledge_units m ON m.id = u.match_unit_id
               LEFT JOIN items mi ON mi.id = m.item_id
               WHERE u.user_id=? AND u.item_id=? ORDER BY u.importance DESC, u.id""", (uid, item_id)).fetchall()
    return [dict(r) for r in rows]


# ---------------- what you already have ----------------

def scope_ids(uid: int, item: dict) -> list[int] | None:
    """The item's top-level topic and all its sub-topics (None = whole library)."""
    cat = db.get_category(uid, item["category_id"]) if item.get("category_id") else None
    if not cat:
        return None
    top = cat["parent_id"] or cat["id"]
    return [top] + [c["id"] for c in db.list_categories(uid) if c["parent_id"] == top]


def earlier_units(uid: int, item: dict) -> list[dict]:
    """Units from items saved BEFORE this one in the same topic, plus anything marked 'I already know'."""
    scope = scope_ids(uid, item)
    sql = """SELECT u.id, u.item_id, u.concept, u.statement, u.importance, u.start_seconds, u.user_known,
                    i.title, i.watch_status, i.source, i.video_id
             FROM knowledge_units u JOIN items i ON i.id = u.item_id
             WHERE u.user_id=? AND u.item_id != ? AND i.status='done'
               AND (u.user_known = 1 OR ((i.created_at < ? OR (i.created_at = ? AND i.id < ?)) {scope}))"""
    args = [uid, item["id"], item["created_at"], item["created_at"], item["id"]]
    if scope:
        sql = sql.format(scope=f"AND i.category_id IN ({','.join('?' * len(scope))})")
        args += scope
    else:
        sql = sql.format(scope="")
    with db.connect() as c:
        return [dict(r) for r in c.execute(sql, args)]


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if w not in STOP and len(w) > 2}


def candidates(new_units: list[dict], existing: list[dict], limit: int = MAX_CANDIDATES) -> list[dict]:
    """The earlier units most likely to overlap with the new ones (keeps the prompt small)."""
    if len(existing) <= limit:
        return existing
    vocab = set()
    for u in new_units:
        vocab |= _words(f"{u.get('concept') or ''} {u['statement']}")

    def score(e):
        w = _words(f"{e.get('concept') or ''} {e['statement']}")
        return len(w & vocab) / (len(w) ** 0.5 or 1) + (2 if e.get("user_known") else 0)
    return sorted(existing, key=score, reverse=True)[:limit]


# ---------------- compare ----------------

COMPARE_SYSTEM = """You compare what a new source teaches with what a learner already has in their library.
Be strict and fair: "known" only when the learner would gain nothing from the new unit. Reply with JSON only."""

COMPARE_PROMPT = """Topic: {topic}

What the learner already has (from earlier sources):
{existing}

New source: "{title}"
{new}

Label EVERY new unit (N1..N{n}):
- "known": an existing unit already says essentially the same thing.
- "builds_on": the idea is there, but this adds real depth (a new detail, number, method or nuance).
- "contradicts": an existing unit says something incompatible.
- "new": nothing comparable exists.
Return {{"labels": [{{"n": 1, "label": "new"|"builds_on"|"known"|"contradicts", "match": "E3" or null,
"note": "max 15 words: what it adds or how it disagrees (builds_on/contradicts only)"}}]}}.
"match" is required for known, builds_on and contradicts. Notes are shown to the learner: never write
E- or N-numbers in them; say "the earlier source" instead."""


def clean_labels(raw, n_new: int, n_existing: int) -> dict[int, dict]:
    """n -> {label, match (0-based index into existing) | None, note}. Unlabelled units count as new."""
    out = {}
    for l in raw if isinstance(raw, list) else []:
        if not isinstance(l, dict):
            continue
        try:
            n = int(l.get("n"))
        except (TypeError, ValueError):
            continue
        if not 1 <= n <= n_new or n in out:
            continue
        label = str(l.get("label") or "").lower().replace("-", "_").replace(" ", "_")
        m = re.fullmatch(r"E?(\d+)", str(l.get("match") or "").strip(), re.I)
        match = int(m.group(1)) - 1 if m and 1 <= int(m.group(1)) <= n_existing else None
        if label not in LABELS or (label != "new" and match is None):
            label, match = "new", None  # a claimed overlap we can't point to doesn't count
        out[n] = {"label": label, "match": match, "note": readable_note(l.get("note"))}
    return out


def readable_note(note) -> str | None:
    """Notes are shown to the learner: replace the prompt's internal E3/N2 numbers with plain words."""
    s = " ".join(str(note or "").split())
    s = re.sub(r"\b[EN]\d+'s\b", "the earlier source's", s)
    s = re.sub(r"\b[EN]\d+\b", "the earlier source", s)
    return s[:160] or None


def compare(uid: int, item_id: int) -> bool:
    item = db.get_item(uid, item_id)
    if not item or item["status"] != "done":
        return False
    new = units_for_item(uid, item_id)
    if not new:
        return False
    existing = candidates(new, earlier_units(uid, item))
    labels: dict[int, dict] = {}
    if existing:
        if not llm.configured():
            db.update_item(item_id, novelty_status="failed", novelty_error="Add OPENROUTER_API_KEY first.")
            return False
        topic = db.category_path(uid, (scope_ids(uid, item) or [None])[0]) or "General"
        prompt = COMPARE_PROMPT.format(
            topic=topic, title=item.get("title") or "", n=len(new),
            existing="\n".join(f"E{k + 1} [{e.get('concept') or '-'}] {e['statement']}  (from \"{e['title']}\")"
                               for k, e in enumerate(existing)),
            new="\n".join(f"N{k + 1} [{u.get('concept') or '-'}] {u['statement']}" for k, u in enumerate(new)))
        data = llm.chat_json(COMPARE_SYSTEM, prompt, max_tokens=4000, timeout=180)
        labels = clean_labels(data.get("labels"), len(new), len(existing))
    with db.connect() as c:
        for k, u in enumerate(new, 1):
            lab = labels.get(k, {"label": "new", "match": None, "note": None})
            match_id = existing[lab["match"]]["id"] if lab["match"] is not None else None
            c.execute("UPDATE knowledge_units SET label=?, match_unit_id=?, note=? WHERE id=?",
                      (lab["label"], match_id, lab["note"], u["id"]))
    recalc(uid, item_id)
    return True


# ---------------- scores ----------------

def unit_novelty(u: dict) -> float:
    """How new one unit is to the learner, 0..1."""
    if u.get("user_known"):
        return 0.0
    label = u.get("label") or "new"
    if label in ("new", "contradicts"):
        return 1.0
    if label == "builds_on":
        return 0.5
    # known: only as known as the earlier item is learned (saved but not watched = half)
    if u.get("match_user_known"):
        return 0.0
    if not u.get("match_item_id"):
        return 1.0  # the earlier item was deleted
    return round(1 - LEARNED.get(u.get("match_watch") or "to_watch", 0.5), 2)


def compute(new: list[dict], existing: list[dict]) -> dict:
    total_w = sum(u["importance"] for u in new) or 1
    gained = sum(u["importance"] * unit_novelty(u) for u in new)
    base = sum(e["importance"] * (1.0 if e.get("user_known") else LEARNED.get(e.get("watch_status") or "to_watch", 0.5))
               for e in existing)
    counts = {l: sum(1 for u in new if (u.get("label") or "new") == l and not u.get("user_known")) for l in LABELS}
    counts["known"] += sum(1 for u in new if u.get("user_known"))
    unwatched = {u["match_item_id"] for u in new if (u.get("label") == "known" and u.get("match_item_id")
                                                    and u.get("match_watch") != "watched" and not u.get("user_known"))}
    return {
        "pct_new": round(100 * gained / total_w),
        "topic_growth": round(100 * gained / base) if base > 0 else None,  # None: first item in the topic
        "counts": counts,
        "units": len(new),
        "earlier_units": len(existing),
        "earlier_items": len({e["item_id"] for e in existing}),
        "known_but_unwatched_items": sorted(unwatched),
    }


def recalc(uid: int, item_id: int) -> dict | None:
    """Recompute scores from stored labels (no AI): used after 'I already know this' or watching."""
    item = db.get_item(uid, item_id)
    if not item:
        return None
    new = units_for_item(uid, item_id)
    if not new or not any(u.get("label") for u in new):
        return None
    scores = compute(new, earlier_units(uid, item))
    scores["topic"] = db.category_path(uid, (scope_ids(uid, item) or [None])[0]) or "your library"
    scores["computed_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    db.update_item(item_id, novelty=json.dumps(scores), novelty_status="ready", novelty_error=None)
    return scores


def recalc_dependents(uid: int, item_id: int) -> int:
    """After an item's watch status changes, rescore later items whose 'known' points came from it."""
    with db.connect() as c:
        ids = [r[0] for r in c.execute(
            """SELECT DISTINCT u.item_id FROM knowledge_units u JOIN knowledge_units m ON m.id = u.match_unit_id
               WHERE u.user_id=? AND m.item_id=?""", (uid, item_id))]
    for i in ids:
        recalc(uid, i)
    return len(ids)


def ensure(uid: int, item_id: int) -> bool:
    """Units (extract if missing) + comparison. Safe to call again (e.g. 'Recheck')."""
    db.update_item(item_id, novelty_status="computing", novelty_error=None)
    try:
        if not units_for_item(uid, item_id):
            extract_units(uid, item_id)
        ok = compare(uid, item_id)
        if not ok:
            db.update_item(item_id, novelty_status="failed",
                           novelty_error="No knowledge units could be read from this item.")
        return ok
    except Exception as e:  # noqa: BLE001
        log.exception("novelty for item %s failed", item_id)
        db.update_item(item_id, novelty_status="failed", novelty_error=str(e)[:300])
        return False


def set_user_known(uid: int, unit_id: int, known: bool) -> int | None:
    """Toggle 'I already know this'. Returns the unit's item id (scores are recomputed)."""
    with db.connect() as c:
        r = c.execute("SELECT item_id FROM knowledge_units WHERE id=? AND user_id=?", (unit_id, uid)).fetchone()
        if not r:
            return None
        c.execute("UPDATE knowledge_units SET user_known=? WHERE id=?", (1 if known else 0, unit_id))
    recalc(uid, r["item_id"])
    return r["item_id"]


def load(item: dict) -> dict | None:
    try:
        return json.loads(item.get("novelty") or "null")
    except ValueError:
        return None


def topic_knowledge(uid: int, cat_id: int) -> dict:
    """How much the user has in a topic (incl. sub-topics): ideas, sources, ideas from finished items."""
    cat = db.get_category(uid, cat_id)
    if not cat:
        return {"ideas": 0, "sources": 0, "learned": 0}
    ids = [cat_id] + ([c["id"] for c in db.list_categories(uid) if c["parent_id"] == cat_id] if not cat["parent_id"] else [])
    with db.connect() as c:
        r = c.execute(f"""SELECT COUNT(*) AS ideas, COUNT(DISTINCT u.item_id) AS sources,
                                 SUM(CASE WHEN i.watch_status='watched' OR u.user_known=1 THEN 1 ELSE 0 END) AS learned
                          FROM knowledge_units u JOIN items i ON i.id = u.item_id
                          WHERE u.user_id=? AND i.category_id IN ({','.join('?' * len(ids))})""",
                      (uid, *ids)).fetchone()
    return {"ideas": r["ideas"] or 0, "sources": r["sources"] or 0, "learned": r["learned"] or 0}


def backfill(uid: int) -> int:
    """Score every summarized item that has no score yet, OLDEST first (each against what came before)."""
    with db.connect() as c:
        ids = [r[0] for r in c.execute(
            "SELECT id FROM items WHERE user_id=? AND status='done' AND novelty IS NULL ORDER BY created_at, id", (uid,))]
    return sum(1 for i in ids if ensure(uid, i))
