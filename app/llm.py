"""Summarize a transcript / article with an OpenAI-compatible chat API (OpenRouter by default)."""
import json
import os
import re

import httpx
import json_repair

# DeepSeek V4.1 Flash has a ~1M-token context; ~1.5M chars keeps us well inside it.
MAX_CHARS = 1_500_000

SYSTEM = """You are a meticulous research assistant who turns long technical talks, podcasts,
articles and research papers into study notes. Be concrete: keep numbers, names of tools, models, papers,
companies and people exactly as said. Fix obvious auto-caption mistakes when you are confident
(e.g. "rack" -> "RAG", "light lm" -> "LiteLLM"), otherwise keep the original wording.
Never invent content that is not in the source. Reply with JSON only."""

FILING_RULES = """Filing rules:
- "category" is the top-level topic. Reuse an existing one whenever it reasonably fits,
  spelled exactly as above. Only invent a new top-level topic when nothing fits; make it
  broad (e.g. "Robotics", "Health", "Career").
- "subcategory" is a narrower sub-topic inside that category (e.g. under "AI System Design":
  "Agentic System Design", "LLM Apps System Design", "RAG Systems"). Reuse an existing
  sub-topic if it fits; otherwise create a new one that future items could also share.
  Not too narrow: never a sub-topic that only fits this one item. Don't repeat the parent's
  name inside the sub-topic (under "AI System Design" write "Fundamentals", not
  "AI System Design Fundamentals").
- Names: Title Case, 1-4 words, no punctuation other than hyphens and "&".
  Never create a near-duplicate of an existing name (e.g. "RAG System" vs "RAG Systems")."""

TREE_INTRO = """The user files everything into a two-level topic tree. Current tree
(top-level topic, with its sub-topics indented):
{categories}

"""

PROMPT = TREE_INTRO + FILING_RULES.replace("{", "{{").replace("}", "}}") + """

Source type: {source}
Title: {title}
Channel / site: {channel}
Description: {description}

Return a JSON object with these keys:
- "category": top-level topic (see filing rules).
- "subcategory": sub-topic inside that category (see filing rules).
- "tags": 3-8 short lowercase topic tags.
- "brief": 2-4 sentence summary of what this is about and why it matters.
- "key_points": 6-15 of the most important points, each one self-contained and specific
  (include numbers, tools and recommendations). Plain strings.
- "sections": the outline of the content in order, 3-12 items, each
  {{"title": str, "start_seconds": int or null, "summary": str (1-2 sentences)}}.
  For videos use the transcript timestamps for start_seconds; for articles and papers use null.
- "mentions": tools, models, papers, books, companies or people worth looking up,
  each {{"name": str, "kind": "tool"|"model"|"paper"|"book"|"company"|"person"|"other", "note": str}}.
  Max 20.
- "knowledge_units": 15-40 small, self-contained ideas this source teaches, covering ALL of its
  substantive content (not only the highlights). Each
  {{"concept": "2-5 word lowercase concept name, e.g. semantic caching",
    "statement": "one specific fact, technique, number, trade-off or claim, max 30 words, understandable on its own",
    "importance": 3 for a core idea, 2 for useful, 1 for a minor detail,
    "start_seconds": int or null (where in the video it is explained; null for articles and papers)}}.
  One idea per unit. No sponsor or promotional content.
{kind_rules}
CONTENT:
{content}"""

SOURCE_LABELS = {"youtube": "YouTube video transcript", "web": "Article (web page text)",
                 "paper": "Research paper (full text extracted from the PDF)"}

KIND_RULES = {
    "paper": """
This is a research paper. Make the key points cover, in this order: the problem and why it matters,
the core idea / method, the main results WITH their numbers (benchmarks, datasets, metrics,
baselines), and the limitations or open questions. The outline should follow the paper's own
sections (Introduction, Method, Experiments, ...). Ignore the reference list, page headers and
footers. Also return:
- "detected_title": the paper's exact title from its first page.
- "detected_authors": its authors, comma separated (at most 8, then "et al.").
""",
    "web": """
This is an article. The outline should follow the article's own sections or argument. Ignore
navigation, cookie notices, ads, newsletter prompts and comments if any slipped into the text.
""",
}

CLASSIFY_SYSTEM = """You file videos, articles and research papers into a personal topic library using only their
title and metadata. Judge the subject from the title, channel, description and keywords.
Reply with JSON only."""

CLASSIFY_PROMPT = TREE_INTRO + FILING_RULES.replace("{", "{{").replace("}", "}}") + """

Item to file ({source}):
Title: {title}
Channel / site: {channel}
YouTube category: {yt_category}
Keywords: {keywords}
Description: {description}

Return {{"category": str, "subcategory": str, "confidence": "high"|"medium"|"low"}}."""


class LLMError(RuntimeError):
    pass


def configured() -> bool:
    return bool(os.getenv("OPENROUTER_API_KEY"))


def _extract_json(text: str | None) -> dict:
    if not text or not text.strip():
        raise LLMError("The model returned an empty reply")
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1)
    start = text.find("{")
    if start == -1:
        raise LLMError("Model reply did not contain JSON")
    try:
        return json.loads(text[start:text.rfind("}") + 1])
    except ValueError:
        # Models occasionally slip (a missing comma, an unescaped quote); repair rather than fail.
        data = json_repair.repair_json(text[start:], return_objects=True)
        if isinstance(data, dict) and data:
            return data
        raise LLMError("Model reply was not valid JSON")


