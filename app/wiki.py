"""The knowledge-base layer, after Karpathy's "LLM Wiki" idea.

1. Topic pages: for each topic, the LLM writes one page that combines every source filed there,
   with citations back to the exact video and timestamp, and [[links]] to related topics.
2. Ask my library: answer questions from your own transcripts, summaries and topic pages,
   citing where each part of the answer came from.
3. Obsidian export: everything as linked markdown files.
"""
import io
import json
import logging
import re
import threading
import zipfile
from collections import defaultdict
from datetime import datetime, timezone

from markdown_it import MarkdownIt

from . import db, llm

log = logging.getLogger("vault.wiki")
_md = MarkdownIt("commonmark", {"html": False, "linkify": False}).enable("table")


# ---------------- small helpers ----------------

def fmt_ts(sec) -> str:
    if sec is None:
        return ""
    sec = int(sec)
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def parse_ts(ts: str) -> int:
    parts = [int(p) for p in ts.split(":")]
    sec = 0
    for p in parts:
        sec = sec * 60 + p
    return sec


def item_link(item: dict, start: int | None = None) -> str:
    """Where a citation should take you: the moment in the video, else the saved item."""
    if item.get("source") == "youtube" and item.get("video_id"):
        return f"https://www.youtube.com/watch?v={item['video_id']}" + (f"&t={int(start)}s" if start else "")
    return f"/items/{item['id']}"


def to_html(markdown_text: str) -> str:
    # html=False: anything HTML-like the model writes is shown as text, never run.
    return _md.render(markdown_text or "")


CITE_GROUP = re.compile(r"\[((?:[SE]\d+)(?:\s*[@ ]\s*\d{1,2}(?::\d{2}){1,2})?"
                        r"(?:\s*[,;]\s*(?:[SE]\d+)(?:\s*[@ ]\s*\d{1,2}(?::\d{2}){1,2})?)*)\](?!\()")
CITE_ONE = re.compile(r"([SE])(\d+)(?:\s*[@ ]\s*(\d{1,2}(?::\d{2}){1,2}))?")
WIKI_LINK = re.compile(r"\[\[([^\[\]|]+)(?:\|([^\[\]]+))?\]\]")


def rewrite_citations(text: str, resolve) -> str:
    """Replace [S1 12:34, S3] groups using resolve(letter, n, seconds|None) -> markdown or None."""
    def group(m):
        parts = []
        for one in CITE_ONE.finditer(m.group(1)):
            letter, n, ts = one.group(1), int(one.group(2)), one.group(3)
            out = resolve(letter, n, parse_ts(ts) if ts else None)
            if out:
                parts.append(out)
        return f"[{', '.join(parts)}]" if parts else ""
    return CITE_GROUP.sub(group, text)


def rewrite_wiki_links(text: str, resolve) -> str:
    """[[Topic]] / [[Topic|label]] -> resolve(name, label) -> markdown."""
    return WIKI_LINK.sub(lambda m: resolve(m.group(1).strip(), (m.group(2) or m.group(1)).strip()), text)


def topic_link_resolver(uid: int):
    names = {c["name"].lower(): c for c in db.list_categories(uid)}

    def resolve(name, label):
        c = names.get(name.lower())
        return f"[{label}](/topics/{c['id']})" if c else f"**{label}**"
    return resolve


# ---------------- 1. topic pages ----------------

PAGE_SYSTEM = """You maintain a personal knowledge wiki built from talks, podcasts and articles the
user has saved. You write the page for one topic by synthesizing ALL of its sources into a single
coherent explanation, the way a great textbook chapter or Wikipedia article would, not a list of
per-video summaries. Be concrete (numbers, tools, names), faithful to the sources, and never invent
facts. Write GitHub-flavoured markdown only (no HTML)."""

