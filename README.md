# Video Vault

A personal website for saving the talks, podcasts and articles you watch or read. You register once with an email and password, then sign in. Each account has its own private library. For each link you paste, it:

1. Gets the **metadata**: title, channel, thumbnail, length, publish date, description.
2. Gets the **transcript** for YouTube videos, or the page text for articles.
3. Asks **DeepSeek V4.1 Flash** (through OpenRouter) for a brief, key points, a timestamped outline, the tools, papers and books mentioned, tags, and where to file it in a **two-level topic tree**:
   - The tree starts with: AI System Design · Inference Engineering · LLM Breakthroughs · SLM Pre-training · Fine-tuning · Reinforcement Learning · Podcasts · Finance · Books · General.
   - For each item the model picks a topic and a **sub-topic** (for example *AI System Design › Agentic System Design* or *AI System Design › Caching & Prompt Optimization*). It reuses existing ones when they fit and creates new ones when they don't, so the sidebar grows as you save more. It can also add a new main topic when nothing fits.
   - **Filing happens in two steps.** As soon as you save a link, a quick model call (about 2 seconds, a fraction of a cent) files it from the title, channel, description and YouTube's keywords and category alone, so it lands in the right topic even if the transcript can't be fetched yet. When the full summary is ready, the category is refined using the whole transcript.
   - You can override the category on any item. Your choice sticks, and "Let AI decide again" undoes it. You can also add topics yourself from the sidebar.
4. Stores everything in a local SQLite database (`vault.db`), sorted by category and searchable.

