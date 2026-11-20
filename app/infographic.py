"""One-page infographic per video.

The model only extracts *content* into a fixed structure (headline, big idea, numbers, key ideas,
a flow, a comparison, takeaways). The app draws it with its own template, so every infographic is
readable, consistent and safe, and numbers are checked against the video's summary so none are
invented.
"""
import json
import logging
import re
import zlib

from . import db, llm

log = logging.getLogger("vault.infographic")

SYSTEM = """You design one-page infographics that summarize a talk or article for someone who
hasn't watched it. You extract the most important content into a fixed structure; a designer lays it
out. Be concrete and punchy: short phrases, real numbers, no filler. Use only facts from the source.
Reply with JSON only."""

PROMPT = """Source: "{title}" by {channel}{duration}
Topic: {topic}

Brief: {brief}

Key points:
{points}

Outline:
{outline}

Mentioned: {mentions}

Return JSON:
{{
  "headline": "4-9 word title that says what this is about (not the video title)",
  "big_idea": "the single core message, max 25 words",
  "stats": [{{"value": "short number as stated in the source, e.g. 50,000 or 99.9% or 3x", "label": "what it measures, max 8 words"}}],
  "sections": [{{"icon": "one emoji", "title": "max 5 words", "text": "max 22 words"}}],
  "flow": {{"title": "max 6 words", "steps": [{{"label": "max 4 words", "detail": "max 12 words"}}]}},
  "compare": {{"title": "max 6 words", "left": {{"label": "max 4 words", "points": ["max 8 words"]}},
               "right": {{"label": "max 4 words", "points": ["max 8 words"]}}}},
  "takeaways": ["max 14 words"]
}}
Rules:
- Ignore sponsor segments, ads and self-promotion (courses, discount codes, "link in description").
- stats: 0-4 items. ONLY numbers that appear in the source above; never estimate or invent. [] if none.
- sections: 4-6 key ideas, each with a fitting emoji.
- flow: a process, pipeline, architecture or sequence the source describes, 3-6 steps; null if there isn't one.
- compare: only if the source contrasts two things (before/after, X vs Y, old vs new), 2-4 points each; else null.
- takeaways: exactly 3 practical, actionable lessons."""

# Colour schemes; each topic always gets the same one.
PALETTES = ["indigo", "teal", "orange", "rose", "emerald", "violet", "sky", "amber"]


def palette_for(topic: str | None) -> str:
    top = (topic or "General").split(" › ")[0].strip().lower()
    return PALETTES[zlib.crc32(top.encode()) % len(PALETTES)]


def _clip(v, n: int) -> str:
    s = " ".join(str(v or "").split())
    return s if len(s) <= n else s[: n - 1].rstrip(" ,.;:") + "…"


def _numbers(text: str) -> set[str]:
    """Digits-only forms of the numbers in a text: '50,000' -> '50000', '99.9%' -> '99.9'."""
    return {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text or "")}


def _icon(v) -> str:
    s = str(v or "").strip()
    # A short emoji/symbol only; anything wordy falls back to a bullet.
    return s if s and len(s) <= 4 and not re.search(r"[A-Za-z0-9<>&]", s) else "◆"


PROMO = re.compile(r"\b(sponsor(ed|s|ship)?|promo(tion)?( code)?|discount|coupon|affiliate|"
                   r"link in (the )?description|paid partnership)\b", re.I)


def _is_promo(*texts, names: tuple[str, ...] = ()) -> bool:
    """Ad segments aren't what the video is about; the model doesn't always skip them, so check too."""
    for t in texts:
        t = str(t or "")
        if PROMO.search(t) or any(re.search(rf"\b{re.escape(n)}\b", t, re.I) for n in names):
            return True
    return False


_promo = _is_promo


def without_ads(item: dict) -> tuple[dict, tuple[str, ...]]:
    """The item's summary minus sponsor segments, plus the sponsors' names.

    The summary already labels ads (a mention noted as the video's sponsor, an outline section like
    "X Sponsorship"), so remove them before the model sees anything; their numbers then also fail
    the stats check.
    """
    sponsors = tuple(m["name"] for m in item.get("mentions") or []
                     if isinstance(m, dict) and m.get("name") and _is_promo(m.get("note")))
    clean_item = dict(item)
    clean_item["mentions"] = [m for m in item.get("mentions") or []
                              if isinstance(m, dict) and m.get("name") not in sponsors and not _is_promo(m.get("note"))]
    clean_item["sections"] = [s for s in item.get("sections") or [] if isinstance(s, dict)
                              and not _is_promo(s.get("title"), s.get("summary"), names=sponsors)]
    clean_item["key_points"] = [p for p in item.get("key_points") or [] if not _is_promo(p, names=sponsors)]
    return clean_item, sponsors


