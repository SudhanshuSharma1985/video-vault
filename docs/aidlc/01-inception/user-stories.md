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

**US-11 Take it with me** [FR-5.4]
As a learner, I want to export my knowledge base to Obsidian so that I own it as plain files.
- AC1: The zip contains linked notes for topic pages, sources, transcripts, Q&A and a home note.
- AC2: Citations become `[[source note]]` links (plus timestamp links); topic links resolve to topic notes.