def format_tree(tree: list[dict]) -> str:
    """Render db.category_tree() for the prompt."""
    lines = []
    for top in tree:
        lines.append(f"- {top['name']}")
        lines += [f"    - {sub['name']}" for sub in top["children"]]
    return "\n".join(lines) or "(empty)"


def clean_name(v) -> str:
    """Tidy a model-proposed topic name; '' if unusable."""
    s = " ".join(str(v or "").replace("/", " ").split()).strip(" .,:;-")
    s = re.sub(r"[^\w &+\-']", "", s)[:60]
    if s and s == s.lower():
        s = s.title()
    return s


def _chat_json(system: str, prompt: str, max_tokens: int, timeout: int = 300) -> dict:
    return _extract_json(_chat(system, prompt, max_tokens, timeout, json_mode=True))


def chat_json(system: str, prompt: str, max_tokens: int, timeout: int = 300) -> dict:
    return _chat_json(system, prompt, max_tokens, timeout)


def chat_text(system: str, prompt: str, max_tokens: int, timeout: int = 300) -> str:
    """Plain-text (markdown) reply."""
    text = (_chat(system, prompt, max_tokens, timeout, json_mode=False) or "").strip()
    if not text:
        raise LLMError("The model returned an empty reply")
    m = re.fullmatch(r"```(?:markdown|md)?\s*\n(.*)\n```", text, re.S)
    return m.group(1).strip() if m else text


def _chat(system: str, prompt: str, max_tokens: int, timeout: int, json_mode: bool) -> str | None:
    key = os.getenv("OPENROUTER_API_KEY")
    if not key:
        raise LLMError("OPENROUTER_API_KEY is not set in .env")
    base = os.getenv("LLM_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/")
    model = os.getenv("LLM_MODEL", "deepseek/deepseek-v4.1-flash-1017")
    body = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        "temperature": 0.2,
        # Without a cap, OpenRouter reserves the model's full output limit (131k tokens)
        # against your credit and refuses the call if the key's limit is lower.
        "max_tokens": max_tokens,
    }
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    if "openrouter.ai" in base:
        # DeepSeek V4.1 "thinks" first by default, and thinking tokens count against max_tokens:
        # it could spend the whole budget thinking and return nothing, or a cut-off JSON.
        # Summarizing and filing don't need it.
        body["reasoning"] = {"enabled": False}
    headers = {
        "Authorization": f"Bearer {key}",
        "HTTP-Referer": "http://localhost:8000",
        "X-Title": "Video Vault",
    }
    for attempt in (1, 2):
        try:
            r = httpx.post(f"{base}/chat/completions", json=body, headers=headers, timeout=timeout)
        except httpx.HTTPError as e:
            raise LLMError(f"Could not reach the model API: {e}") from e
        if r.status_code >= 400:
            raise LLMError(f"Model API error {r.status_code}: {r.text[:300]}")
        try:
            choice = r.json()["choices"][0]
        except (KeyError, IndexError, ValueError, TypeError) as e:
            raise LLMError(f"Unexpected model reply: {e}") from e
        if choice.get("finish_reason") == "length" and attempt == 1:
            body["max_tokens"] = max_tokens * 2  # reply was cut off; try once with more room
            continue
        return (choice.get("message") or {}).get("content")
    raise LLMError("The model's reply was too long and got cut off")


def classify(*, title: str, channel: str, description: str, keywords: list[str] | None,
             yt_category: str | None, source: str, categories: str) -> dict:
    """Quick, cheap filing from title + metadata only (no transcript needed)."""
    prompt = CLASSIFY_PROMPT.format(
        categories=categories, source=source, title=title or "", channel=channel or "",
        yt_category=yt_category or "-", keywords=", ".join((keywords or [])[:30]) or "-",
        description=(description or "-")[:1500],
    )
    data = _chat_json(CLASSIFY_SYSTEM, prompt, max_tokens=300, timeout=60)
    return {
        "category": clean_name(data.get("category")) or "General",
        "subcategory": clean_name(data.get("subcategory")),
        "confidence": str(data.get("confidence") or "").lower(),
    }


def summarize(*, title: str, channel: str, description: str, content: str, source: str,
              categories: str, kind: str = "youtube") -> dict:
    if len(content) > MAX_CHARS:
        content = content[:MAX_CHARS] + "\n[...truncated...]"
    prompt = PROMPT.format(
        categories=categories,
        source=source, title=title or "", channel=channel or "",
        description=(description or "")[:3000], content=content,
        kind_rules=KIND_RULES.get(kind, ""),
    )
    data = _chat_json(SYSTEM, prompt, max_tokens=10000)  # summary + knowledge units

    def as_list(v):
        return v if isinstance(v, list) else []

    return {
        "category": clean_name(data.get("category")) or "General",
        "subcategory": clean_name(data.get("subcategory")),
        "tags": [str(t).lower() for t in as_list(data.get("tags"))][:8],
        "brief": str(data.get("brief") or ""),
        "key_points": [str(p) for p in as_list(data.get("key_points"))],
        "sections": [s for s in as_list(data.get("sections")) if isinstance(s, dict)],
        "mentions": [m for m in as_list(data.get("mentions")) if isinstance(m, dict)][:20],
        "knowledge_units": [u for u in as_list(data.get("knowledge_units")) if isinstance(u, dict)],
        # Papers only: title/authors read off the first page (PDF metadata is often empty).
        "detected_title": " ".join(str(data.get("detected_title") or "").split())[:300] or None,
        "detected_authors": " ".join(str(data.get("detected_authors") or "").split())[:300] or None,
    }
