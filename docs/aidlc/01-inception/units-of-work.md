# Units of work

A unit is a slice that can be designed, built, tested and shipped on its own. Bolts are the short
build cycles (hours, not weeks) used for each unit. The "v1 commits" column maps each unit to the
git history.

| Unit | Scope | Stories | Depends on | v1 commits |
|---|---|---|---|---|
| **U1 Ingest** | URL parsing, YouTube metadata + transcripts, page scraping, bookmarklet, choose-videos page | US-1, US-2, US-3 | none | `10b000c`, `e79e569`, `29f6f33` |
| **U2 Summarize & file** | Summary prompt, topic tree, quick classification, manual override, retries | US-1, US-4, US-5 | U1 | `10b000c`, `4921133`, `35257ab`, `d0d4c91` |
| **U3 Accounts** | Registration, login, sessions, per-user data | US-6 | none | `381d220`, `af79f7e` |
| **U4 Library UI** | Sidebar tree, search, item page, notes, delete | US-7, US-8 | U1, U2 | `10b000c`, `4921133` |
| **U5 Knowledge base** | Topic pages, search index, Ask, Obsidian export | US-9, US-10, US-11 | U2, U4 | `b820028` |

## Bolts as they should be planned next time

Each bolt ends with working software and passing tests.

| Bolt | Unit | Outcome |
|---|---|---|
| B1 | U3 | Register/login/logout, per-user isolation, rate limiting, tests |
| B2 | U1 | Save a YouTube link → metadata + transcript stored; YouTube-blocked handling; tests with recorded responses |
| B3 | U2 | Quick classification + topic tree (create/reuse rules); tests with a fake model |
| B4 | U2 | Full summary; token caps; cut-off and broken-JSON handling; never-overwrite rule; tests |
| B5 | U4 | Library, sidebar tree, item page, notes, search |
| B6 | U1 | Pages with several videos; bookmarklet |
| B7 | U5 | Search index + Ask with citations; tests for retrieval and citation mapping |
| B8 | U5 | Topic pages + automatic rebuild + stale flags; tests for citation rendering and locking |
| B9 | U5 | Obsidian export; test that every `[[link]]` resolves |

In v1 the order was roughly B2 → B4 → B5 → B6 → (login rewritten 4×: B1) → B3 → B8/B7/B9, with
several returns to B2/B4 for fixes. Doing B1 and B3 first, with their questions answered up front,
removes most of that rework.

## Backlog (next intents)

1. Automated test suite covering the test plan (highest priority).
2. "Health" page: failed items, YouTube block status, model spend this month.
3. Fallback transcript source (paid API or proxy) when YouTube blocks the network.
4. Optional embeddings for Ask (better recall for paraphrased questions).
5. Deployment (HTTPS, persistent disk, transcript source that works from cloud IPs).
6. Delete or merge empty and duplicate topics.
