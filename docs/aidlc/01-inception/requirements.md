# Requirements

IDs are referenced from the user stories, the test plan and the design decisions.

## Functional

### Saving (FR-1)
- **FR-1.1** Save a YouTube link in any form (watch, youtu.be, shorts, live, embed, m.youtube) as one item per video.
- **FR-1.2** Save any web page: if it contains YouTube videos, list them (with title and channel) and let the user pick; otherwise save the page itself as an article.
- **FR-1.3** Save from any site via a bookmarklet (asks for confirmation before saving).
- **FR-1.4** The same URL can't be saved twice by the same user.
- **FR-1.5** Store metadata: title, channel, thumbnail, length, publish date, description.
- **FR-1.6** Store the transcript (YouTube captions, any language; English/Hindi preferred) or the page text.

### Summaries and filing (FR-2)
- **FR-2.1** For each item, generate: a 2–4 sentence brief, 6–15 key points, a timestamped outline, a list of tools/papers/books/people mentioned, and tags.
- **FR-2.2** File each item into a two-level topic tree (topic › sub-topic), reusing existing topics where they fit and creating new ones otherwise. Start from a default list of 10 topics.
- **FR-2.3** File immediately from title and metadata (before the transcript), then refine from the full summary.
- **FR-2.4** The user can move an item to any topic; a manual choice survives re-summarizing until the user picks "Let AI decide again". Users can also add topics by hand.
- **FR-2.5** Items can be retried / re-summarized.

### Accounts (FR-3)
- **FR-3.1** Register with any email and a password (≥ 8 characters, typed twice). Sign in with email and password.
- **FR-3.2** Each account sees only its own items, topics, pages and questions.
- **FR-3.3** Registration can be closed with a setting.

### Library (FR-4)
- **FR-4.1** Browse all items or one topic (a topic includes its sub-topics), with counts in a collapsible sidebar tree.
- **FR-4.2** Search titles, briefs, key points, tags, mentions and notes.
- **FR-4.3** Item page: embedded player, summary, clickable outline timestamps, mentions, personal notes, transcript.
- **FR-4.4** Delete an item.

### Knowledge base (FR-5)
- **FR-5.1** One AI-written page per topic that synthesizes all of its sources (overview, key ideas, agreements/differences, takeaways, tools, open questions, related topics), citing the source and timestamp for every claim.
- **FR-5.2** A topic's page rewrites itself when a new source lands in it; parent topics are flagged as outdated; one button refreshes all missing or outdated pages.
- **FR-5.3** "Ask my library": answer questions only from the user's transcripts, summaries, notes and topic pages, citing excerpts (with timestamps), and say so when the library doesn't contain the answer. Keep question history.
- **FR-5.4** Export everything as a zip of linked markdown notes for Obsidian (topic pages, sources, transcripts, Q&A, home note).

