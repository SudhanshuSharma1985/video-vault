# Test plan

**Status (v1.4): 82 automated tests** in `tests/`, run in ~5 s, all passing:

```bash
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest -q
```

| File | Covers |
|---|---|
| `tests/test_learn.py` | U6: SM-2 intervals, card cleaning/generation/review/isolation, path ordering and staleness, queue grouping, digest rules and rendering |
| `tests/test_core.py` | Regression for T-1.1, T-1.2, T-2.9, T-3.3, T-5.1, T-5.2, T-5.3, T-5.7 |
| `tests/test_novelty.py` | U9: units, labels, score math, scope, rescoring, flashcards, pages |
| `tests/test_kinds.py` | U8: arXiv, PDFs, article extraction, routing, uploads, paper processing |
| `tests/test_infographic.py` | U7: number and ad checks, validation, generation, pages |
| `tests/test_pages.py` | Web flows: every page renders; Watched → cards → review; watch filter; path page order; digest unread flag; cross-user isolation; open-redirect guard |

Checks marked 🤖 below have an automated test. The rest were verified once by hand or script during
development (column "v1"), and should be automated next.
Model calls should be tested with a fake HTTP response (as was done in v1) so tests are free and
deterministic. YouTube should be tested with recorded responses, never live, because live calls can
get the network blocked (see learnings).

Legend: ✅ verified in v1 · ⚠️ verified, but only partly · ⬜ not verified

## U1 Ingest

| ID | Check | Req | v1 |
|---|---|---|---|
| T-1.1 | All YouTube URL forms → the same 11-character id; non-YouTube → none | FR-1.1 | ✅ 🤖 |
| T-1.2 | Page with embedded/linked videos → ids found, deduplicated | FR-1.2 | ✅ 🤖 |
| T-1.3 | Page without videos → saved as article with title and text | FR-1.2 | ✅ |
| T-1.4 | Duplicate URL → existing item opened, no new row | FR-1.4 | ⚠️ |
| T-1.5 | Transcript blocked (`IpBlocked`) → item failed with "retry in a few hours"; title/thumbnail still saved | NFR-LIM-1 | ✅ |
| T-1.6 | No captions → summary from description, marked as such | FR-1.6 | ⬜ |

## U2 Summarize & file

| ID | Check | Req | v1 |
|---|---|---|---|
| T-2.1 | Summary JSON mapped to brief / key points / sections / mentions / tags | FR-2.1 | ✅ |
| T-2.2 | Classify returns an existing topic → reused; new name → created under the right parent | FR-2.2 | ✅ |
| T-2.3 | Model names an existing sub-topic as the top topic → filed there, no duplicate | FR-2.2 | ⬜ |
| T-2.4 | Classify happens before the transcript; failure of classify doesn't fail the item | FR-2.3 | ✅ |
| T-2.5 | Manual category survives re-summarize; "Let AI decide again" re-files | FR-2.4 | ⚠️ |
| T-2.6 | Re-summarize reuses the saved transcript and never calls YouTube | NFR-REL-1 | ✅ |
| T-2.7 | Empty metadata from a blocked fetch never overwrites stored values | NFR-REL-1 | ✅ |
| T-2.8 | `finish_reason=length` → one retry with 2× tokens | NFR-REL-3 | ⬜ |
| T-2.9 | Slightly broken JSON is repaired; empty reply → clear error | NFR-REL-3 | ✅ 🤖 |
| T-2.10 | Every request carries `max_tokens` and `reasoning.enabled=false` | NFR-COST-2 | ✅ |
| T-2.11 | Restart during processing → item `failed`, retryable | NFR-REL-4 | ⬜ |

## U3 Accounts

| ID | Check | Req | v1 |
|---|---|---|---|
| T-3.1 | Register: invalid email, short password, mismatch, duplicate (any case) → messages | FR-3.1 | ✅ |
| T-3.2 | Login right/wrong; logout; protected pages redirect to login | FR-3.1 | ✅ |
| T-3.3 | User B can't open user A's item, topic page or question (404) | NFR-SEC-5 | ✅ (items) / ⬜ (topics, questions) 🤖 |
| T-3.4 | 10 wrong passwords in 5 min → paused | NFR-SEC-2 | ⬜ |
| T-3.5 | Password stored as scrypt hash | NFR-SEC-1 | ✅ |
| T-3.6 | Stale session after DB reset → login page, no redirect loop | | ✅ |
| T-3.7 | First registrant adopts the pre-registration account; later ones get empty libraries | ADR-009 | ✅ |

## U4 Library

| ID | Check | Req | v1 |
|---|---|---|---|
| T-4.1 | Topic view includes sub-topic items; counts roll up in the sidebar | FR-4.1 | ✅ |
| T-4.2 | Search matches title, key points, notes, mentions | FR-4.2 | ⚠️ |
| T-4.3 | Delete removes the item and its search chunks and marks its topic stale | FR-4.4 | ⬜ |

## U5 Knowledge base

