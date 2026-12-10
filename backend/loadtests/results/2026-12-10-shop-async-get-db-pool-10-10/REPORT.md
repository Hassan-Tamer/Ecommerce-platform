# Load test report: shop with async `get_db` and pool 10 + 10, 2026-12-10

**Change from the previous run** (`../2026-12-10-shop-async-get-db/`): the SQLAlchemy pool is
`pool_size=10, max_overflow=10` (20 connections) instead of the default 5 + 10 (15). Everything else is
the same: async `get_db`, `pool_timeout=10`, 40 threads, 1 worker, port 3000 restarted 07:50:48,
7 min stress to 200 users.

New in the monitor: `monitor-idle-in-tx-queries.csv` records the last query of each
*idle in transaction* connection every 2 s.

## Result: every threshold passes, no jam

| | Baseline (sync, 5 + 10) | Async, 5 + 10 | **Async, 10 + 10** |
|---|---:|---:|---:|
| Requests | 29,919 | 25,337 | **46,137** |
| Req/s | 66.4 | 56.3 | **108.7** |
| Failed | 1.31% | 2.10% | **0%** |
| Pool `TimeoutError`s | 435 | 607 | **0** |
| Client timeouts (60 s) | 25 | 73 | **0** |
| median | 18.0 ms | 15.2 ms | 19.6 ms |
| p95 | 265 ms | 144 ms | 234 ms |
| p99 | 31.5 s | 38.9 s | **379 ms** |
| Max | 60 s | 60 s | 1.05 s |
| Jam at 200 users | yes | yes | **no** |
| `/health` right after the test | not answering | not answering for ~10 s | **200 in 3 ms** |

Req/s is higher because nothing jammed: the virtual users never waited 10–60 s, so they made more
requests in the same 7 minutes. The test sends as much as the server can answer, up to its think-time
limit.

## Timeline

| Time | Users | CPU | Connections | |
|---|---|---:|---:|---|
| 07:51–07:53 | 0 → 50 | 12–48% | 2–10 | Pool warms up to its 10 kept connections |
| 07:53–07:55 | 50 → 100 | 39–78% | 10, brief peak 16 | Fine |
| 07:56:13 | ~150 | 93% | 10 | |
| 07:56:46 | ~200 | 109% | **20 (full)** | Then back to 10 |
| 07:57:37–07:57:54 | 200 | 105–108% | **20, 19–20 idle in transaction** | The same situation that jammed before |
| 07:58:11 | 200 → down | 90% | 10 | Recovered by itself within ~20 s |

The pool filled up three times at 200 users, including a moment with all 20 connections idle in
transaction, the state that froze earlier runs. This time it cleared within seconds every time, with no
pool timeouts. CPU stayed at about one full core (90–110%): at 200 users the single process is
CPU-bound, which is the next limit.

## What the query capture showed

541 idle-in-transaction observations over the run, by the table of the last query:

| Last query on | Share |
|---|---:|
| reviews | 29% |
| categories | 32% |
| users (`get_current_user` / `get_optional_current_user`) | 16% |
| product_images, products, cart_items, wishlist_items | ~15% |
| `BEGIN` only | 5% |

These are normal moments between a request's queries or before its session closes. **The users lookup is
not dominant**, so it isn't confirmed as the jam's cause: this run didn't jam, so the capture shows
healthy traffic, not a jam. The hypothesis from the previous report stays open.

## What this means

- **5 more connections were enough to keep 200 users from tipping into the jam.** With 15 connections the
  waits grew until threads and connections blocked each other; with 20 the queue drained before that.
- **The risk isn't gone, just pushed past 200 users.** Threads (40) still outnumber connections (20), and
  the earlier runs show that once both are exhausted the API freezes instead of slowing down. A heavier
  run (e.g. 300 users) would show where it tips now, and the capture would show what the stuck
  connections were doing.
- **The process's CPU is now the limit** at about one core. More workers is the next step for capacity:
  e.g. 4 workers × 20 connections = 80, under `max_connections` = 100 (plus the assistant's ADK pool and
  admin connections).

## Files

| File | What |
|---|---|
| `smoke-*`, `stress-*` | k6 output and summaries, with p99 |
| `monitor.csv` | port 3000's CPU and its own Postgres connections every 2 s |
| `monitor-idle-in-tx-queries.csv` | last query of each idle-in-transaction connection, every 2 s |
| `server.log` | API log for this run (no pool timeouts) |
