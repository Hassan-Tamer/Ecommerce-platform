# Load test report: run A, 2026-12-10

**Run A: new baseline.** 1 uvicorn worker, SQLAlchemy default pool (5 + 10 overflow, 30 s timeout).

| | |
|---|---|
| Script | `loadtests/shop.js` with the fixed product choice (VUs on one account never share a product) |
| Server | `uvicorn app.main:app --port 3000 --workers 1`, started 06:05:02 |
| Sentry | `SENTRY_TRACES_SAMPLE_RATE=0.2` |
| Machine | 8 cores, 7.5 GB RAM; API, Postgres 12.22, Redis and k6 on the same machine |
| Postgres | `max_connections` = 100, app connects directly on port 5432 (no PgBouncer) |
| Monitor | `monitor.csv`: API CPU and Postgres connections every 2 s |

> **The 200-user part of the stress run was contaminated.** At 06:17:40 a second API process
> (`uvicorn ... --port 3001`) and at 06:18:18 `loadtests/mock_llm.py` were started on the same
> machine and database, during the ramp to 200 users. Smoke, load and stress up to about 06:17:40
> are clean. The collapse started at 06:17:21, before those processes, but its depth and length
> after 06:17:40 cannot be trusted. **Repeat the stress run with nothing else running.**

## Overview

| Test | Result | Requests | Req/s | Failed | median | p95 | p99 | Max |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| smoke (1 user) | ✅ passed | 38 | 1.2 | 0.00% | 17.3 ms | 53.1 ms | 69.2 ms | 77.4 ms |
| load (30 users) | ✅ passed | 7,339 | 26.9 | 0.00% | 11.4 ms | 29.5 ms | 42.1 ms | 291.6 ms |
| stress (200 users) | ❌ failed | 31,618 | 50.2 | 1.69% (537) | 13.3 ms | 194.6 ms | 60 s | 60 s |

### Compared with 2026-12-08

| | 12-08 load | **A load** | 12-08 stress | **A stress** |
|---|---:|---:|---:|---:|
| Req/s | 26.4 | 26.9 | 63.3 | 50.2 |
| Failed | 0.00% | 0.00% | 1.20% | 1.69% |
| p95 | 30.4 ms | 29.5 ms | 369.1 ms | 194.6 ms |
| p99 | 47.1 ms | 42.1 ms | 31.65 s | 60 s |

Load is the same as on 12-08: the API is fast and error-free at normal traffic. Stress again
broke at about 200 users. Its numbers are not comparable: the 12-08 script had colliding test
users, and this run was contaminated at the end.

## Stress timeline (from `monitor.csv` and k6 output)

| Time | Users (approx.) | API CPU | Postgres connections | What happened |
|---|---|---:|---:|---|
| 06:11–06:14 | 0 → 50 | 18–49% | 5 | Fine |
| 06:14–06:17 | 50 → 100, hold | 55–80% | 5, brief peaks to 9–13 | Fine. Pool rarely needed overflow |
| 06:17:08 | ramp to 200 begins | | | |
| 06:17:21 | ~120 | 80% | **15 (pool full)** | First time all 5 + 10 connections in use |
| 06:17:29–06:17:40 | ~140 | 95–107% | 15 | One process now using about one full core |
| 06:17:40 | | | | ⚠ second API on port 3001 starts (contamination) |
| 06:17:48 | ~160 | | 15, none idle | Every connection checked out |
| 06:17:54 onward | 160 → 200 | **0–5%** | 15–16 | API stops working: CPU near zero, connections held |
| 06:18:51–06:21:38 | 200, then down | ~0% | 15–31 (incl. port 3001) | 501 requests time out at k6's 60 s limit |
| after 06:21:38 | 0 | 0% | 15 "idle in transaction" | **Still jammed with no traffic.** `/health` times out |

The other 36 failures (537 − 501) were error responses, not timeouts.

## Findings

### 1. Pool full at about 120 users, then the API jams instead of slowing down (high)

Up to 100 users the pool needed only its 5 base connections. Past about 120 it used all 15, and
CPU reached one full core. Then something worse than queueing happened. CPU fell to almost zero,
all 15 connections stayed checked out, and the API stopped answering, even `/health`, which uses
no database. It stayed like that after k6 stopped. Postgres showed the 15 connections
`idle in transaction`: the app was holding them, not using them.

**Probable cause: FastAPI's threadpool and the pool lock each other.** This is not confirmed yet;
it needs a thread dump (see below).

- `get_db` is a sync generator dependency. FastAPI runs its cleanup (`db.close()`, which returns
  the connection to the pool) in the **same 40-thread pool** that runs the sync routes.
- Under overload, all 40 threads are busy with requests waiting up to 30 s for a connection.
- Requests that have finished cannot run `db.close()`, because no thread is free. Their
  connections are never returned, so the waiting threads never get one.
- Only the 30 s pool timeouts break the cycle, and a backlog of requests that k6 had already
  abandoned keeps the threads full. `/health` is a sync route too, so it waits for a thread.

This is a known FastAPI and SQLAlchemy pattern: it happens whenever the threadpool (40) is larger
than the pool (`pool_size + max_overflow`, here 15). It also explains the 150 s server-side
durations Sentry showed on 12-08.

**To confirm** while it is jammed: `sudo py-spy dump --pid <uvicorn pid>`. It should show most
threads waiting inside SQLAlchemy's `QueuePool`.

### 2. CPU was not the trigger up to 100 users (corrects an earlier guess)

At 100 users the single process used 55–80% of one core and only 5 connections, so it had
headroom. The pool filled and CPU reached 100% together, around 120–140 users. The 12-08 report's
idea that a CPU-starved process slowed every request is not supported below 100 users.

### 3. Monitor bug (minor)

`monitor.csv`'s `active`, `idle` and `idle_in_tx` columns are wrong: the parser split the state
name `idle in transaction` on spaces, so those connections are missing from the three columns.
`total` is correct. Fix the monitor before the next run.

## What this means for run B

A pool of 10 + 10 (20 connections) is still smaller than the 40 threads, so it can jam the same
way. Run B should do one of these, as its single change:

- make `pool_size + max_overflow` at least 40 (e.g. 20 + 20), with `pool_timeout=5`; or
- keep a smaller pool and limit FastAPI's threadpool to the pool size; or
- make `get_db`'s cleanup not need a threadpool thread.

## Before the next run

1. Restart the API on port 3000 (it is still jammed). Take the py-spy dump first if possible.
2. Stop the API on port 3001 and `mock_llm.py` while running `shop.js`.
3. Repeat **run A stress** with nothing else running, so A and B are comparable.

## Files

| File | What |
|---|---|
| `smoke-summary.json`, `load-summary.json`, `stress-summary.json` | k6 end-of-test summary per run. Login tokens removed. No p(99) per endpoint: k6's default summary stats leave it out (the 12-08 run set `--summary-trend-stats`) |
| `smoke-output.txt`, `load-output.txt`, `stress-output.txt` | Full k6 console output, including every failed request |
| `monitor.csv` | API CPU % and Postgres connection counts every 2 s (see finding 3) |
| `REPORT.md` | This report |
