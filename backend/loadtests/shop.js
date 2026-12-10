// Load test for the shop API: anonymous browsing plus logged-in shoppers.
//
//   k6 run loadtests/shop.js                      # smoke (default)
//   k6 run -e PROFILE=load loadtests/shop.js
//   k6 run -e PROFILE=stress loadtests/shop.js
//   k6 run -e BASE_URL=http://127.0.0.1:3000 -e USERS=5 loadtests/shop.js
//
// See loadtests/README.md before running anything bigger than smoke.

import http from "k6/http";
import { check, fail, group, sleep } from "k6";

const BASE_URL = (__ENV.BASE_URL || "http://127.0.0.1:3000").replace(/\/$/, "");
const PROFILE = __ENV.PROFILE || "smoke";
// Login and register are limited to 10/minute per IP, and every virtual user
// shares one IP. So a few users log in once in setup() and the virtual users
// share their tokens. Keep this at 8 or fewer.
const USERS = Number(__ENV.USERS || 5);
const PASSWORD = __ENV.LOADTEST_PASSWORD || "LoadTest-Passw0rd!";
// Share of iterations that act as a logged-in shopper; the rest only browse.
const SHOPPER_RATIO = Number(__ENV.SHOPPER_RATIO || 0.3);

const PROFILES = {
  // Does everything work at all? Run this first, after every change.
  smoke: { vus: 1, duration: "30s" },
  // Normal expected traffic: is it fast enough?
  load: {
    stages: [
      { duration: "1m", target: 30 },
      { duration: "3m", target: 30 },
      { duration: "30s", target: 0 },
    ],
  },
  // Beyond normal: where does it start to break? 7 minutes.
  stress: {
    stages: [
      { duration: "1m", target: 50 },
      { duration: "1m", target: 50 },
      { duration: "1m", target: 100 },
      { duration: "1m", target: 100 },
      { duration: "1m", target: 200 },
      { duration: "1m30s", target: 200 },
      { duration: "30s", target: 0 },
    ],
  },
};

if (!PROFILES[PROFILE]) {
  throw new Error(`Unknown PROFILE "${PROFILE}"; use one of ${Object.keys(PROFILES).join(", ")}`);
}

export const options = {
  ...PROFILES[PROFILE],
  // The run fails (non-zero exit) if any of these is broken.
  thresholds: {
    http_req_failed: ["rate<0.01"], // under 1% of requests fail
    http_req_duration: ["p(95)<500", "p(99)<1500"], // ms, all requests
    "http_req_duration{name:GET /products}": ["p(95)<400"],
    "http_req_duration{name:GET /products/slug/:slug}": ["p(95)<300"],
    "http_req_duration{name:POST /cart/items}": ["p(95)<500"],
    checks: ["rate>0.99"],
  },
  // setup() logs users in one by one; give it room.
  setupTimeout: "2m",
};

// ---------------------------------------------------------------- helpers

function jsonParams(token, name) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  // The name tag groups URLs with IDs in them (one metric per endpoint, not
  // one per product) and is what the thresholds above select on.
  return { headers, tags: { name } };
}

function pick(list) {
  return list[Math.floor(Math.random() * list.length)];
}

function thinkTime() {
  // Real people pause between clicks; without this, 30 VUs act like thousands.
  sleep(1 + Math.random() * 2);
}

// POST that waits out the auth rate limit (10/minute per IP) instead of
// failing, so back-to-back runs work. 429 and the given statuses are
// expected here, so they don't count as failed requests.
function postWaitingForRateLimit(path, body, name, ...expected) {
  const params = { ...jsonParams(null, name), responseCallback: http.expectedStatuses(...expected, 429) };
  for (let attempt = 1; attempt <= 6; attempt++) {
    const res = http.post(`${BASE_URL}${path}`, JSON.stringify(body), params);
    if (res.status !== 429) return res;
    const wait = Number(res.headers["Retry-After"]) || 10;
    console.log(`${name} rate-limited, waiting ${wait}s (attempt ${attempt})`);
    sleep(wait);
  }
  fail(`${name} still rate-limited after 6 attempts`);
}

function loginOrRegister(i) {
  const email = `loadtest+${i}@example.com`;
  // 401 just means the user doesn't exist yet (first run): not a failure.
  const login = postWaitingForRateLimit("/auth/login", { email, password: PASSWORD }, "POST /auth/login", 200, 401);
  if (login.status === 200) return login.json("token");

  const register = postWaitingForRateLimit(
    "/auth/register",
    { name: `Load Test ${i}`, email, password: PASSWORD, confirm_password: PASSWORD },
    "POST /auth/register",
    200,
  );
  if (register.status !== 200) {
    fail(`Could not log in or register ${email}: ${login.status} / ${register.status} ${register.body}`);
  }
  return register.json("token");
}

