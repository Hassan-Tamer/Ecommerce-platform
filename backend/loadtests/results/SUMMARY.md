# Load test summary: all experiments

## Shop (`loadtests/shop.js`, stress up to 200 users)

| | A | Baseline | Async `get_db` | Pool 10 + 10 | **2 workers** |
|---|---|---|---|---|---|
| Folder | `2026-12-10-A-1worker-default-pool` | `2026-12-10-baseline-timeout10s/shop` | `2026-12-10-shop-async-get-db` | `2026-12-10-shop-async-get-db-pool-10-10` | `2026-12-10-shop-2-workers` |
| **What changed** | first run (defaults) | pool timeout 30 → 10 s, 7 min profile | `get_db` async | pool 5 + 10 → 10 + 10 | 1 → 2 workers |
| Workers | 1 | 1 | 1 | 1 | **2** |
| Pool per worker | 5 + 10 | 5 + 10 | 5 + 10 | **10 + 10** | 10 + 10 |
| Pool timeout | 30 s | **10 s** | 10 s | 10 s | 10 s |
| `get_db` | sync | sync | **async** | async | async |
| Stress profile | 10 min | **7 min** | 7 min | 7 min | 7 min |
| **Result** | ❌ | ❌ | ❌ | ✅ | ✅ |
| Requests | 31,618 | 29,919 | 25,337 | 46,137 | **48,169** |
| Req/s | 50.2 | 66.4 | 56.3 | 108.7 | **113.3** |
| Failed | 1.70% (537) | 1.31% (393) | 2.11% (534) | **0%** | **0%** |
| Pool timeouts (server) | – | 435 | 607 | **0** | **0** |
| Client timeouts at 60 s | 501 | 25 | 73 | **0** | **0** |
| median | 13 ms | 18 ms | 15 ms | 20 ms | **11 ms** |
| p95 | 195 ms | 265 ms | 144 ms | 234 ms | **44 ms** |
| p99 | 60 s | 31.51 s | 38.88 s | 379 ms | **151 ms** |
| Max | 60 s | 60 s | 60 s | 1.05 s | **463 ms** |
| p95 `GET /products` | 195 ms | 264 ms | 140 ms | 245 ms | **42 ms** |
| p95 `GET /products/slug/:slug` | 141 ms | 197 ms | 109 ms | 190 ms | **27 ms** |
| p95 `POST /cart/items` | 210 ms | 333 ms | 194 ms | 298 ms | **68 ms** |
| Peak CPU | 107%¹ | 111% | 105% | 110% | 174% (of 200%) |
| Peak Postgres connections | 15 | 15 | 15 | 20 | 21 (of 40) |

## Assistant (`loadtests/assistant.js`, stress up to 50 users, mock LLM ~1 s per call)

| | Baseline | **User id from the JWT** |
|---|---|---|
| Folder | `2026-12-10-baseline-timeout10s/assistant` | `2026-12-10-assistant-jwt-user-id` |
| **What changed** | Postgres agent sessions, one account per VU, pool timeout 10 s | route reads the user id from the token, no database query |
| Workers | 1 | 1 |
| Pool | 5 + 10 (+ ADK's own pool) | 5 + 10 (+ ADK's own pool) |
| **Result** | ❌ | ✅ |
| Messages answered | 894 | **1,179** |
| Failed | 8.2% (80 × 500) | **0%** |
| Pool timeouts (server) | 161 | **0** |
| median (`POST /assistant/messages`) | 2.28 s | 2.33 s |
| p95 | 19.9 s | **2.85 s** |
| p99 | 21.8 s | **3.09 s** |
| Max | 22.7 s | 3.75 s |
| LLM calls in flight at once (mock) | 15, the pool size | **20** |
| Peak Postgres connections (app + ADK) | 20 | 13 |
| App connections idle in transaction | 15, held for minutes | ≤ 5, momentary |
| Peak CPU | 86% | 91% |