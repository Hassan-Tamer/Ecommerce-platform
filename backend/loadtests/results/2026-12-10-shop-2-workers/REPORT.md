# Load test report: shop with 2 workers, 2026-12-10

**Change from the previous run** (`../2026-12-10-shop-async-get-db-pool-10-10/`): `uvicorn --workers 2`
instead of 1. Same code: async `get_db`, pool 10 + 10 with `pool_timeout=10` **per worker**, 40 threads
per worker. Port 3000 restarted 08:05:42 (parent 90121, workers 90126 and 90127). Same 7 min stress
profile to 200 users. The monitor sums both workers' CPU and Postgres connections.

## Result: every threshold passes, latency about 5× lower

| | 1 worker | **2 workers** |
|---|---:|---:|
| Requests | 46,137 | 48,169 |
| Req/s | 108.7 | 113.3 |
| Failed | 0% | 0% |
| median | 19.6 ms | **10.6 ms** |
| p95 | 234 ms | **44 ms** |
| p99 | 379 ms | **151 ms** |
| Max | 1.05 s | 463 ms |
| p95 `GET /products` | 245 ms | **42 ms** |
| p95 `GET /products/slug/:slug` | 190 ms | **27 ms** |
| p95 `POST /cart/items` | 298 ms | **68 ms** |
| Peak CPU | 110% (one core, saturated) | 174% (of 200%) |
| Peak Postgres connections | 20 (pool full) | 21 of 40 possible |
| Peak idle in transaction | 20 | 11 |

Req/s barely moved because the test limits it: each virtual user pauses 1–3 s between steps, so 200
users can only send about 110–115 requests a second. Both setups answered nearly all of it. What changed
is how long each request waited.

## Why

With 1 worker, the single Python process hit one full core (90–110% CPU) from about 150 users. Requests
queued for CPU, each held its database connection longer, and the pool filled to 20 three times.

With 2 workers, the load is split across two processes, and Python's GIL limits each to one core, so
together they can use two. Peak CPU was 174%: busy, but with headroom. Requests no longer queue for CPU,
so they finish and return their connections quickly: at most 21 connections were in use across both
pools, and the pool never filled.

| Time | Users | CPU (both workers) | Connections (both) |
|---|---|---:|---:|
| 08:06–08:08 | 0 → 50 | 17–50% | 2–9 |
| 08:08–08:10 | 50 → 100 | 46–82% | 12–19 |
| 08:11–08:12 | 100 → 200 | 111–174% | 20 |
| 08:13 | down | 32% → 0 | 20 kept open (10 per worker) |

## Notes

- **Connections per worker:** each worker has its own pool. 2 × (10 + 10) = 40 possible; 21 used. For
  4 workers: 80 possible, plus the assistant server's two pools and admin connections, against
  `max_connections` = 100. Above that, PgBouncer.
- **Still not the limit.** 200 users didn't saturate two cores. A heavier profile (300–400 users) would
  show where 2 workers break, and whether the thread/connection jam appears again past that point.
- **Same machine.** k6, Postgres and Redis share the 8 cores, so these numbers are for comparing runs.

## Files

| File | What |
|---|---|
| `smoke-*`, `stress-*` | k6 output and summaries, with p99 |
| `monitor.csv` | CPU and Postgres connections of both workers every 2 s |
| `monitor-idle-in-tx-queries.csv` | last query of each idle-in-transaction connection |
| `server.log` | API log (no pool timeouts) |
