# Load tests (k6)

`shop.js` simulates real traffic against the API:

- **Browsers (70%)**, anonymous: categories, product list (random sort and
  category filter), search, a product page and its reviews.
- **Shoppers (30%)**, logged in: product list and page, add to wishlist, add to
  cart, view the cart, change the quantity, then remove both again.

Each virtual user pauses 1–3 s between steps, like a person clicking around.

## Run

The API must be running and the catalog seeded. Install k6:
<https://grafana.com/docs/k6/latest/set-up/install-k6/>.

```bash
k6 run loadtests/shop.js                   # smoke: 1 user, 30 s. Run this first
k6 run -e PROFILE=load loadtests/shop.js   # 30 users for ~4.5 min: normal traffic
k6 run -e PROFILE=stress loadtests/shop.js # up to 200 users, ~7 min: find the limit
```

| Variable | Default | |
|---|---|---|
| `BASE_URL` | `http://127.0.0.1:3000` | API address |
| `PROFILE` | `smoke` | `smoke`, `load` or `stress` |
| `USERS` | `5` | test accounts shared by the virtual users (keep ≤ 8) |
| `SHOPPER_RATIO` | `0.3` | share of iterations that log in and shop |

## Assistant (`assistant.js`)

Sends shopper questions to `POST /assistant/messages`. Run it against the mock
LLM, never the real one: setup refuses anything bigger than smoke otherwise.

```bash
python loadtests/mock_llm.py                    # 1. mock LLM on port 8099
ASSISTANT_LLM_BASE_URL=http://127.0.0.1:8099/v1 \
  uvicorn app.main:app --port 3001              # 2. API that calls the mock

# 3. one loopback IP per user, so the per-IP rate limits don't trip
k6 run -e BASE_URL=http://127.0.0.1:3001 loadtests/assistant.js                   # smoke
k6 run --local-ips=127.0.0.2-127.0.0.254 -e BASE_URL=http://127.0.0.1:3001 \
  -e PROFILE=stress loadtests/assistant.js                                        # up to 50 users, ~7 min
```

Each virtual user logs in with its own account (`loadtest-chat+N@example.com`,
registered on first run).

| Variable | Default | |
|---|---|---|
| `BASE_URL` | `http://127.0.0.1:3000` | API address |
| `MOCK_URL` | `http://127.0.0.1:8099` | mock LLM, to check the API uses it |
| `PROFILE` | `smoke` | `smoke`, `load` or `stress` |
| `MOCK_LATENCY_MS` | `1000` | mock's delay per LLM call (set when starting `mock_llm.py`) |