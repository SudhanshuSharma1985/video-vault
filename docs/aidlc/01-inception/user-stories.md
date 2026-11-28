# User stories

Format: *As a … I want … so that …*, then acceptance criteria (AC). Requirement IDs in brackets.

## Saving

**US-1 Save a video** [FR-1.1, FR-1.5, FR-1.6, FR-2.1]
As a learner, I want to paste a YouTube link and get a summary, so that I remember what the video said.
- AC1: Any YouTube URL form is accepted and normalized to one canonical URL.
- AC2: Within seconds the item shows title, channel and thumbnail; within about a minute it shows brief, key points, outline and mentions.
- AC3: Pasting an already-saved link opens the existing item instead of creating a duplicate.

**US-2 Save videos from a page** [FR-1.2]
As a learner, I want to paste a blog or conference page and choose which of its videos to save.
- AC1: Videos on the page are listed with thumbnail, title and channel.
- AC2: If more than 5 are found, none are pre-ticked; already-saved ones are disabled.
- AC3: A page with no videos is saved and summarized as an article.

**US-3 Save from anywhere** [FR-1.3]
As a learner, I want a bookmark button that saves the page I'm on.
- AC1: Clicking it opens Video Vault with the URL filled in and asks before saving.

## Filing

**US-4 Automatic topics** [FR-2.2, FR-2.3]
As a learner, I want each item filed under a topic and sub-topic automatically, so that I never maintain categories.
- AC1: An item gets a topic within ≈ 2 s of saving, even if its transcript can't be fetched.
- AC2: Existing topics are reused when they fit; new topics/sub-topics appear in the sidebar when they don't.
- AC3: Sub-topic names don't repeat their parent's name and aren't near-duplicates of existing ones.

**US-5 Override the AI** [FR-2.4]
As a learner, I want to move an item to another topic and have it stay there.
- AC1: A manual choice survives Retry and Re-summarize.
- AC2: "Let AI decide again" clears the manual choice and re-files the item.

## Accounts

**US-6 Register and sign in** [FR-3.1, FR-3.2, NFR-SEC-1, NFR-SEC-2]
As a new user, I want to create an account with my own email, so that my library is private.
- AC1: Any valid email works; invalid email, short password, mismatched passwords and duplicate emails show clear messages.
- AC2: Another account cannot see or open my items (404).
- AC3: Ten wrong passwords in five minutes pause sign-in.

## Library

**US-7 Find things** [FR-4.1, FR-4.2]
As a learner, I want to browse by topic and search everything, including my notes.

**US-8 Take notes** [FR-4.3]
As a learner, I want to add my own notes to an item, and have them included in search, Ask and the export.

## Knowledge base

**US-9 Topic pages** [FR-5.1, FR-5.2]
As a learner, I want one page per topic that combines everything I've saved on it.
- AC1: Every claim cites a source; timestamped citations open the video at that moment.
- AC2: Related topics are linked; links to topics that don't exist are shown as plain text.
- AC3: Saving a new item into a topic rewrites that topic's page; parent pages show "outdated".
- AC4: Citations that point to a non-existent source are dropped, never shown as broken links.

**US-10 Ask my library** [FR-5.3]
As a learner, I want to ask a question and get an answer from my own sources.
- AC1: Every claim cites an excerpt; excerpts link to the item or the moment in the video.
- AC2: If the library doesn't contain the answer, the reply says so and points to the closest material.
- AC3: Answers come from several sources when several are relevant (at most 3 excerpts per source).
- AC4: Past questions are kept and can be deleted.

## Incremental learning (v1.4)

**US-18 Is this worth my time?** [FR-9.1 – FR-9.4]
As a learner, when I save something I want to know how much it adds to what I already have on that topic, so I can skip what I know and focus on what's new.
- AC1: The item shows "% new to you" and "+% to my <topic> knowledge" (or "first item in this topic").
- AC2: Every "already know", "builds on" and "contradicts" label links to the earlier item (and timestamp) it's based on.
- AC3: Things I saved but haven't finished only half count as known; finishing them updates the scores.
- AC4: "I already know this" lowers the score immediately; flashcards don't repeat what I know.
- AC5: Only my own earlier items in the same topic are compared; items saved later never count.

## Articles and papers (v1.3)

**US-17 Save what I read, not just what I watch** [FR-8.1 – FR-8.5]
As a learner, I want to save articles and research papers (links or my own PDFs) and get the same summaries, topics, flashcards and infographics as for videos.
- AC1: A blog link becomes an article with clean text, author and date; an arXiv or PDF link becomes a paper; I can upload a PDF.
- AC2: Paper summaries cover problem, method, results with numbers and limitations; a PDF without metadata still gets its real title.
- AC3: The app says "read" for articles and papers, shows reading time, and lets me filter the library by kind.
- AC4: Nobody else can open a PDF I uploaded.

## Infographics (v1.2)

**US-16 See a video at a glance** [FR-7.1 – FR-7.3]
As a learner, I want a one-page infographic of every video I save, so I can grasp or share it in seconds.
- AC1: It appears on the video page automatically once the summary is ready.
- AC2: No number appears that isn't in the summary; nothing from sponsor segments appears.
- AC3: I can download it as a PNG or print it; it's readable on a phone.

## Learning (v1.1)

**US-12 Know what's left to watch** [FR-6.1, FR-6.2]
As a learner, I want to mark videos as watched and see a queue of the rest, grouped by topic.
- AC1: New items start as To watch; one click changes the status from the item page, the queue or a path.
- AC2: The queue shows Watching first, then topics; a learning path's items stay together in step order.

**US-13 Remember what I watched** [FR-6.3, FR-6.4]
As a learner, I want flashcards from the videos I've watched, reviewed at growing intervals.
- AC1: Marking a video Watched for the first time creates its cards (no duplicates on later clicks).
- AC2: Review shows one due card; ratings reschedule it (Again 10 min, Good 1 → 3 → ×ease days); due count shown in the nav.
- AC3: Users can't review or delete each other's cards.

**US-14 Watch in the right order** [FR-6.5]
As a learner, I want the videos in a topic ordered from basics to advanced, with reasons.
- AC1: Every item appears exactly once, even if the model skips or repeats one.
- AC2: The page shows progress and says when new items have been added since the path was made.

**US-15 Weekly reflection** [FR-6.6]
As a learner, I want a weekly summary of what I saved and watched and what to watch next.
- AC1: Written automatically once every 7 days; flagged until opened.
- AC2: Picks come only from my queue and link to the items.

**US-11 Take it with me** [FR-5.4]
As a learner, I want to export my knowledge base to Obsidian so that I own it as plain files.
- AC1: The zip contains linked notes for topic pages, sources, transcripts, Q&A and a home note.
- AC2: Citations become `[[source note]]` links (plus timestamp links); topic links resolve to topic notes.
