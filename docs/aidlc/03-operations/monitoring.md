# Monitoring

v1 has no dashboard; problems show up as failed items in the UI and as `ERROR:vault` lines in the
server log. This lists what to watch and the signals that exist today. A small "Health" page that shows
all of it is backlog item 2.

| What can go wrong | Signal today | Where | Action |
|---|---|---|---|
| YouTube blocks transcript requests from this network | Item error "YouTube is temporarily blocking transcript requests…" | Item page / tile "needs retry" | Wait hours, or switch network, then Retry. Avoid saving dozens of videos in one burst |
| OpenRouter credit or key limit reached | Error containing `402` / "requires more credits" | Item, topic page or Ask error | Add credit or raise the key limit |
| Model returns cut-off or broken output | `Unexpected model reply` / "too long and got cut off" (rare after ADR-005) | Item error, log | Retry; if repeated, raise the cap in `llm.py` |
| OpenRouter unreachable / certificate error | "Could not reach the model API" / `CERTIFICATE_VERIFY_FAILED` | Item error | Check internet; `truststore` must be installed (ADR-010) |
| A web page can't be fetched (403, certificate) | "Couldn't open that page" | Library flash message | Site blocks scripts; nothing to do |
| Quick classification failed | `quick classify failed for item N` | Log only (the summary files it anyway) | None, unless frequent |
| Topic page failed | Badge "failed" (hover for the error) | Topics page | Rewrite page |
| Topic pages outdated | Badge "outdated" | Topics page | Write missing & outdated pages |
| Server restarted mid-work | "Interrupted by a server restart" | Item / topic page | Retry / rewrite |
| Flashcards couldn't be made | "Couldn't make flashcards: …" | Item page, Flashcards section | Make flashcards again |
| Learning path failed / outdated | Error or "sources changed since this path was made" | Topic › Learning path | Rebuild path |
| No weekly digest | Digest page shows an old date | Digest page | Server wasn't running; it writes one on next start, or press Write one now |
| Password guessing | Repeated "Wrong email or password" from one IP; 10 → pause | Log (`POST /login` 303 bursts) | Close registration, use long passwords |

## Useful queries

```sql
-- failed items and why
SELECT id, title, error, updated_at FROM items WHERE status='failed' ORDER BY updated_at DESC;
-- items per topic
SELECT c.name, COUNT(i.id) FROM categories c LEFT JOIN items i ON i.category_id=c.id GROUP BY c.id;
-- topic pages not ready
SELECT category_id, status, stale, error FROM topic_pages WHERE status!='ready' OR stale=1;
```

## Cost

Spend isn't recorded by the app. Check the OpenRouter dashboard. Expected per item: < 1¢
(classify + summary + one topic page rebuild); per question: < 1¢.