// ---------------------------------------------------------------- setup

export function setup() {
  const health = http.get(`${BASE_URL}/health`);
  if (health.status !== 200) fail(`API not reachable at ${BASE_URL} (status ${health.status})`);

  const categories = http.get(`${BASE_URL}/products/categories`).json().map((c) => c.slug);
  const products = http
    .get(`${BASE_URL}/products?limit=100`)
    .json("items")
    .map((p) => ({ id: p.id, slug: p.slug }));
  if (products.length === 0) fail("No products: seed the catalog first");

  const tokens = [];
  for (let i = 1; i <= USERS; i++) tokens.push(loginOrRegister(i));

  return { categories, products, tokens };
}

// ---------------------------------------------------------------- journeys

function browse(data) {
  group("browse", () => {
    const params = (name) => jsonParams(null, name);

    let res = http.get(`${BASE_URL}/products/categories`, params("GET /products/categories"));
    check(res, { "categories 200": (r) => r.status === 200 });

    const query = Math.random() < 0.5 ? `&category_slug=${pick(data.categories)}` : "";
    const sort = pick(["id", "price_asc", "price_desc", "name"]);
    res = http.get(`${BASE_URL}/products?limit=24&sort=${sort}${query}`, params("GET /products"));
    check(res, { "product list 200": (r) => r.status === 200 });
    thinkTime();

    if (Math.random() < 0.3) {
      res = http.get(`${BASE_URL}/products?limit=24&q=${pick(["shirt", "ring", "bag", "drive", "jacket"])}`,
        params("GET /products"));
      check(res, { "search 200": (r) => r.status === 200 });
      thinkTime();
    }

    const product = pick(data.products);
    res = http.get(`${BASE_URL}/products/slug/${product.slug}`, params("GET /products/slug/:slug"));
    check(res, { "product detail 200": (r) => r.status === 200 });
    res = http.get(`${BASE_URL}/products/slug/${product.slug}/reviews?limit=10`,
      params("GET /products/slug/:slug/reviews"));
    check(res, { "reviews 200": (r) => r.status === 200 });
    thinkTime();
  });
}

function shop(data) {
  // VUs sharing a user must not touch the same cart line, or one deletes what
  // another is about to update. VUs on one user are __VU, __VU + USERS,
  // __VU + 2*USERS, ...; dividing by the user count gives each of them its own
  // product (until VUs exceed users × products, 500 with the defaults).
  const users = data.tokens.length;
  const token = data.tokens[__VU % users];
  const product = data.products[Math.floor((__VU - 1) / users) % data.products.length];
  const params = (name) => jsonParams(token, name);

  group("shop", () => {
    let res = http.get(`${BASE_URL}/products?limit=24`, params("GET /products"));
    check(res, { "product list 200": (r) => r.status === 200 });
    res = http.get(`${BASE_URL}/products/slug/${product.slug}`, params("GET /products/slug/:slug"));
    check(res, { "product detail 200": (r) => r.status === 200 });
    thinkTime();

    res = http.put(`${BASE_URL}/wishlist/${product.id}`, null, params("PUT /wishlist/:id"));
    check(res, { "wishlist add 2xx": (r) => r.status >= 200 && r.status < 300 });

    res = http.post(`${BASE_URL}/cart/items`, JSON.stringify({ product_id: product.id, quantity: 1 }),
      params("POST /cart/items"));
    check(res, { "cart add 2xx": (r) => r.status >= 200 && r.status < 300 });
    thinkTime();

    res = http.get(`${BASE_URL}/cart`, params("GET /cart"));
    check(res, { "cart 200": (r) => r.status === 200 });
    res = http.patch(`${BASE_URL}/cart/items/${product.id}`, JSON.stringify({ quantity: 2 }),
      params("PATCH /cart/items/:id"));
    check(res, { "cart update 2xx": (r) => r.status >= 200 && r.status < 300 });
    thinkTime();

    // Leave the user as we found them, so runs don't pile up cart lines.
    res = http.del(`${BASE_URL}/cart/items/${product.id}`, null, params("DELETE /cart/items/:id"));
    check(res, { "cart remove 2xx": (r) => r.status >= 200 && r.status < 300 });
    res = http.del(`${BASE_URL}/wishlist/${product.id}`, null, params("DELETE /wishlist/:id"));
    check(res, { "wishlist remove 2xx": (r) => r.status >= 200 && r.status < 300 });
  });
}

export default function (data) {
  if (Math.random() < SHOPPER_RATIO) shop(data);
  else browse(data);
}