PAGE_PROMPT = """Topic: {path}

Other topics in this wiki (link them as [[Exact Name]] when genuinely related):
{others}

Sources filed under this topic, numbered:
{sources}

Write the wiki page for "{name}". Structure:

# {name}
A 2-4 sentence overview: what this topic is and why it matters.

## Key ideas
The main concepts, each as a ### heading followed by an explanation that combines what the
sources say. This is the heart of the page.

## Where sources agree and differ
Only if there is something worth noting; otherwise skip this section.

## Practical takeaways
Concrete, actionable bullets.

## Tools and resources
Consolidated list of tools, models, papers and books mentioned, one line each.

## Open questions
What these sources don't cover or leave unresolved: good things to watch or read next.

## Related topics
[[links]] to related topics from the list above only. Skip if none.

Rules:
- Cite every claim: [S2] for a source, [S2 12:34] for a moment in a video (use outline timestamps),
  several as [S1, S3 4:05].
- Length should match the material: about 250 words for one short source, up to 1500 for many.
- Don't add a "Sources" list at the end; it is added automatically."""


def _source_block(n: int, it: dict) -> str:
    lines = [f'[S{n}] "{it.get("title") or it["url"]}" by {it.get("channel") or "unknown"}'
             + (f", {it['published']}" if it.get("published") else "")
             + (f", {fmt_ts(it['duration_seconds'])} long" if it.get("duration_seconds") else "")
             + (" (video)" if it["source"] == "youtube" else " (article)")]
    if it.get("brief"):
        lines.append(f"Brief: {it['brief']}")
    if it.get("key_points"):
        lines.append("Key points:\n" + "\n".join(f"- {p}" for p in it["key_points"]))
    if it.get("sections"):
        out = []
        for s in it["sections"]:
            ts = f"[{fmt_ts(s['start_seconds'])}] " if isinstance(s.get("start_seconds"), int) else ""
            out.append(f"- {ts}{s.get('title', '')}: {s.get('summary', '')}")
        lines.append("Outline:\n" + "\n".join(out))
    if it.get("mentions"):
        lines.append("Mentioned: " + "; ".join(
            f"{m.get('name')} ({m.get('kind', 'other')}): {m.get('note', '')}" for m in it["mentions"]))
    if (it.get("notes") or "").strip():
        lines.append(f"The user's own notes: {it['notes'].strip()}")
    return "\n".join(lines)


_locks: dict[int, threading.Lock] = defaultdict(threading.Lock)
_rebuild_again: set[int] = set()


def build_topic_page(uid: int, cat_id: int) -> None:
    """(Re)write a topic page. Safe to call from several threads: builds of one topic never overlap,
    and a request that arrives mid-build triggers one more build afterwards."""
    lock = _locks[cat_id]
    if not lock.acquire(blocking=False):
        _rebuild_again.add(cat_id)
        return
    try:
        while True:
            _rebuild_again.discard(cat_id)
            _build_once(uid, cat_id)
            if cat_id not in _rebuild_again:
                break
    finally:
        lock.release()


