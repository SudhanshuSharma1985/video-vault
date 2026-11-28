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

### ADR-016 Simplified SM-2 for flashcard scheduling
- **Context:** Proven, simple, explainable; no need for FSRS-level tuning at this scale.
- **Decision:** Four ratings; Again → 10 min and ease −0.2 (floor 1.3); Good → 1, 3, then interval × ease; Easy → 4 days / ×ease×1.3, ease +0.15; Hard grows slowly; cap 10 years. Every review is logged (`reviews`) for stats.
- **Consequences:** Predictable, tested intervals (`tests/test_learn.py`). No per-user optimisation.

### ADR-017 Cards on first "Watched", from the summary (not the transcript)
- **Decision:** Generated once when an item first becomes Watched (or on request, replacing the old ones); built from brief, key points and outline so they're cheap (~3 s) and can link timestamps.
- **Consequences:** Cards are only as good as the summary. "Remake" resets review history for that item.

### ADR-018 Learning paths on request, validated
- **Decision:** Built only when asked (cost control); the model's order is validated so every item appears exactly once (missing ones appended, duplicates dropped, unknown levels → intermediate). Staleness is detected by comparing the stored item set with the topic's current items, not by flags.
- **Consequences:** No silent gaps in a path; the user decides when to rebuild. The queue keeps a parent topic's path together across sub-topics.

### ADR-019 Weekly digest in-app via an in-process scheduler
- **Decision:** A daemon thread checks hourly and writes a digest for any user whose last one is ≥ 7 days old; manual "Write one now"; unread flag. Picks are limited to the user's queue. No email in v1.1.
- **Consequences:** Only runs while the server runs (a missed week is written on the next start). Email needs SMTP setup (backlog).

### ADR-020 Automated tests with a fake model and throwaway databases
- **Decision:** `pytest` (dev dependency); `tests/conftest.py` sets a temporary `DATABASE_PATH` and a fake key **before** importing the app (so the real `.env` is never used) and replaces `llm._chat` with a canned-reply fake; web tests use FastAPI's `TestClient`; the digest thread is disabled in tests.
- **Consequences:** 39 tests run in ~5 s, cost nothing, and never touch YouTube or real data. Model quality still needs a real-model check on a database copy.

### ADR-021 Commit `.env` and a `vault.db` snapshot; secrets in `.env.local`
- **Context:** The owner wants settings and data in the (public) GitHub repo, without the API key.
- **Decision:** `.env` holds only non-secret settings and is committed. `OPENROUTER_API_KEY` and `SESSION_SECRET` move to `.env.local` (git-ignored, loaded first so it wins). If no session secret is set, a random one is generated into `.env.local`; there is no fixed fallback. `vault.db` is committed as a snapshot after a WAL checkpoint; `-wal`/`-shm`/`-journal` files stay ignored.
- **Consequences:** A clone runs with the library included. **The public repo exposes the snapshot's content, including the account's email and password hash (scrypt, salted) and full transcripts**: the owner chose this knowingly over a cleaned copy or a private repo. Every snapshot stays in git history even if later removed. The binary file grows the repo with each commit.

### ADR-022 Infographics: the model extracts content, the app draws it
- **Context:** Image-generation models garble text; model-written HTML/SVG is inconsistent and unsafe to render.
- **Decision:** The model returns structured content (headline, stats, ideas, flow, compare, takeaways); a fixed HTML/CSS template draws it, in one of 8 colour schemes chosen by top-level topic. Validation: every number in a stat must appear in the item's summary (digits compared), over-long stat values are dropped rather than cut, flows need 3–6 steps, comparisons two sides with ≥ 2 points. Sponsor segments are removed **before** the model sees the summary (mentions noted as sponsors, promo sections/key points) and anything still naming a sponsor or promo is dropped. PNG export runs in the browser with `html-to-image@1.11.11` (pinned, loaded on first use); the poster uses no external images so export never fails on cross-origin images.
- **Consequences:** Consistent, legible, safe posters; ~6 s and a fraction of a cent each. The look is fixed by the template, not per video. A sponsor the summary doesn't label could still slip through.

### ADR-023 Articles and papers with pure-Python extraction
- **Context:** `trafilatura` (article extraction) needs `lxml`, whose compiled DLL is blocked on the owner's PC by Windows Application Control, a deliberate security policy that we don't work around.
- **Decision:** Articles: BeautifulSoup (`html.parser`) with clutter removal by tag and class/id pattern, picking the container with the most paragraph text, keeping headings; metadata from Open Graph, JSON-LD and `<time>`. Papers: `pypdf` (pure Python) with `[page N]` markers, max 300 pages, 40 MB download/upload limit; arXiv metadata from the official API (`xml.etree`). Uploaded PDFs are stored by SHA-256 in `uploads/` (git-ignored) and served only to the uploading account. Item kind stays in `items.source` (`youtube` / `web` = article / `paper`); new columns `authors`, `word_count`, `pdf_url`. Summaries get kind-specific instructions; for non-arXiv PDFs the model also returns the title/authors from page 1.
- **Consequences:** No compiled dependencies added. Extraction is good on typical blogs and newsletters; JavaScript-only or paywalled pages yield thin text; scanned PDFs need OCR (not supported).

### ADR-024 Incremental learning: AI labels, scores in code
- **Context:** "How much does this add to what I know?" needs a comparison at the level of ideas, not whole items; the stack has no embedding model (and compiled ML libraries may be blocked on the owner's PC).
- **Decision:** Items are broken into knowledge units by the summary call (no extra call for new items; one extraction call per older item). Comparison scope: same user, same top-level topic incl. sub-topics, items created earlier, plus "I already know" units. Up to 120 candidate units are pre-selected by word overlap, then one model call labels every new unit new / builds_on / known / contradicts with the matching unit; labels that claim an overlap without a valid match are downgraded to new, and internal reference numbers are removed from notes. Scores are computed in code (weights in FR-9.3), so they are reproducible from stored labels and update without AI when watch status or "I already know" changes.
- **Consequences:** ~0.03 cents per new item. Labels on borderline ideas vary between runs (observed ±5-12 points on re-scoring), so scores are presented as approximate with evidence links. Re-summarizing an earlier item replaces its units, which detaches later items' matches until they're rechecked.

---

## Superseded

| Was | Replaced by | Why |
|---|---|---|
| Google OAuth (Authlib) | ADR-009 | No Google Cloud account |
| Single `APP_PASSWORD` | ADR-009 | Owner wanted registration |
| Fixed 10 categories | ADR-006 | Topics should grow |
| 200-token classify with thinking on | ADR-005 | Empty replies |
