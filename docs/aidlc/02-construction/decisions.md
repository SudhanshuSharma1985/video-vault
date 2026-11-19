# Design decisions (ADRs)

Each decision: context → decision → consequences. "Superseded" marks decisions v1 reversed.

---

### ADR-001 Python + FastAPI, server-rendered pages, one process
- **Context:** One owner, local PC, the transcript library is Python-only.
- **Decision:** FastAPI + Jinja2 templates + small vanilla JS for polling. No frontend framework.
- **Consequences:** Simple to run and change. Background work uses FastAPI `BackgroundTasks` (lost on restart → handled by ADR-012).

### ADR-002 SQLite in one file
- **Decision:** All data in `vault.db` (WAL mode). Backup = copy the file.
- **Consequences:** No database server. Fine for a few users; would need Postgres for many concurrent writers.

### ADR-003 DeepSeek V4.1 Flash through OpenRouter (OpenAI-compatible API)
- **Context:** Owner's choice; very cheap; 1M-token context fits a 3-hour transcript in one call.
- **Decision:** `LLM_MODEL` / `LLM_BASE_URL` in `.env`, so any OpenAI-compatible provider can be swapped in.
- **Consequences:** No chunked map-reduce summarizing needed. Quality depends on one model.

### ADR-004 Cap every model call's output (`max_tokens`)
- **Context:** Without a cap, OpenRouter reserved the model's full 131k-token output against the key's spending limit and refused calls (HTTP 402).
- **Decision:** Explicit caps per call type (see architecture).
- **Consequences:** Predictable cost; long outputs need the cut-off retry (ADR-005).

### ADR-005 Disable DeepSeek "thinking"; retry cut-off replies; repair JSON
- **Context:** Thinking tokens count against `max_tokens`. The 200-token classify call returned *no* content, and summaries were cut off mid-JSON ("Expecting ',' delimiter").
- **Decision:** `reasoning: {enabled: false}`; on `finish_reason=length` retry once with 2× tokens; parse with `json`, fall back to `json-repair`.
- **Consequences:** Faster, cheaper, reliable output. Summaries don't benefit from thinking, which wasn't needed.

### ADR-006 Two-level topic tree grown by the model (supersedes a fixed list)
- **Context:** Owner wanted topics like "AI System Design › Agentic System Design" to appear as interests grow.
- **Decision:** `categories.parent_id`; the model sees the current tree and returns `category` + `subcategory`, reusing or creating; names cleaned and matched case-insensitively; manual choices flagged (`category_manual`).
- **Consequences:** Sidebar grows on its own. Risk of near-duplicate names is reduced by prompt rules, not eliminated (backlog: merge topics).

### ADR-007 File from metadata first, refine from the summary
- **Context:** Transcripts can be blocked for hours; items were left uncategorized.
- **Decision:** A ≤300-token classify call right after metadata; the full summary may move the item.
- **Consequences:** Items land in a topic in ~2 s regardless of transcript availability; one extra tiny call per item.

### ADR-008 Never overwrite saved data with empty values; reuse saved transcripts
- **Context:** During a YouTube block, a re-summarize replaced two good transcripts with nothing and wrote worse summaries (restored from backup).
- **Decision:** Saved transcripts are reused (YouTube isn't asked again); metadata fields only overwrite when the new value is non-empty.
- **Consequences:** Retries are safe and cheaper. Transcript updates on YouTube's side are never picked up (acceptable).

### ADR-009 Email + password accounts (supersedes Google OAuth and single password)
- **Context:** Owner has no Google Cloud account; later wanted others to register with any email.
- **Decision:** Registration with salted scrypt hashes (standard library), per-IP login throttling, `REGISTRATION_OPEN` switch. The first registrant adopts the pre-registration account's data.
- **Consequences:** No external identity provider. No password reset (backlog).

### ADR-010 Trust the Windows certificate store (`truststore`)
- **Context:** Antivirus HTTPS inspection made Python reject OpenRouter's certificate.
- **Decision:** `truststore.inject_into_ssl()` at startup.
- **Consequences:** Certificates are still verified, against the OS store, like the browser does.

### ADR-011 Keyword search (SQLite FTS5) for Ask, not embeddings
- **Context:** Needs to be local, free and simple.
- **Decision:** FTS5 with porter stemming over timestamped transcript chunks, summaries, notes and topic pages; the model expands the question into keywords and synonyms first.
- **Consequences:** No extra API or vector DB. Weaker on paraphrases than embeddings (backlog item).

### ADR-012 Recover interrupted work at startup
- **Decision:** On startup, `pending`/`processing` items and `building` topic pages become `failed` with "Interrupted by a server restart".
- **Consequences:** Nothing spins forever; the user retries.

### ADR-013 Topic pages written from summaries, rebuilt automatically for the item's own topic
- **Context:** Karpathy-style synthesis; cost must stay in cents.
- **Decision:** Pages use item summaries and outlines (not transcripts), cite `[S#]`/`[S# mm:ss]`. After an item is done, its own topic's page rebuilds; parents are only marked stale. A per-topic lock prevents overlapping builds; a request mid-build triggers one more build.
- **Consequences:** Pages stay current cheaply. A page can only be as good as the summaries it's built from.

### ADR-014 Render AI markdown with HTML disabled
- **Decision:** `markdown-it-py` (CommonMark + tables, `html: False`); citations and `[[links]]` are rewritten to markdown links before rendering; invalid citations are dropped.
- **Consequences:** Model output can't inject script; unsafe URL schemes are refused by the renderer.

### ADR-015 Obsidian export as a zip snapshot (not a live sync)
- **Decision:** Download a zip of linked notes; the user replaces the folder to update.
- **Consequences:** No writes into the user's vault folder from the app (safer). No incremental sync.

---

## Superseded

| Was | Replaced by | Why |
|---|---|---|
| Google OAuth (Authlib) | ADR-009 | No Google Cloud account |
| Single `APP_PASSWORD` | ADR-009 | Owner wanted registration |
| Fixed 10 categories | ADR-006 | Topics should grow |
| 200-token classify with thinking on | ADR-005 | Empty replies |
