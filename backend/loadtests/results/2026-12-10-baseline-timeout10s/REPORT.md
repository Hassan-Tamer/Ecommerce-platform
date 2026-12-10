# Load test report: baselines with a 10 s pool timeout, 2026-12-10

Two runs, one after the other, each against its own API process on an otherwise idle machine:

| | Shop | Assistant |
|---|---|---|
| Script | `loadtests/shop.js` (7 min stress) | `loadtests/assistant.js` (7 min stress), one account per VU |
| Server | port 3000, `--workers 1`, started 06:46:49 | port 3001, `--workers 1`, `ASSISTANT_LLM_BASE_URL` → mock, started 06:55:04 |
| Run | 06:46:56 → 06:54:58 | 06:56:16 → 07:04:12 |
| Peak users | 200 | 50 |

Common settings: SQLAlchemy pool 5 + 10 with **`pool_timeout=10`** (default 30 s); ADK sessions in Postgres
(`adk` schema, its own async pool); `SENTRY_TRACES_SAMPLE_RATE=0.2`; mock LLM at 1,000 ms ± 30% per call,
one tool round per message. 8 cores, 7.5 GB RAM; API, Postgres 12, Redis and k6 on one machine.
`monitor.csv` in each folder records that server's CPU and **its own** Postgres connections every 2 s.

## Overview

| Run | Result | Requests | Req/s | Failed | median | p95 | p99 |
|---|---|---:|---:|---:|---:|---:|---:|
| shop smoke | ✅ | 37 | 1.2 | 0% | 12.2 ms | 49.4 ms | 56.7 ms |
| shop stress | ❌ | 29,919 | 66.4 | 1.31% (393) | 18.0 ms | 265 ms | 31.5 s |
| assistant smoke | ✅ | 4 messages | | 0% | 2.15 s | 2.43 s | 2.45 s |
| assistant stress | ❌ | 974 messages | 2.3 msg/s | 8.2% (80) | 2.28 s | 19.9 s | 21.8 s |

Assistant times are for `POST /assistant/messages` only. A message's floor is about 2 s: two mock LLM calls of ~1 s each.

## Shop

### Compared with run A (same day, 30 s timeout, 10 min profile)

Not a strict comparison: both the timeout and the test length changed.

| | Run A (30 s timeout) | This run (10 s timeout) |
|---|---:|---:|
| Failed | 1.69% (537) | 1.31% (393) |
| Failed by hanging 60 s at the client | 501 | **25** |
| Failed fast with a 500 (pool timeout) | 36 | **368** |
| p99 | 60 s | 31.5 s |
| Req/s | 50.2 | 66.4 |
| API answering after the test | no, still jammed minutes later | jammed at the end, answering again by 07:06 |

**Failing fast did what it should.** Requests that could not get a connection now mostly fail in about
10 s with a 500, instead of hanging until the client gives up at 60 s. Server log: 435 pool `TimeoutError`s.

**It did not prevent the jam.** The timeline is the same shape as run A:

| Time | Users (approx.) | CPU | Connections | |
|---|---|---:|---:|---|
| 06:47–06:51 | 0 → 100 | 19–75% | 4–7 | Fine |
| 06:52:10 | ~170 | 105% | 5 | One core busy |
| 06:52:26 | ~200 | 111% | **15** | Pool full |
| 06:52:59 → 06:54:56 | 200, then down | **2–4%** | 15, all *idle in transaction* | Jammed: connections held, no work done |

Same cause as run A: FastAPI runs `get_db`'s cleanup (`db.close()`) on the same 40 threads as the routes,
so once all 40 wait for one of 15 connections, finished requests can't return theirs. A 10 s timeout
breaks the cycle three times as often as 30 s, so recovery is faster, but the pool is still smaller
than the threadpool.

## Assistant

### Finding 1: the pool caps the assistant at 15 conversations at once (high)

The mock LLM reports **at most 15 calls in flight** during the whole run, with 50 users chatting. 15 is
exactly the app's pool size (5 + 10). Each assistant request holds a database connection for its whole
LLM call: `get_current_user` runs a query, the session stays open until the request ends, and
Postgres shows those connections **idle in transaction**: 15 of them from 07:01:47.

So the assistant's capacity is set by the shop's database pool, not by the LLM or the CPU. CPU stayed
under 61% throughout.

### Finding 2: tool calls need a second connection, so the pool deadlocks (high)

Each message makes one tool call (`search_products`), which runs as a nested request inside the same
process and needs **its own** connection while the outer request still holds one. With 15 outer requests
holding all 15 connections, the nested calls can't get one:

| Time | Users | CPU | App connections idle in transaction | |
|---|---|---:|---:|---|
| 06:57–06:59 | 10 | 5–19% | 0–5 | Fine, replies ~2.2 s |
| 07:00–07:01 | 25 | 24–58% | 3–14 | Slower |
| 07:01:47 | 50 | 58% | 15 | Pool full |
| 07:02:37 → 07:03:43 | 50 | **3–30%** | 15 | Deadlocked: waits end only by the 10 s timeout |

All **80 failures were 500s from the pool timeout** (161 `TimeoutError`s in the server log, some on the
nested calls), in 07:02–07:03. p95 rose from ~2.3 s to 19.9 s: requests waited one or two 10 s timeouts.

### Finding 3: ADK's own pool adds connections

The assistant server used up to **20 Postgres connections**: 15 from the app's pool and 5 from ADK's
session store, which has its own pool (up to 15 more). Count both against `max_connections`.

## What to change, in order

1. **Release the connection before slow work in the assistant.** The route only needs the user's id;
   end the session's transaction before the LLM call. This removes findings 1 and 2: each message would
   hold a connection only while a query runs.
2. **Stop the threadpool outnumbering the pool** (shop jam): pool ≥ threads (e.g. 20 + 20), or threads
   limited to the pool size, or `get_db` cleanup that doesn't need a threadpool thread.
3. **Return 503 instead of 500** for pool timeouts: overload, not a bug.

Test each change on its own, against these two runs.

## Caveats

- **Assistant sessions keep their history between runs.** Each VU has its own account
  (`loadtest-chat+N`), but the accounts and their Postgres sessions are reused, so the next run starts
  with this run's messages. Clear `adk.sessions` for those users before a run that must compare exactly.
- **The shop stress profile changed** from 10 to 7 min since run A (shorter holds at 50 and 100 users).
- One process each; numbers are for comparing runs, not production capacity.

## Files

| Path | What |
|---|---|
| `shop/`, `assistant/` | `smoke-*` and `stress-*` k6 output and summaries (with p99 per endpoint), `monitor.csv`, `server.log` |
| `assistant/mock-stats.json` | Mock LLM counters for the assistant run: 1,800 calls, peak 15 in flight |
| `assistant/mock.log` | Mock LLM log |
