# Load test report: assistant with the user id from the JWT, 2026-12-10

**One change from the baseline** (`../2026-12-10-baseline-timeout10s/`): `POST /assistant/messages`
no longer loads the user from the database. `get_current_user_id` takes the id from the access token's
`sub` claim, so the request holds no database connection while the agent waits on the LLM. Its tool
calls are separate requests that use a connection only while they run a query.

Everything else is the same as the baseline: `loadtests/assistant.js` (7 min stress, up to 50 users, one
account per VU), API on port 3001 with `--workers 1` and the mock LLM (1,000 ms ± 30% per call, one tool
round), pool 5 + 10 with `pool_timeout=10`, ADK sessions in Postgres, Sentry sampling 0.2.

| | |
|---|---|
| Server | restarted 07:13:02 with the change |
| Run | smoke 07:13:10, stress 07:13:50 → 07:20:57 |

## Result: every threshold passes

| | Baseline | **JWT user id** |
|---|---:|---:|
| Messages answered | 894 | **1,179** |
| Failed | 8.2% (80 × 500) | **0%** |
| median | 2.28 s | 2.33 s |
| p95 | 19.9 s | **2.85 s** |
| p99 | 21.8 s | **3.09 s** |
| Max | 22.7 s | 3.75 s |
| Pool `TimeoutError`s in server log | 161 | **0** |
| Most LLM calls in flight at once (mock) | 15, the pool size | **20** |
| Most Postgres connections (app + ADK) | 20 | 13 |
| App connections *idle in transaction* | 15, held for minutes | at most 5, for an instant |
| CPU | ≤ 61%, with a deadlocked phase at 3% | ≤ 91%, no stall |
| Thresholds | ❌ failed all four | ✅ passed all four |

The median barely changed: a message's floor is still two mock LLM calls, about 2.2 s. What changed is
the tail and the failures. Every message now finishes close to that floor.

## Why

**The 15-conversation cap is gone.** In the baseline each message held one of the 15 pool connections
for its whole LLM wait, so at most 15 could talk to the LLM at once: the mock counted exactly 15. Now the
mock saw 20 at once. Average concurrency with this traffic is about 50 users × 2.3 s per message ÷
(2.3 s + 7 s of think time) ≈ 12, so 20 is a burst, not a ceiling.

**The tool-call deadlock is gone.** A message's nested tool call is now the only part that needs a
connection, so no request ever holds one connection while waiting for a second. Postgres showed at most
5 connections *idle in transaction*, each for an instant, against 15 held for minutes in the baseline.

**Connections used dropped.** Peak 13 (app pool and ADK's pool together), with 50 users chatting.

## Trade-off of the change

A user deleted after logging in can use the assistant until their access token expires: the route no
longer checks that the user still exists. Other routes still load the user.

## Caveats

- **Session history:** the test accounts' ADK sessions still held the baseline run's messages, so this
  run started with more history than the baseline did. If anything, that makes this run slightly
  slower, so it doesn't flatter the change.
- **The limit wasn't found.** At 50 users nothing failed and CPU peaked at 91% of one core. A higher
  stress profile is needed to find where the assistant breaks now; CPU of the single process is the
  likely next limit.
- One process; numbers are for comparing runs, not production capacity.

## Files

| File | What |
|---|---|
| `smoke-*`, `stress-*` | k6 output and summaries, with p99 |
| `monitor.csv` | port 3001's CPU and its own Postgres connections every 2 s |
| `server.log` | API log for this run |
| `mock-stats.json` | Mock LLM counters: 2,370 calls, peak 20 in flight |
