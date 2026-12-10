# Load test report: shop with async `get_db`, 2026-12-10

**One change from the baseline** (`../2026-12-10-baseline-timeout10s/shop/`): `get_db` is an `async`
dependency, so creating and closing the session (`db.close()`) run on the event loop instead of the
40-thread pool. Routes stay sync. Threads 40, pool 5 + 10, `pool_timeout=10`, 1 worker, port 3000
restarted 07:37:45. Same 7 min stress profile.

**The idea being tested:** the jam came from finished requests unable to get a thread to run
`db.close()`. If so, this change should remove it.

## Result: the jam is still there. The theory was wrong, or at least not the main cause

| | Baseline (sync `get_db`) | **Async `get_db`** |
|---|---:|---:|
| Requests | 29,919 | 25,337 |
| Failed | 1.31% (393) | 2.10% (534) |
| Pool `TimeoutError`s (500s) in server log | 435 | 607 |
| Client timeouts at 60 s | 25 | 73 |
| p95 | 265 ms | 144 ms |
| p99 | 31.5 s | 38.9 s |
| Jam at 200 users | yes | **yes, same shape** |
| `/health` after the test | not answering | not answering for ~10 s, then 200 |

Timeline from `monitor.csv`:

| Time | Users | CPU | Connections | |
|---|---|---:|---:|---|
| 07:38–07:42 | 0 → 100 | 11–82% | 2–5 | Fine |
| 07:43:05 | ~180 | 100% | 6 | One core busy |
| 07:43:38 → end | 200, then down | **1–47%, mostly under 5%** | 15, **all idle in transaction** | Jammed |

So with `db.close()` off the threadpool, the 15 connections were still held without being used while
every thread waited. Something else holds a connection across a wait for a thread.

## New hypothesis: a request holds its connection while waiting for its next thread

FastAPI runs each **sync dependency and the sync route as separate steps**, and each step asks the
40-thread pool for a thread again. For the shop routes:

1. `get_db` (now on the event loop): creates the session, no connection yet.
2. `get_current_user` or `get_optional_current_user` (sync, **on a thread**): runs
   `SELECT ... FROM users`. The session borrows a connection and keeps it, transaction open.
   The thread is released.
3. The route itself (sync): **needs a thread again.**

Under overload, all 40 threads are busy with step 2 of other requests, waiting for a connection. The 15
connections are held by requests stuck between step 2 and step 3, waiting for a thread. Nobody can move
until a pool timeout fails someone. That fits everything seen: connections *idle in transaction* (the
users query done, nothing running), CPU near zero, and it happens whatever `get_db` does.

Routes affected: every route that loads the user as a separate dependency. In the shop test that is cart
(4 routes) and wishlist (3), which always send a token, and the product list and product page, which load
the user when a logged-in shopper sends a token. That is about 30% of traffic, enough to fill 15
connections at 200 users.

The baseline jam was probably both effects together. Async `get_db` removed one, and this one remained.
Run A on 2026-12-10 showed idle-in-transaction connections whose last query was `SELECT users...` next
to product and review queries, which fits.

**Not confirmed yet.** To check, record the last query of each idle-in-transaction connection during the
jam: if this is right, most will be `SELECT users ...`.

## What would fix it

Thread and pool sizes can't guarantee it away: a request holding a connection can always end up waiting
for a thread. The fix is to **never hold a connection between steps**:

- **Get the user id and role from the token**, as the assistant now does, and let the route load the user
  inside its own step if it needs the row. Product routes only need the role (admins see stock), which the
  token already carries. Cart and wishlist mostly need the id.
- Or end the transaction right after loading the user (commit and detach the object), so the connection
  goes back to the pool before the route waits for its thread. More fragile: routes that edit the user
  would need care.

## Other observations

- p95 improved (265 → 144 ms) but this run handled fewer requests, because the jam started earlier
  (~07:43:30, around 180–200 users) and ran longer. Not comparable as a speed result.
- The API recovered within about 15 s after the load stopped, faster than the baseline.
- Async `get_db` caused no errors and is safe to keep: it removes one way to jam, just not the main one.

## Files

| File | What |
|---|---|
| `smoke-*`, `stress-*` | k6 output and summaries, with p99 |
| `monitor.csv` | port 3000's CPU and its own Postgres connections every 2 s |
| `server.log` | API log for this run (607 pool timeouts) |