def _build_once(uid: int, cat_id: int) -> None:
    cat = db.get_category(uid, cat_id)
    if not cat:
        return
    items = db.items_in_topic(uid, cat_id)
    if not items:
        db.save_topic_page(uid, cat_id, content=None, sources=[], status="none", stale=0, error=None)
        db.replace_chunks(uid, category_id=cat_id, chunks=[])
        return
    if not llm.configured():
        db.save_topic_page(uid, cat_id, status="failed", error="Add OPENROUTER_API_KEY to .env first.")
        return
    db.save_topic_page(uid, cat_id, status="building", error=None)
    path = db.category_path(uid, cat_id)
    others = []  # topics that have content, for [[links]]
    for t in db.category_tree(uid):
        others += [n["name"] for n in [t, *t["children"]] if n["total"] and n["id"] != cat_id]
    prompt = PAGE_PROMPT.format(
        path=path, name=cat["name"],
        others="\n".join(f"- {o}" for o in sorted(set(others))) or "(none yet)",
        sources="\n\n".join(_source_block(i + 1, it) for i, it in enumerate(items)),
    )
    try:
        content = llm.chat_text(PAGE_SYSTEM, prompt, max_tokens=6000)
    except Exception as e:  # noqa: BLE001
        log.exception("topic page %s failed", cat_id)
        db.save_topic_page(uid, cat_id, status="failed", error=str(e)[:400])
        return
    db.save_topic_page(uid, cat_id, content=content, sources=[it["id"] for it in items], status="ready",
                       stale=0, error=None, updated_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"))
    # Make the page searchable for "Ask my library".
    plain = re.sub(r"\[S\d+[^\]]*\]", "", content)
    db.replace_chunks(uid, category_id=cat_id,
                      chunks=[(f"Topic page: {path}\n{p}", None, "topic") for p in _split(plain, 1500)])
    if cat.get("parent_id"):
        db.mark_topics_stale(uid, [cat["parent_id"]])


def render_topic_page(uid: int, page: dict) -> tuple[str, list[dict]]:
    """HTML for a topic page + its numbered source list."""
    items = {i: db.get_item(uid, i) for i in page["sources"]}
    order = [items.get(i) for i in page["sources"]]

    def cite(letter, n, sec):
        it = order[n - 1] if letter == "S" and 0 < n <= len(order) else None
        if not it:
            return None
        label = f"{n} · {fmt_ts(sec)}" if sec is not None else str(n)
        return f"[{label}]({item_link(it, sec) if sec is not None else '/items/%d' % it['id']})"

    text = rewrite_citations(page.get("content") or "", cite)
    text = rewrite_wiki_links(text, topic_link_resolver(uid))
    sources = [dict(n=n + 1, item=it) for n, it in enumerate(order) if it]
    return to_html(text), sources


# ---------------- 2. ask my library ----------------

def _split(text: str, size: int) -> list[str]:
    paras, out, cur = re.split(r"\n\s*\n|\n", text or ""), [], ""
    for p in paras:
        p = p.strip()
        if not p:
            continue
        if len(cur) + len(p) > size and cur:
            out.append(cur)
            cur = ""
        while len(p) > size:
            out.append(p[:size])
            p = p[size:]
        cur = f"{cur}\n{p}" if cur else p
    if cur:
        out.append(cur)
    return out


TS_LINE = re.compile(r"^\[(\d+):(\d{2}):(\d{2})\]\s*(.*)$")


def index_item(uid: int, item_id: int) -> None:
    """(Re)build the search index entries for one saved item."""
    it = db.get_item(uid, item_id)
    if not it or it["status"] != "done":
        db.delete_item_chunks(uid, item_id)
        return
    title = it.get("title") or it["url"]
    chunks: list[tuple[str, int | None, str]] = []
    summary = "\n".join(filter(None, [
        title, it.get("channel"), it.get("category"), it.get("brief"),
        *[f"- {p}" for p in it.get("key_points") or []],
        "Tags: " + ", ".join(it.get("tags") or []) if it.get("tags") else "",
        "Mentions: " + ", ".join(f"{m.get('name')} ({m.get('note', '')})" for m in it.get("mentions") or []),
    ]))
    chunks.append((summary, None, "summary"))
    for s in it.get("sections") or []:
        chunks.append((f"{title} - {s.get('title', '')}: {s.get('summary', '')}",
                       s.get("start_seconds") if isinstance(s.get("start_seconds"), int) else None, "summary"))
    if (it.get("notes") or "").strip():
        chunks.append((f"My notes on {title}:\n{it['notes']}", None, "notes"))
    transcript = it.get("transcript") or ""
    if it["source"] == "youtube":
        cur, start = [], None
        for line in transcript.splitlines():
            m = TS_LINE.match(line)
            if not m:
                continue
            sec = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
            if start is None:
                start = sec
            cur.append(m.group(4))
            if sum(len(x) + 1 for x in cur) > 1200:
                chunks.append((" ".join(cur), start, "transcript"))
                cur, start = [], None
        if cur:
            chunks.append((" ".join(cur), start, "transcript"))
    else:
        chunks += [(p, None, "text") for p in _split(transcript, 1200)]
    db.replace_chunks(uid, item_id=item_id, chunks=chunks)


def backfill_index() -> int:
    n = 0
    for item_id, uid in db.unindexed_done_items():
        try:
            index_item(uid, item_id)
            n += 1
        except Exception:  # noqa: BLE001
            log.exception("indexing item %s failed", item_id)
    return n


STOP = set("""a an and are as at be by can do does for from has have how i in is it its me my of on or
should so than that the their them then there these they this to us vs was we what when where which who
why will with would you your about into over under between explain tell show give list""".split())

EXPAND_SYSTEM = "You turn a question into search keywords for a full-text index. Reply with JSON only."
EXPAND_PROMPT = """Question: {q}

Return {{"terms": [...]}}: 6-12 keywords or short phrases (1-3 words) likely to appear in transcripts
that answer it. Include the important words from the question, synonyms, expansions of acronyms
(and the acronyms themselves), and closely related technical terms."""

ANSWER_SYSTEM = """You answer questions using ONLY excerpts from the user's own library of saved
videos, articles, notes and wiki pages. Be specific and practical. Cite the excerpt behind every
claim as [E3] (several: [E1, E4]). If the excerpts don't contain the answer, say so plainly, say what
the library does cover that is closest, and don't fill gaps from general knowledge unless you clearly
label it "(general knowledge, not from your library)". Markdown only, no HTML."""

ANSWER_PROMPT = """Question: {q}

Excerpts from the library:
{excerpts}

Answer the question. Start with the direct answer, then supporting detail. Keep it under 400 words
unless the question needs more."""


def _fts_query(terms: list[str]) -> str:
    out = []
    for t in terms:
        words = [w for w in re.findall(r"[A-Za-z0-9]+", t.lower()) if w not in STOP or len(terms) == 1]
        if not words:
            continue
        out.append(f'"{" ".join(words)}"' if len(words) > 1 else words[0])
    return " OR ".join(dict.fromkeys(out))


def ask(uid: int, question: str) -> dict:
    question = question.strip()[:1000]
    terms = [w for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9+.-]*", question) if w.lower() not in STOP]
    try:
        extra = llm.chat_json(EXPAND_SYSTEM, EXPAND_PROMPT.format(q=question), max_tokens=300, timeout=60)
        terms += [str(t) for t in extra.get("terms") or []][:15]
    except Exception:  # noqa: BLE001 - fall back to the question's own words
        log.exception("query expansion failed")
    hits = []
    q = _fts_query(terms)
    if q:
        try:
            hits = db.search_chunks(uid, q, limit=60)
        except Exception:  # noqa: BLE001 - odd FTS syntax; retry with plain words
            hits = db.search_chunks(uid, _fts_query(re.findall(r"[A-Za-z0-9]+", " ".join(terms))), limit=60)

    # Keep the best excerpts, but not too many from one source, so the answer draws on several.
    picked, per_source, total = [], defaultdict(int), 0
    for h in hits:
        key = ("item", h["item_id"]) if h["item_id"] is not None else ("topic", h["category_id"])
        if per_source[key] >= 3 or total > 22000:
            continue
        per_source[key] += 1
        total += len(h["text"])
        picked.append(h)
        if len(picked) >= 14:
            break

    refs, blocks, cache = [], [], {}
    for n, h in enumerate(picked, 1):
        if h["item_id"] is not None:
            it = cache.get(h["item_id"]) or db.get_item(uid, h["item_id"])
            cache[h["item_id"]] = it
            if not it:
                continue
            start = h["start_seconds"]
            where = f" at {fmt_ts(start)}" if start is not None else ""
            label = {"notes": "your notes on", "summary": "summary of"}.get(h["kind"], "")
            blocks.append(f'[E{n}] From {label + " " if label else ""}"{it["title"]}" ({it.get("channel") or ""}){where}:\n{h["text"]}')
            refs.append({"n": n, "kind": h["kind"], "item_id": it["id"], "title": it["title"],
                         "start": start, "url": item_link(it, start) if start is not None else f"/items/{it['id']}"})
        else:
            path = db.category_path(uid, h["category_id"]) or "topic"
            blocks.append(f'[E{n}] From the wiki page "{path}":\n{h["text"]}')
            refs.append({"n": n, "kind": "topic", "category_id": h["category_id"], "title": f"Topic page: {path}",
                         "start": None, "url": f"/topics/{h['category_id']}"})

    if not blocks:
        answer = ("I couldn't find anything about that in your library yet. "
                  "Try different words, or save some videos on this topic first.")
    else:
        answer = llm.chat_text(ANSWER_SYSTEM, ANSWER_PROMPT.format(q=question, excerpts="\n\n".join(blocks)),
                               max_tokens=2500, timeout=120)
    qid = db.save_question(uid, question, answer, refs)
    return {"id": qid, "question": question, "answer": answer, "refs": refs}


def render_answer(uid: int, answer: str, refs: list[dict]) -> str:
    by_n = {r["n"]: r for r in refs}

    def cite(letter, n, sec):
        r = by_n.get(n) if letter == "E" else None
        if not r:
            return None
        label = f"{n} · {fmt_ts(r['start'])}" if r.get("start") is not None else str(n)
        return f"[{label}]({r['url']})"
    return to_html(rewrite_wiki_links(rewrite_citations(answer or "", cite), topic_link_resolver(uid)))


# ---------------- 3. Obsidian export ----------------

def _safe_name(name: str, used: set[str]) -> str:
    base = re.sub(r'[\\/:*?"<>|#^\[\]]+', " ", name or "Untitled")
    base = " ".join(base.split()).strip(" .")[:90] or "Untitled"
    n, out = 1, base
    while out.lower() in used:
        n += 1
        out = f"{base} ({n})"
    used.add(out.lower())
    return out


def _yaml(v) -> str:
    return json.dumps(v, ensure_ascii=False)


def export_obsidian(uid: int) -> bytes:
    """A zip of linked markdown notes: one per topic, source and transcript, plus a home note."""
    tree = db.category_tree(uid)
    items = db.all_done_items(uid)
    used: set[str] = set()
    files: dict[str, str] = {}
    root = "Video Vault"

    # Note names first, so every note can link to every other one.
    topic_note = {}
    for t in tree:
        topic_note[t["id"]] = _safe_name(t["name"], used)
        for s in t["children"]:
            topic_note[s["id"]] = _safe_name(s["name"], used)
    src_note = {it["id"]: _safe_name(it.get("title") or it["url"], used) for it in items}
    by_cat = defaultdict(list)
    for it in items:
        by_cat[it.get("category_id")].append(it)
    cat_by_name = {c["name"].lower(): c["id"] for c in db.list_categories(uid)}

    def obsidian_text(content: str, order: list[dict]) -> str:
        def cite(letter, n, sec):
            it = order[n - 1] if letter == "S" and 0 < n <= len(order) else None
            if not it or it["id"] not in src_note:
                return None
            link = f"[[{src_note[it['id']]}|S{n}]]"
            return f"{link} · [{fmt_ts(sec)}]({item_link(it, sec)})" if sec is not None and it["source"] == "youtube" else link

        def wl(name, label):
            cid = cat_by_name.get(name.lower())
            return f"[[{topic_note[cid]}|{label}]]" if cid in topic_note else label
        return rewrite_wiki_links(rewrite_citations(content, cite), wl)

    def topic_file(cat: dict, parent: dict | None) -> str:
        page = db.get_topic_page(uid, cat["id"])
        own = by_cat.get(cat["id"], [])
        children = cat.get("children", [])
        fm = ["---", "type: topic", f"topic: {_yaml(cat['name'])}"]
        if parent:
            fm.append(f"parent: {_yaml('[[' + topic_note[parent['id']] + ']]')}")
        if page and page.get("updated_at"):
            fm.append(f"page_updated: {_yaml(page['updated_at'])}")
        fm.append("---")
        body = []
        if page and page.get("content"):
            order = [db.get_item(uid, i) for i in page["sources"]]
            order = [o for o in order if o]
            body.append(obsidian_text(page["content"], order))
            body.append("\n## Sources\n" + "\n".join(f"{n}. [[{src_note[o['id']]}]]" for n, o in enumerate(order, 1)
                                                       if o["id"] in src_note))
        else:
            body.append(f"# {cat['name']}\n\n_No topic page written yet. Build it in Video Vault (Topics)._")
            if own:
                body.append("\n## Sources\n" + "\n".join(f"- [[{src_note[o['id']]}]]" for o in own))
        if children:
            body.append("\n## Sub-topics\n" + "\n".join(f"- [[{topic_note[c['id']]}]]" for c in children))
        if parent:
            body.append(f"\nPart of [[{topic_note[parent['id']]}]].")
        return "\n".join(fm) + "\n\n" + "\n".join(body) + "\n"

    for t in tree:
        if not t["total"]:
            continue
        files[f"{root}/Topics/{topic_note[t['id']]}.md"] = topic_file(t, None)
        for s in t["children"]:
            files[f"{root}/Topics/{topic_note[t['id']]}/{topic_note[s['id']]}.md"] = topic_file(s, t)

    for it in items:
        name = src_note[it["id"]]
        cat_id = it.get("category_id")
        fm = ["---", f"type: {({'youtube': 'video', 'paper': 'paper'}).get(it['source'], 'article')}",
              f"title: {_yaml(it.get('title') or '')}", f"url: {_yaml(it['url'])}",
              f"channel: {_yaml(it.get('channel') or '')}"]
        if it.get("authors"):
            fm.append(f"authors: {_yaml(it['authors'])}")
        if it.get("published"):
            fm.append(f"published: {_yaml(it['published'])}")
        if it.get("duration_seconds"):
            fm.append(f"duration: {_yaml(fmt_ts(it['duration_seconds']))}")
        if cat_id in topic_note:
            fm.append(f"topic: {_yaml('[[' + topic_note[cat_id] + ']]')}")
        fm.append("tags: " + _yaml([re.sub(r"\s+", "-", t) for t in it.get("tags") or []]))
        fm.append(f"saved: {_yaml((it.get('created_at') or '')[:10])}")
        fm.append("---")
        body = [f"# {it.get('title') or it['url']}"]
        if it["source"] == "youtube":
            body.append(f"\n![]({it['url']})")
        body.append(f"\n**Topic:** [[{topic_note[cat_id]}]]" if cat_id in topic_note else "")
        if it.get("brief"):
            body.append(f"\n## Brief\n{it['brief']}")
        if it.get("key_points"):
            body.append("\n## Key points\n" + "\n".join(f"- {p}" for p in it["key_points"]))
        if it.get("sections"):
            rows = []
            for s in it["sections"]:
                st = s.get("start_seconds")
                ts = f"[{fmt_ts(st)}]({item_link(it, st)}) " if isinstance(st, int) and it["source"] == "youtube" else ""
                rows.append(f"- {ts}**{s.get('title', '')}**: {s.get('summary', '')}")
            body.append("\n## Outline\n" + "\n".join(rows))
        if it.get("mentions"):
            body.append("\n## Mentioned\n" + "\n".join(
                f"- **{m.get('name')}** ({m.get('kind', 'other')}): {m.get('note', '')}" for m in it["mentions"]))
        if (it.get("notes") or "").strip():
            body.append(f"\n## My notes\n{it['notes'].strip()}")
        if it.get("transcript"):
            body.append(f"\nFull text: [[{name} (transcript)]]")
            files[f"{root}/Transcripts/{name} (transcript).md"] = (
                f"---\ntype: transcript\nsource: {_yaml('[[' + name + ']]')}\n---\n\n"
                f"# {it.get('title') or it['url']} (transcript)\n\n{it['transcript']}\n")
        files[f"{root}/Sources/{name}.md"] = "\n".join(fm) + "\n\n" + "\n".join(b for b in body if b) + "\n"

    questions = db.list_questions(uid, limit=500)
    if questions:
        qa = ["# Questions I asked my library\n"]
        for q in questions:
            def cite(letter, n, sec, _refs={r["n"]: r for r in q["refs"]}):
                r = _refs.get(n)
                if not r:
                    return None
                if r.get("item_id") in src_note:
                    link = f"[[{src_note[r['item_id']]}|E{n}]]"
                    return f"{link} · [{fmt_ts(r['start'])}]({r['url']})" if r.get("start") is not None and r["url"].startswith("http") else link
                if r.get("category_id") in topic_note:
                    return f"[[{topic_note[r['category_id']]}|E{n}]]"
                return None
            qa.append(f"## {q['question']}\n_{q['created_at'][:16]}_\n\n{rewrite_citations(q['answer'] or '', cite)}\n")
        files[f"{root}/Questions.md"] = "\n".join(qa)

    home = [f"# Video Vault\n\nExported {datetime.now().strftime('%Y-%m-%d %H:%M')}: "
            f"{len(items)} sources across {sum(1 for t in tree if t['total'])} topics.\n"]
    for t in tree:
        if not t["total"]:
            continue
        home.append(f"- [[{topic_note[t['id']]}]] ({t['total']})")
        home += [f"    - [[{topic_note[s['id']]}]] ({s['total']})" for s in t["children"]]
    if questions:
        home.append("\nSee also: [[Questions]]")
    files[f"{root}/Video Vault.md"] = "\n".join(home) + "\n"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for path, text in files.items():
            z.writestr(path, text)
    return buf.getvalue()
