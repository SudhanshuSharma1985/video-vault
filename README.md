# Video Vault

A personal website for saving the talks, podcasts and articles you watch or read. You register once with an email and password, then sign in. Each account has its own private library. For each link you paste, it:

1. Gets the **metadata**: title, channel, thumbnail, length, publish date, description.
2. Gets the **transcript** for YouTube videos, or the page text for articles.
3. Asks **DeepSeek V4.1 Flash** (through OpenRouter) for a brief, key points, a timestamped outline, the tools, papers and books mentioned, tags, and a **category**:
   System Design · Inference Engineering · LLM Breakthroughs · SLM Pre-training · Fine-tuning · Reinforcement Learning · Podcasts · Finance · Books · General (you can add your own).
4. Stores everything in a local SQLite database (`vault.db`), sorted by category and searchable.

**Ways to add things**
- Paste a YouTube link (watch, youtu.be, shorts or live) into the top bar.
- Paste **any web page**, such as a blog, newsletter or conference page. Video Vault finds the YouTube videos on it and lets you tick which ones to save. A page with no videos is saved and summarized as an article.
- Use the **bookmarklet** in the sidebar under "Save from any site". Drag it to your bookmarks bar, then click it on any page.

---

## One-time setup

### 1. Python packages
```bash
cd video-vault
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env
```
Then set `SESSION_SECRET` in `.env` to a random value:
```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

### 2. Accounts
Nothing to configure. Open http://localhost:8000/register and create an account with any email address (Gmail or otherwise) and a password of at least 8 characters. After that, sign in at `/login`. Anyone can register their own account, and each account has a separate library.

- Passwords are stored as salted scrypt hashes, never as plain text.
- After 10 wrong attempts in 5 minutes from the same computer, sign-in is paused.
- Once you've registered, you can set `REGISTRATION_OPEN=0` in `.env` and restart, so nobody else can create an account.

### 3. Summaries (OpenRouter)
1. Create a key at https://openrouter.ai/keys and add a few dollars of credit.
2. Put it in `.env` as `OPENROUTER_API_KEY`.

The default model is `deepseek/deepseek-v4.1-flash-1017` ($0.15 per million input tokens, $0.60 per million output tokens). A 45-minute talk is about 12k tokens, so it costs **well under $0.01**. A 3-hour podcast costs about 1–2 cents. To use a different model, change `LLM_MODEL`. Any OpenAI-compatible API works through `LLM_BASE_URL`.

### 4. Run it
```bash
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```
Then open http://localhost:8000.

---

## Good to know
- **Videos without captions** are summarized from their description only, so the summary will be thinner.
- **Summaries are off** if `OPENROUTER_API_KEY` is empty. Links still save with metadata and transcripts. Add the key and press **Retry** on each item.
- If you **change an item's category** by hand, re-summarizing keeps your choice.
- Some sites block scripts like this one (for example Wikipedia), so their pages may fail to load.
- Your data lives in `vault.db`. Back up that one file.

## Deploying later
The app is a single FastAPI process with SQLite, so it runs on Render, Railway or Fly.io with a persistent disk for `vault.db`. Online, use a long password and HTTPS. Note that YouTube often blocks transcript requests from cloud server IPs. If that happens, the hosted app needs a proxy setting for `youtube-transcript-api`.

## Files
```
app/main.py      routes, registration and login, background processing
app/ingest.py    YouTube metadata and transcripts, web page scraping
app/llm.py       summarization prompt and OpenRouter call
app/db.py        SQLite schema and queries
app/templates/   HTML pages
app/static/      CSS and JS
```