**Knowledge base** (inspired by Karpathy's "LLM Wiki" idea)
- **Topics → topic pages.** For every topic and sub-topic, the AI writes one wiki-style page that *combines* all the sources filed there: key ideas, where sources agree or differ, takeaways, tools, open questions and links to related topics. Every claim cites its source, down to the timestamp (click **[2 · 14:20]** to jump to that moment). A page rewrites itself when you save a new source into its topic, and parent topics are marked "outdated" so you can refresh them with one click (**Write missing & outdated pages**).
- **Ask.** Ask anything; the answer comes only from your saved transcripts, summaries, notes and topic pages, with every claim cited. If your library doesn't cover it, it says so instead of making things up. Past questions are kept.
- **Export to Obsidian.** On the Topics page, **⬇ Export to Obsidian** downloads a zip of linked markdown notes (one per topic page, source and transcript, plus a home note and your Q&A). Unzip it into an Obsidian vault and open the graph view.

**🧠 Incremental learning: how much is new to you?**
- Every item is broken into small "knowledge units" (one idea each, weighted by importance). A new item's units are compared with everything you saved **before** it on the same topic (the topic and its sub-topics), and each is labelled 🆕 new, ➕ builds on, ✓ already known, or ⚠️ contradicts, with a link to where you learned it (down to the timestamp).
- The item page shows **"X% new to you"** and **"adds about +Y% to your <topic> knowledge"** (or "doubles / triples it" for a young topic), a breakdown bar, **Skip to the new parts** (videos), and an **I already know this** button per idea. Library and Queue cards show "🧠 X% new"; topic pages show how many ideas you hold.
- Saved isn't learned: knowledge from items you haven't watched/read yet counts half until you finish them, and scores update when you do. Flashcards skip what you already know.
- Scores are approximate (the AI judges borderline cases); every label links to its evidence. Cost: about 0.03 cents extra per new item (units come out of the summary step); scoring an existing library once costs about 0.4 cents per item.

**Infographics**
- Every video gets a one-page **infographic** as soon as its summary is ready: headline, big idea, key numbers, key ideas with icons, a step-by-step flow, a comparison and takeaways, in the topic's colour scheme. **⬇ PNG** downloads it (2× resolution); **Full size** opens it alone for printing or saving as PDF.
- Numbers are checked against the video's summary, so none are invented, and sponsor segments are left out.

**Learning, not just collecting**
- **To watch.** Every video is To watch, Watching or Watched. The **To watch** page lists what's left, grouped by topic and in learning-path order.
- **Review.** When you mark a video Watched, flashcards are made from its key points. **Review** shows the ones that are due (spaced repetition: the better you know a card, the longer until it returns). The number in the menu is how many are due.
- **Learning paths.** On any topic with 2+ videos, **🧭 Learning path** orders them from basics to advanced, says why each comes where it does, and what's missing.
- **Digest.** Every 7 days (while the app runs) you get a digest: what you saved and watched, highlights, and what to watch next. A dot in the menu means a new one is waiting.

**Three kinds of items: 🎬 videos, 📰 articles, 📄 papers**
- Paste a **YouTube link** (watch, youtu.be, shorts or live) into the top bar.
- Paste an **article** (blog post, newsletter, docs page): the main text is extracted cleanly (menus, cookie banners, comments and share buttons removed) with author, date and site. If the page embeds YouTube videos, you can tick which videos to save, and/or the page itself.
- Paste an **arXiv link** (abstract or PDF, any version): official title, authors, date and abstract from arXiv, plus the full text of the PDF.
- Paste a link to **any PDF**, or press **⬆ PDF** to upload one from your computer. The AI reads the title and authors off the first page when the PDF doesn't record them. Uploaded files are kept in `uploads/` (not in git) and only the account that uploaded a PDF can open it. Limit: 40 MB; scanned PDFs without a text layer can't be read.
- Papers get paper-style summaries (problem, method, results with numbers, limitations). Articles and papers show reading time and use **To read / Reading / Read**. Flashcards, infographics, topic pages, Ask, learning paths and the digest work the same for all three kinds; the library can be filtered by kind.
- Use the **bookmarklet** in the sidebar under "Save from any site". Drag it to your bookmarks bar, then click it on any page.

---

## One-time setup

### 1. Python packages
```bash
cd video-vault
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.local.example .env.local
```
Settings live in two files:
- **`.env`** (committed): model, database path, registration on/off. No secrets.
- **`.env.local`** (never committed, see `.gitignore`): your `OPENROUTER_API_KEY` and `SESSION_SECRET`. Values here override `.env`. If `SESSION_SECRET` is empty, a random one is generated into this file on first start.

**The repository includes `vault.db`** (a snapshot of the library: videos, summaries, transcripts, topics, flashcards, digests, and the account's email and password hash). A fresh clone starts with that library; sign in with the existing account, or register a new one (which gets an empty library). Commit `vault.db` again to update the snapshot; stop the server first so it's complete.

### 2. Accounts
Nothing to configure. Open http://localhost:8000/register and create an account with any email address (Gmail or otherwise) and a password of at least 8 characters. After that, sign in at `/login`. Anyone can register their own account, and each account has a separate library.

- Passwords are stored as salted scrypt hashes, never as plain text.
- After 10 wrong attempts in 5 minutes from the same computer, sign-in is paused.
- Once you've registered, you can set `REGISTRATION_OPEN=0` in `.env` and restart, so nobody else can create an account.

### 3. Summaries (OpenRouter)
1. Create a key at https://openrouter.ai/keys and add a few dollars of credit.
2. Put it in `.env.local` as `OPENROUTER_API_KEY`.

The default model is `deepseek/deepseek-v4.1-flash-1017` ($0.15 per million input tokens, $0.60 per million output tokens). A 45-minute talk is about 12k tokens, so it costs **well under $0.01**. A 3-hour podcast costs about 1–2 cents. To use a different model, change `LLM_MODEL`. Any OpenAI-compatible API works through `LLM_BASE_URL`.

### 4. Run it
```bash
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```
Then open http://localhost:8000.

---

## Good to know
- **Videos without captions** are summarized from their description only, so the summary will be thinner.
- **"YouTube is temporarily blocking transcript requests"**: YouTube limits how many transcripts one internet connection can fetch. Wait a few hours and press Retry. Transcripts are saved, so re-summarizing never asks YouTube again.
- **OpenRouter credit**: each summary reserves up to 6,000 output tokens. If you see a 402 "requires more credits" error, add credit or raise the key's limit on openrouter.ai.
- **Summaries are off** if `OPENROUTER_API_KEY` is empty. Links still save with metadata and transcripts. Add the key and press **Retry** on each item.
- If you **change an item's category** by hand, re-summarizing keeps your choice.
- Some sites block scripts like this one (for example Wikipedia), so their pages may fail to load.
- Your data lives in `vault.db`. Back up that one file.

## Deploying later
The app is a single FastAPI process with SQLite, so it runs on Render, Railway or Fly.io with a persistent disk for `vault.db`. Online, use a long password and HTTPS. Note that YouTube often blocks transcript requests from cloud server IPs. If that happens, the hosted app needs a proxy setting for `youtube-transcript-api`.

## Design documents
[`docs/aidlc/`](docs/aidlc/README.md) holds the AI-DLC documents: intent, requirements, user stories, units of work, domain model, architecture, design decisions, test plan, runbook, monitoring and the lessons from v1. Start there before building the next feature.

## Files
```
app/main.py      routes, registration and login, background processing
app/ingest.py    YouTube metadata and transcripts, web page scraping
app/llm.py       summarization prompt and OpenRouter call
app/wiki.py      topic pages, search + "Ask my library", Obsidian export
app/learn.py     watch status, flashcards (SM-2), learning paths, weekly digest
app/infographic.py  per-item infographic: extraction, number checks, ad filtering
app/novelty.py   incremental learning: knowledge units, comparison, scores
uploads/         uploaded PDFs (git-ignored)
tests/          pytest suite (fake model, throwaway database)
app/db.py        SQLite schema and queries
app/templates/   HTML pages
app/static/      CSS and JS
```