### Learning (FR-6), added in v1.1
- **FR-6.1** Each item has a watch status (To watch, the default / Watching / Watched); the library can be filtered by it.
- **FR-6.2** A "To watch" queue: Watching first, then grouped by topic; where a learning path exists its items stay together in path order, with step and level shown.
- **FR-6.3** Flashcards (3–8 per item) are generated from an item's summary when it is first marked Watched, or on request. They test understanding, not trivia, and link to the moment in the video.
- **FR-6.4** Spaced-repetition review (SM-2): one due card at a time, answer revealed on request, rated Again / Hard / Good / Easy, each button showing when the card returns. The number of due cards appears in the navigation.
- **FR-6.5** Learning paths: for any topic with ≥ 2 items, the AI orders all of them from basics to advanced (level, why here, what you'll learn) and names what's missing. The path shows watched progress and flags when the topic's items have changed.
- **FR-6.6** Weekly digest: written automatically every 7 days while the app runs (and on request): the week's numbers, highlights, focus, new topics, 3–5 "watch next" picks from the queue, and review status. Unread digests are flagged in the navigation and the library; past digests are kept.

### Incremental learning (FR-9), added in v1.4
- **FR-9.1** Each item is broken into 15-40 knowledge units (one idea each, importance 1-3, timestamp for videos), produced by the summary step; older items get them extracted once.
- **FR-9.2** A new item's units are compared with units of items saved earlier in the same top-level topic (incl. sub-topics) of the same user, plus anything marked "I already know this"; each is labelled new / builds_on / known / contradicts, with the matching earlier unit.
- **FR-9.3** Scores: % new to you = importance-weighted novelty (new/contradicts 1, builds_on 0.5, known 1 minus how learned the earlier item is: watched 1, watching 0.75, saved 0.5); + % to the topic = gained novelty / knowledge already held in the topic; "first item in the topic" when there is none.
- **FR-9.4** Item page card with both scores, breakdown, evidence links, "Skip to the new parts", "I already know this" (rescored without AI), Recheck; "% new" on library and queue cards; idea totals on topic pages; flashcards skip known points; watching an earlier item rescores later ones.

### Articles and papers (FR-8), added in v1.3
- **FR-8.1** Three kinds of items: video, article (any web page without videos, or the page itself), paper (arXiv link, any PDF link, or an uploaded PDF up to 40 MB). arXiv abstract/PDF/versioned links are one paper.
- **FR-8.2** Articles: clean main text (navigation, cookie banners, comments, share and newsletter blocks removed; headings kept), title, author, date, site.
- **FR-8.3** Papers: arXiv metadata from the official API; full text from the PDF with page markers; title and authors read from the first page when the PDF lacks them; clear error for scanned/encrypted PDFs.
- **FR-8.4** Summaries adapted per kind (papers: problem, method, results with numbers, limitations; outline follows the paper's sections).
- **FR-8.5** Kind shown everywhere (badge, icon, "To read / Reading / Read", reading time, "Full text"); library filter by kind; uploaded PDFs only visible to their owner.

### Infographics (FR-7), added in v1.2
- **FR-7.1** Each summarized item gets a one-page infographic automatically (headline, big idea, 0–4 key numbers, 3–6 key ideas with icons, optional 3–6 step flow, optional two-sided comparison, 3 takeaways); older items via a button. Re-summarizing doesn't replace an existing one; "Remake" does.
- **FR-7.2** Every number shown must appear in the item's summary; sponsor/ad segments are excluded.
- **FR-7.3** Download as PNG (2× resolution), full-size page, print / save as PDF; a colour scheme per top-level topic; readable at phone width.

## Quality (non-functional)

| ID | Requirement | How it's met |
|---|---|---|
| **NFR-COST-1** | A typical video costs < 1¢ to process; a question < 1¢; a topic page < 1¢ | DeepSeek V4.1 Flash; topic pages built from summaries, not transcripts |
| **NFR-COST-2** | No model call can reserve or spend unbounded tokens | `max_tokens` on every call (300 classify / 8000 summary / 6000 page / 2500 answer) |
| **NFR-REL-1** | An outside failure (YouTube, OpenRouter, a web page) never destroys saved data | Saved transcripts reused on retry; empty values never overwrite stored ones |
| **NFR-REL-2** | Every failure leaves the item in a clear, retryable state with a human-readable message | `status=failed` + `error`; Retry button |
| **NFR-REL-3** | Model output problems (cut-off reply, slightly broken JSON, empty reply) are handled | Thinking disabled; retry with 2× tokens on `finish_reason=length`; JSON repair |
| **NFR-REL-4** | Work interrupted by a restart is not left "in progress" forever | Startup marks pending/processing items and building pages as failed |
| **NFR-SEC-1** | Passwords are never stored in plain text | Salted scrypt hashes |
| **NFR-SEC-2** | Password guessing is slowed | 1 s delay per failure; 10 failures in 5 min per IP pauses login |
| **NFR-SEC-3** | AI-written text can't run code in the browser | Markdown rendered with HTML disabled; unsafe link schemes refused |
| **NFR-SEC-4** | Secrets stay out of the repo | API key and session secret live in `.env.local` (git-ignored); `.env` holds only non-secret settings. `vault.db` is committed by the owner's choice (see ADR-021) |
| **NFR-SEC-5** | One account can't read another's data | Every query filters on `user_id` |
| **NFR-PERF-1** | Pages load instantly; long work happens in the background with live status | FastAPI background tasks + polling |
| **NFR-PERF-2** | Filing from metadata takes ≈ 2 s; a summary < 1 min for a 3-hour video | Measured: 2 s classify; 14–17 s summary for 100k-character transcripts |
| **NFR-OPS-1** | Runs on a Windows PC behind antivirus HTTPS inspection | `truststore` uses the Windows certificate store |
| **NFR-OPS-2** | All data in one file that can be backed up by copying | SQLite `vault.db` |
| **NFR-LIM-1** | Respect YouTube rate limits; tell the user when blocked | Detect `IpBlocked`/`RequestBlocked`; never re-fetch a saved transcript |
