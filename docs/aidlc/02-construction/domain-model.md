# Domain model

All data lives in one SQLite file (`vault.db`, WAL mode, foreign keys on). Schema: `app/db.py`
(`SCHEMA`, `WIKI_SCHEMA`, and the migrations in `init_db`).

```
User 1 ──< Category (topic tree, 2 levels) 1 ──< Item
 │            │  parent_id → Category              │
 │            └── 1 ── 0..1 TopicPage              │
 ├──< Item ─────────────────────────────────────────┘
 ├──< Chunk (search index; from Items and TopicPages)
 └──< Question
```

## Entities

### User (`users`)
| Field | Notes |
|---|---|
| id | |
| email | unique, case-insensitive (`idx_users_email` on `lower(email)`) |
| name | |
| password_hash | `scrypt$n$r$p$salt$hash`; NULL only for a pre-registration account, which the first registrant adopts |
| google_sub | legacy name; holds `local:<email>` (unique) |

### Category (`categories`): a topic or sub-topic
| Field | Notes |
|---|---|
| id, user_id | |
| name | unique per user (any level); the model's names are cleaned to Title Case, ≤ 60 chars |
| parent_id | NULL = top-level topic; set = sub-topic. Only two levels |

Rules: defaults are seeded on registration (AI System Design, Inference Engineering, LLM Breakthroughs,
SLM Pre-training, Fine-tuning, Reinforcement Learning, Podcasts, Finance, Books, General).
`ensure_category` reuses any existing category with the same name before creating one.

### Item (`items`): one saved video or article
| Group | Fields |
|---|---|
| identity | id, user_id, url (unique per user), source (`youtube` \| `web`), video_id |
| metadata | title, channel, channel_url, thumbnail, description, published, duration_seconds |
| content | transcript (YouTube: lines `[h:mm:ss] text`; web: page text) |
| AI output | brief, key_points[], sections[{title, start_seconds, summary}], mentions[{name, kind, note}], tags[] (JSON columns) |
| filing | category_id (a leaf or top-level category), category_manual (1 = user's choice, kept) |
| user | notes |
| state | status (`pending` → `processing` → `done` \| `failed`), error, created_at, updated_at |

### TopicPage (`topic_pages`): one per category
| Field | Notes |
|---|---|
| category_id (PK), user_id | |
| content | markdown with `[S2 14:20]` citations and `[[Topic]]` links |
| sources | item ids in citation order (S1 = first) |
| status | `none` \| `building` \| `ready` \| `failed`; error |
| stale | 1 when sources changed after the page was written |
| updated_at | |

A top-level topic's page draws on the items in it **and** in its sub-topics (max 60, newest).

### Chunk (`chunks`, an FTS5 virtual table, porter stemming)
Searchable text pieces: `text, item_id, category_id, user_id, start_seconds, kind`.
`kind` ∈ `summary` (brief + key points, one per outline section), `transcript` (~1,200 characters,
with the start time), `text` (article), `notes`, `topic` (topic page, ~1,500 characters).
FTS5 has no foreign keys: chunks are deleted explicitly when an item is deleted or re-indexed.

### Question (`questions`)
`question, answer` (markdown with `[E3]` citations), `refs` (JSON: n, kind, item_id/category_id,
title, start, url), created_at.

## Incremental learning (v1.4)

| Table / field | Key fields |
|---|---|
| `knowledge_units` | item_id (cascade), concept, statement, importance 1-3, start_seconds, label (new / builds_on / known / contradicts vs. earlier items), match_unit_id (set null if that unit goes), note, user_known |
| `items.novelty` | JSON scores: pct_new, topic_growth (null = first in topic), counts, earlier_items/units, known_but_unwatched_items, topic; `novelty_status`, `novelty_error` |

## Articles and papers (v1.3)

`items.source` is the kind: `youtube` (video), `web` (article), `paper` (arXiv, PDF link or upload; uploads use
`url = upload:<sha256>`). New item fields: `authors`, `word_count` (reading time = words / 230 per minute),
`pdf_url` (arXiv PDF, the PDF link, or `/files/<sha256>.pdf` for uploads). `transcript` holds the full text
for every kind.

## Learning entities (v1.1)

**Item** gains `watch_status` (`to_watch` default \| `watching` \| `watched`), `watched_at`,
`cards_status` (`none` \| `generating` \| `ready` \| `failed`), `cards_error`.
**Category** gains `created_at` (NULL for topics that existed before v1.1, so they never count as "new").

| Table | Key fields |
|---|---|
| `flashcards` | item_id (cascade), question, answer, start_seconds, SM-2 state: ease, interval_days, reps, lapses, due (UTC text, comparable), last_reviewed |
| `reviews` | card_id (cascade), rating 0–3, reviewed_at (for stats and the digest) |
| `learning_paths` | category_id (PK), intro, steps `[{item_id, level, why, learn}]`, gaps, item_ids (the set it was built from), status, error |
| `digests` | period_start/end, content (markdown with `[S#]`), sources (item ids), stats (JSON), seen |

## State machines

**Item:** `pending` → `processing` → `done` | `failed`. Retry/Re-summarize → `pending`.
A server restart turns `pending`/`processing` into `failed` ("Interrupted by a server restart").

**TopicPage:** `none` → `building` → `ready` | `failed`; `ready` + a source change → `stale=1`;
rebuild → `building`. Restart turns `building` into `failed`.
