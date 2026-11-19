# Clarifying questions

In AI-DLC the AI asks these **before** designing anything. In v1 most of them were answered one at a
time, mid-build, and each late answer caused rework (see [learnings](../03-operations/learnings.md)).
Answers below are the ones the owner gave.

| # | Question | Answer | Asked in v1? |
|---|---|---|---|
| 1 | Which model writes summaries, and through which provider? | DeepSeek V4.1 Flash via OpenRouter | ✅ up front |
| 2 | Run locally or hosted? | Locally first, deployable later | ✅ up front |
| 3 | How do people sign in? | Register with **any** email + password. No Google Cloud account, so no Google OAuth | ❌ changed 4 times |
| 4 | One user or several? | Several, each with a separate library | ❌ found late |
| 5 | Fixed categories or should they grow? How deep? | Start from a list; the AI files each item into a topic **and sub-topic** and creates new ones as needed | ❌ changed 3 times |
| 6 | Should filing wait for the full transcript? | No. File immediately from title and metadata, refine after the summary | ❌ found late |
| 7 | Monthly budget for model calls? | A few dollars; OpenRouter key has a spending limit | ❌ found through a 402 error |
| 8 | What if YouTube blocks transcript requests, or a video has no captions? | Keep the item, show a clear "retry later" message, never overwrite saved data | ❌ found through an incident |
| 9 | Is this a list of saved videos or a knowledge base? | A knowledge base: topic pages, Q&A, Obsidian export (Karpathy LLM Wiki) | ❌ came last |
| 10 | Can a person override the AI's category? Should re-summarizing undo that? | Yes; a manual choice sticks until "Let AI decide again" | ✅ during build |
| 11 | Where must the data live, and how is it backed up? | One SQLite file on the PC; back it up by copying | ✅ |
| 12 | Anything about the network the app runs on? | Antivirus inspects HTTPS, so Python must trust the Windows certificate store | ❌ found through an error |

## Questions still open

- Should topic pages for top-level topics rebuild automatically (costs more) or only on request (current)?
- Should Ask search use embeddings (better recall, needs an embedding API) instead of keyword search?
- Should the app be deployed so it works from a phone? If so: HTTPS, a long password, and a
  transcript source that cloud IPs aren't blocked from.
