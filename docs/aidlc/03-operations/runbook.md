# Runbook

## Install (Windows)

```bash
cd video-vault
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.local.example .env.local
```

Secrets go in **`.env.local`** (git-ignored); everything else is in **`.env`** (committed). `.env.local` wins.

| Setting | File | Value |
|---|---|---|
| `OPENROUTER_API_KEY` | `.env.local` | key from openrouter.ai/keys; set a spending limit on the key |
| `SESSION_SECRET` | `.env.local` | leave empty to have one generated on first start. Changing it signs everyone out (no data lost). Anyone who knows it can forge logins |
| `LLM_MODEL` | `.env` | `deepseek/deepseek-v4.1-flash-1017` (any OpenAI-compatible model works) |
| `LLM_BASE_URL` | `.env` | `https://openrouter.ai/api/v1` |
| `REGISTRATION_OPEN` | `.env` | `1` until everyone has registered, then `0` |
| `DATABASE_PATH` | `.env` | `vault.db` (relative to the `video-vault` folder) |

## Run

```bash
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

Open http://localhost:8000 and register at `/register`.

On startup the app: creates or upgrades the database (migrations are automatic and additive), marks
interrupted work as failed, and indexes any summarized items that aren't searchable yet.

While running, a background thread checks hourly and writes a weekly digest for anyone whose last one
is 7+ days old.

## Run the tests

```bash
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest -q
```

Tests use a throwaway database and a fake model; they never touch `vault.db`, the real API key or YouTube.

## Upgrade

1. Stop the server.
2. Copy `vault.db` somewhere safe (see Backup).
3. `git pull` (or replace the code), then `pip install -r requirements.txt`.
4. Start the server; check the log for errors.

## Backup and restore

- **The git repository holds a snapshot of `vault.db`.** To update it: stop the server (so the database is complete), commit `vault.db`, push. Note the repo is public, so the snapshot (including the account email and password hash) is public too.

- **Backup:** stop the server (or accept a copy that may be a few seconds behind) and copy `vault.db`,
  plus `vault.db-wal` if present. Keep a copy off the PC.
- **Restore:** stop the server, put the copy back as `vault.db`, delete any `vault.db-wal`/`-shm`, start.
- **Partial restore** (one item's lost transcript or summary): attach the backup in SQLite and copy
  the columns for that item id. This was done once in v1, see learnings L-6.
- The Obsidian export is a readable copy of everything except passwords and settings.

## Common tasks

| Task | How |
|---|---|
| Item stuck as failed | Open it → **Retry**. If the error says YouTube is blocking, wait a few hours or switch network (phone hotspot) |
| Topic pages outdated | Topics → **Write missing & outdated pages** |
| Stop new sign-ups | `REGISTRATION_OPEN=0` in `.env`, restart |
| Change model | `LLM_MODEL` in `.env`, restart |
| Rotate the OpenRouter key | Create a new key, replace it in `.env.local`, restart, delete the old key on openrouter.ai |
| Someone forgot their password | No reset flow yet. Delete their row in `users` only if they agree to lose their library, or set a new hash with `app.main.hash_password` |

## Deploying (not done yet)

Render / Railway / Fly.io with a persistent disk for `vault.db`; set `.env` values as environment
variables; serve over HTTPS; `REGISTRATION_OPEN=0` after registering. **Known blocker:** YouTube often
blocks transcript requests from cloud server IPs; a proxy or transcript API is needed first.
