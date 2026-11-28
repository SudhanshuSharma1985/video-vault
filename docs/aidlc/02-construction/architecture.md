# Architecture

A single Python process (FastAPI + Uvicorn) serving server-rendered HTML (Jinja2), with background
tasks for slow work and one SQLite file for all data.

```
Browser ──HTTP──> FastAPI (app/main.py)
                    │  routes, sessions (signed cookie), auth, background tasks
                    ├── app/ingest.py ──> YouTube (oEmbed, watch page, captions), any web page
                    ├── app/llm.py ─────> OpenRouter → DeepSeek V4.1 Flash
                    ├── app/wiki.py       topic pages, search + Ask, Obsidian export
                    └── app/db.py ──────> vault.db (SQLite + FTS5)
```

## Modules

| Module | Responsibility |
|---|---|
| `main.py` | Routes, login/registration, session handling, the processing pipeline (`process_item`, `quick_classify`, `file_into_category`, `after_item_done`), startup recovery |
| `ingest.py` | URL → video id; YouTube metadata (oEmbed + watch-page JSON: description, length, date, keywords, category); transcripts via `youtube-transcript-api` (raises `YouTubeBlocked`); page fetch, YouTube-link discovery, article text |
| `llm.py` | OpenAI-compatible chat calls with token caps, thinking disabled, cut-off retry, JSON repair; prompts for summarizing and classifying; topic-tree formatting; name cleaning |
| `wiki.py` | Topic page build (per-topic lock + rebuild-again flag) and rendering; citation and `[[link]]` rewriting; search indexing; Ask (query expansion → FTS5 → answer); Obsidian export |
| `learn.py` | Watch status; SM-2 scheduling; flashcard generation and review; learning paths (validated ordering, staleness, positions); the To-watch queue; weekly digest and its hourly scheduler thread |
| `infographic.py` | Per-item infographic: ad removal, content extraction, number validation, colour scheme |
| `novelty.py` | Incremental learning: knowledge units, scope (earlier items, same topic), candidate pre-selection, comparison call, score computation, rescoring |
| `db.py` | Schema, migrations, all queries |

## Flow: saving a YouTube link

```
POST /items ──> create item (pending) ──> redirect to item page (polls /api/items/{id}/status)
background process_item:
  1. metadata (oEmbed + watch page) ──> saved immediately (title/thumbnail visible)
  2. quick_classify: title + channel + description + keywords ──> model (≤300 tokens)
        ──> file_into_category (reuse or create topic › sub-topic)          [skipped if already filed or manual]
  3. transcript: reuse saved one, else fetch (may raise YouTubeBlocked ──> failed, retry later)
  4. summarize: transcript + current topic tree ──> model (≤8000 tokens)
        ──> brief, key points, outline, mentions, tags, refined topic       [manual topic kept]
  5. status = done
  6. after_item_done: index chunks; mark old/new topics stale; rebuild this topic's page
```

## Flow: Ask my library

```
question ──> keywords from the question + model query expansion (≤300 tokens)
        ──> FTS5 OR query (bm25), top 60 hits
        ──> pick ≤14 excerpts, ≤3 per source, ≤22k characters
        ──> model answer citing [E1..E14] (≤2500 tokens) ──> saved with refs ──> rendered with links
```

## Model calls

| Call | Input | Max output | Typical time |
|---|---|---|---|
| Quick classify | metadata + topic tree | 300 | ~2 s |
| Summarize | full transcript (≤1.5M characters) + tree | 8,000 (16,000 on retry) | 10–20 s |
| Topic page | summaries of ≤60 items + topic list | 6,000 | 5–12 s |
| Query expansion | question | 300 | ~1 s |
| Answer | ≤14 excerpts | 2,500 | ~5 s |
| Flashcards | brief + key points + outline | 2,500 | ~3 s |
| Learning path | briefs + key points of the topic's items | 3,000 | ~3 s |
| Weekly digest | the week's items + queue picks + stats | 1,500 | ~3 s |
| Infographic | summary without sponsor segments | 2,000 | ~6 s |
| Incremental-learning comparison | new units + up to 120 earlier units | 4,000 | ~5-10 s |
| Unit extraction (older items only) | full text | 5,000 | ~10 s |

## Flow: learning loop (v1.1)

```
save ──> To watch queue (grouped by topic, learning-path order)
mark Watched (first time) ──> background: flashcards from the summary
Review ──> one due card ──> rating ──> SM-2 reschedule + review log
hourly scheduler ──> last digest ≥ 7 days old? ──> write digest (unread flag in nav/library)
```

All calls: `temperature 0.2`, `reasoning: {enabled: false}` on OpenRouter, JSON mode except for
topic pages and answers (markdown).

## Security boundaries

- Every query filters on the signed-in `user_id`; item, topic and question ids from URLs are checked against it.
- Session cookie signed with `SESSION_SECRET`, `SameSite=Lax` (blocks cross-site form posts).
- AI output is rendered with HTML disabled; the redirect after login only accepts same-site paths.
- The bookmarklet only pre-fills a form; saving needs a POST from the app.
