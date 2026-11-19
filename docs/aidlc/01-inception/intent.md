# Intent

> A personal website that saves the talks, podcasts and articles I watch (system design, inference
> engineering, LLM research, pre-training, fine-tuning, RL, finance, books…), summarizes what was said,
> organizes them by topic automatically, and turns them into a knowledge base I can read and question.

## Who it's for

- **Primary:** one person who watches many long technical videos and wants to keep what they learn.
- **Secondary:** a few people they share the site with (each has a separate library).

## Problem

Long videos (45 minutes to 3+ hours) are watched once and forgotten. Bookmarks don't say what was in
them, and related ideas from different videos never get connected.

## What success looks like

1. Saving a link takes one paste, and within about a minute there's a summary, key points, a
   timestamped outline and a topic.
2. Topics organize themselves and grow with new interests. There's no fixed list to maintain.
3. For any topic there's one page that combines everything saved on it, with links to the exact moments.
4. Questions get answered from *my* library, with sources, and it says so when the library doesn't know.
5. Everything can be exported as plain markdown (Obsidian) and kept forever.
6. It costs cents, not dollars, per month.

## Out of scope (v1)

- Mobile apps, browser extension (a bookmarklet covers saving from any page)
- Non-YouTube video platforms' transcripts (their pages are saved as articles)
- Public hosting (runs on the owner's PC; deployable later)
- Sharing libraries between users

## Inspiration

Andrej Karpathy's *LLM Wiki* pattern (April 2026): an LLM maintains a persistent wiki of markdown
pages built from raw sources, instead of only retrieving from the raw sources at question time.
