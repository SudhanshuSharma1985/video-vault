# Learnings from v1

In AI-DLC, what's learned in Operations becomes the input for the next round of Inception. Each
entry: what happened → root cause → the requirement or question that would have prevented it.

| # | What happened | Root cause | Should have been | Now covered by |
|---|---|---|---|---|
| L-1 | Login rewritten 4 times: Google OAuth → single password → registration → any email | "Who signs in, and how?" asked mid-build, one piece at a time | Clarifying questions 3–4 before design | FR-3, ADR-009 |
| L-2 | Categories changed 3 times: fixed list → tree → filing from metadata | Organizing approach not settled up front | Questions 5–6 | FR-2.2, FR-2.3, ADR-006/007 |
| L-3 | Python couldn't reach OpenRouter or some sites (`CERTIFICATE_VERIFY_FAILED`) | Antivirus HTTPS inspection; Python uses its own certificate list | Question 12 + an environment check | NFR-OPS-1, ADR-010 |
| L-4 | Summaries failed with HTTP 402 although credit remained | No `max_tokens`: OpenRouter reserved 131k tokens per call against the key limit | NFR-COST-2 from day 1 | ADR-004 |
| L-5 | YouTube blocked the network for hours | Repeated transcript fetches during testing | Test with recorded responses; never re-fetch saved transcripts | NFR-LIM-1, test-plan note |
| L-6 | A re-summarize during the block **wiped two transcripts** and wrote worse summaries; restored from a backup | Pipeline overwrote stored values with empty results | NFR-REL-1 "never destroy saved data", with a test | ADR-008, T-2.6, T-2.7 |
| L-7 | A blocked video showed no title | Metadata saved only after the transcript step | Save each stage's results as soon as they exist | `process_item` step 1 |
| L-8 | Quick classification returned **empty** replies; summaries cut off mid-JSON | DeepSeek thinking tokens count against `max_tokens` | Check the model's behaviour (thinking, limits) when choosing it | ADR-005, T-2.8 |
| L-9 | First classification test "passed" without calling the model | The test item already had a category, so the step was skipped | Tests must assert the call happened, on data prepared for the case | Test plan |
| L-10 | Register page crashed on any validation error | Template helper parameter `name` clashed with the form field `name` | Unit tests for every error path | T-3.1 |
| L-11 | Infinite redirect between `/` and `/login` after a database reset | Session pointed to a user that no longer existed | Test "stale session" | T-3.6 |
| L-12 | "Searching your library…" spinner always visible | CSS `display:flex` overrode the `hidden` attribute | Visual check per page before release | `[hidden]{display:none!important}` |
| L-13 | An unknown account appeared on the local site | Registration open, site reachable on the network | Decide who may register (question 4); close registration after setup | FR-3.3, runbook |

## What went well

- Asking the 2 up-front questions (model, hosting) avoided rework on those.
- Testing on **copies** of the database protected real data; a backup before risky changes made L-6 recoverable.
- Simulated model replies made pipeline tests free; live calls were used only for final checks.
- Small commits per change made the history easy to map to units (see units-of-work).

## For the next feature

Before building: write the intent, answer the clarifying questions (add new ones to
[clarifying-questions.md](../01-inception/clarifying-questions.md)), add stories with acceptance criteria,
record decisions, and write the tests from the test plan first.