def source_text(item: dict) -> str:
    parts = [item.get("title"), item.get("brief"), *(item.get("key_points") or [])]
    for s in item.get("sections") or []:
        parts += [s.get("title"), s.get("summary")]
    for m in item.get("mentions") or []:
        parts += [m.get("name"), m.get("note")]
    return "\n".join(p for p in parts if p)


def clean(raw: dict, source: str, sponsors: tuple[str, ...] = ()) -> dict | None:
    """Validate and trim the model's output; drop any number not present in the source, and ads."""
    if not isinstance(raw, dict):
        return None

    def _is_promo(*texts):
        return _promo(*texts, names=sponsors)
    known = _numbers(source)
    stats = []
    for s in raw.get("stats") or []:
        if not isinstance(s, dict):
            continue
        # Never shorten a value: a cut-off number would be a wrong number. Too long = not a stat.
        value, label = " ".join(str(s.get("value") or "").split()), _clip(s.get("label"), 60)
        nums = _numbers(value)
        if _is_promo(value, label):
            continue
        if value and len(value) <= 18 and label and nums and nums <= known:  # every number from the source
            stats.append({"value": value, "label": label})
    sections = [{"icon": _icon(s.get("icon")), "title": _clip(s.get("title"), 40), "text": _clip(s.get("text"), 170)}
                for s in raw.get("sections") or [] if isinstance(s, dict) and s.get("title") and s.get("text")
                and not _is_promo(s.get("title"), s.get("text"))][:6]
    flow = None
    f = raw.get("flow")
    if isinstance(f, dict):
        steps = [{"label": _clip(s.get("label"), 32), "detail": _clip(s.get("detail"), 90)}
                 for s in f.get("steps") or [] if isinstance(s, dict) and s.get("label")][:6]
        if len(steps) >= 3:
            flow = {"title": _clip(f.get("title") or "How it works", 50), "steps": steps}
    compare = None
    c = raw.get("compare")
    if isinstance(c, dict) and isinstance(c.get("left"), dict) and isinstance(c.get("right"), dict):
        sides = []
        for side in (c["left"], c["right"]):
            pts = [_clip(p, 70) for p in side.get("points") or [] if str(p or "").strip()][:4]
            sides.append({"label": _clip(side.get("label"), 32), "points": pts})
        if all(s["label"] and len(s["points"]) >= 2 for s in sides):
            compare = {"title": _clip(c.get("title") or "Compared", 50), "left": sides[0], "right": sides[1]}
    takeaways = [_clip(t, 120) for t in raw.get("takeaways") or [] if str(t or "").strip() and not _is_promo(t)][:3]
    headline = _clip(raw.get("headline"), 80)
    if not headline or len(sections) < 3:
        return None
    return {"headline": headline, "big_idea": _clip(raw.get("big_idea"), 200), "stats": stats[:4],
            "sections": sections, "flow": flow, "compare": compare, "takeaways": takeaways}


def generate(uid: int, item_id: int) -> bool:
    item = db.get_item(uid, item_id)
    if not item or item["status"] != "done":
        return False
    if not llm.configured():
        db.update_item(item_id, infographic_status="failed", infographic_error="Add OPENROUTER_API_KEY to .env.local first.")
        return False
    db.update_item(item_id, infographic_status="generating", infographic_error=None)
    item, sponsors = without_ads(item)
    dur = item.get("duration_seconds")
    outline = "\n".join(f"- {s.get('title', '')}: {s.get('summary', '')}" for s in item.get("sections") or [])
    prompt = PROMPT.format(
        title=item.get("title") or "", channel=item.get("channel") or "unknown",
        duration=f", {dur // 60} min" if dur else "", topic=item.get("category") or "General",
        brief=item.get("brief") or "-", points="\n".join(f"- {p}" for p in item.get("key_points") or []) or "-",
        outline=outline or "-",
        mentions="; ".join(f"{m.get('name')} ({m.get('note', '')})" for m in item.get("mentions") or []) or "-")
    try:
        data = clean(llm.chat_json(SYSTEM, prompt, max_tokens=2000, timeout=120), source_text(item), sponsors)
    except Exception as e:  # noqa: BLE001
        log.exception("infographic for item %s failed", item_id)
        db.update_item(item_id, infographic_status="failed", infographic_error=str(e)[:300])
        return False
    if not data:
        db.update_item(item_id, infographic_status="failed", infographic_error="The model's answer was incomplete. Try again.")
        return False
    db.update_item(item_id, infographic=json.dumps(data, ensure_ascii=False), infographic_status="ready",
                   infographic_error=None)
    return True


def load(item: dict) -> dict | None:
    try:
        return json.loads(item.get("infographic") or "null")
    except ValueError:
        return None


def backfill(uid: int) -> int:
    """Make infographics for summarized items that don't have one. Returns how many were made."""
    with db.connect() as c:
        ids = [r[0] for r in c.execute(
            "SELECT id FROM items WHERE user_id=? AND status='done' AND infographic IS NULL ORDER BY id", (uid,))]
    return sum(1 for i in ids if generate(uid, i))