| ID | Check | Req | v1 |
|---|---|---|---|
| T-5.1 | Citation rendering: `[S1 14:20]` → link to the video at 860 s; `[S1, S2 3:05]` → two links; `[S9]` (no such source) dropped | FR-5.1 | ✅ 🤖 |
| T-5.2 | `[[Existing Topic]]` → link; unknown → plain bold text | FR-5.1 | ✅ 🤖 |
| T-5.3 | Model HTML (`<script>`) is shown as text | NFR-SEC-3 | ✅ 🤖 |
| T-5.4 | Item done → its topic page rebuilds; parent marked stale | FR-5.2 | ⚠️ |
| T-5.5 | Two rebuilds of one topic at once → no overlap, one extra rebuild | FR-5.2 | ⬜ |
| T-5.6 | Backfill indexes every done item once (second run indexes 0) | FR-5.3 | ✅ |
| T-5.7 | FTS query built from odd input (quotes, parentheses, OR/AND) doesn't crash | FR-5.3 | ✅ 🤖 |
| T-5.8 | Off-topic question → "library does not contain the answer" | FR-5.3 | ✅ (live model) |
| T-5.9 | ≤3 excerpts per source, ≤14 total | FR-5.3 | ✅ |
| T-5.10 | Export: every `[[link]]` in every note resolves to a note in the zip | FR-5.4 | ⬜ |
| T-5.11 | Export filenames are valid on Windows and unique | FR-5.4 | ⚠️ |

## U6 Learning (v1.1), all automated 🤖

| ID | Check | Req |
|---|---|---|
| T-6.1 | SM-2: Good 1 → 3 → 7.5 days; Again → 10 min, ease −0.2, lapse counted; ease floor 1.3; Easy > Good; Hard moves forward; 10-year cap | FR-6.4 |
| T-6.2 | Cards: duplicates/empty/out-of-range timestamps dropped; generated once (no duplicate run); failure recorded | FR-6.3 |
| T-6.3 | First Watched → cards created in the background; review moves to the next card and updates counts | FR-6.3, FR-6.4 |
| T-6.4 | Another user can't watch, review or delete my items/cards | NFR-SEC-5 |
| T-6.5 | Path: each item exactly once; levels validated; < 2 items → no model call; adding an item → outdated | FR-6.5 |
| T-6.6 | Queue: watched excluded; Watching first; path order; a parent topic's path not split across sub-topics | FR-6.2 |
| T-6.7 | Digest: due only with items and 7+ days since last; counts saved/watched; [S#] → title links; unread flag until opened | FR-6.6 |
| T-6.8 | Watch status rejects unknown values and off-site `back` redirects | NFR-SEC |

## U7 Infographics (v1.2), all automated 🤖

| ID | Check | Req |
|---|---|---|
| T-7.1 | Stats keep only numbers present in the summary (50,000 / 99.9% / 200x ok; invented ones dropped); long values dropped, never cut | FR-7.2 |
| T-7.2 | Needs a headline and ≥ 3 ideas; flow 3–6 steps; comparison needs two sides with ≥ 2 points; text trimmed; non-emoji icons replaced | FR-7.1 |
| T-7.3 | Sponsor segments removed before the prompt (real Odoo case); promo keywords dropped from stats/ideas/takeaways | FR-7.2 |
| T-7.4 | Generated automatically after a summary, not replaced on re-summarize; failures recorded | FR-7.1 |
| T-7.5 | Video page and full-size page render it; Remake works; private to the owner | FR-7.3, NFR-SEC-5 |

## U8 Articles & papers (v1.3), all automated 🤖

| ID | Check | Req |
|---|---|---|
| T-8.1 | arXiv ids from abs/pdf/html/versioned/old-style links; look-alike hosts rejected | FR-8.1 |
| T-8.2 | PDF text read with page markers; non-PDF rejected; oversized downloads refused | FR-8.3 |
| T-8.3 | Article extraction keeps body and headings, drops nav/cookie/newsletter/share/comments/footer; author, date, site from JSON-LD/OG | FR-8.2 |
| T-8.4 | Pasted links routed: arXiv to one paper (abs and pdf links deduplicated), PDF to paper, page to article | FR-8.1 |
| T-8.5 | Upload: stored by hash, deduplicated, non-PDF refused, only the owner can open it, no path tricks | FR-8.5 |
| T-8.6 | PDF paper processed end to end: title/authors from page 1, word count, paper prompt, item page wording | FR-8.3, FR-8.4 |
| T-8.7 | arXiv paper keeps arXiv's official title/authors/date | FR-8.3 |
| T-8.8 | Library kind filter and reading time | FR-8.5 |

## U9 Incremental learning (v1.4), all automated 🤖

| ID | Check | Req |
|---|---|---|
| T-9.1 | Units deduplicated, importance clamped (0 means minor), timestamps validated | FR-9.1 |
| T-9.2 | Labels: claimed overlaps without a valid match become new; unknown labels become new; notes never show E/N numbers | FR-9.2 |
| T-9.3 | Worked example: pct_new 50, topic growth 100, counts, unwatched sources | FR-9.3 |
| T-9.4 | First item in a topic: 100% new, no model call | FR-9.3 |
| T-9.5 | Only earlier items, same topic, same user are compared (later items, other topics, other users excluded) | FR-9.2 |
| T-9.6 | Watching the earlier item and "I already know this" rescore without AI; units can't be toggled by another user | FR-9.4 |
| T-9.7 | Candidate pre-selection keeps the most related units | FR-9.2 |
| T-9.8 | Flashcards skip known points | FR-9.4 |
| T-9.9 | Old items get units extracted; full pipeline stores units from the summary without an extra call | FR-9.1 |
| T-9.10 | Item page card, skip-to-new links, library chip, "I already know" route | FR-9.4 |

## Manual / exploratory (before each release)

- Save one short and one 2-hour video; check summary, topic, outline links.
- Open Topics: all badges "page ready"; open one page, click a timestamp citation.
- Ask one on-topic and one off-topic question.
- Export to Obsidian, open in Obsidian, check graph view.
- Phone-width layout of Library, item page, Topics, Ask.
