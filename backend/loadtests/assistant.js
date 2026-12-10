// Load test for the shop assistant (POST /assistant/messages).
//
// Run it against the mock LLM (loadtests/mock_llm.py), not the real one: every
// message is two paid model calls. setup() checks that the API really talks to
// the mock and refuses anything bigger than smoke otherwise.
//
//   python loadtests/mock_llm.py
//   ASSISTANT_LLM_BASE_URL=http://127.0.0.1:8099/v1 uvicorn app.main:app --port 3000
//   k6 run loadtests/assistant.js                    # smoke (default)
//   k6 run -e PROFILE=load loadtests/assistant.js
//   k6 run -e PROFILE=stress loadtests/assistant.js
//
// See loadtests/README.md.

import http from "k6/http";
import { check, fail, sleep } from "k6";

const BASE_URL = (__ENV.BASE_URL || "http://127.0.0.1:3000").replace(/\/$/, "");
const MOCK_URL = (__ENV.MOCK_URL || "http://127.0.0.1:8099").replace(/\/$/, "");
const PROFILE = __ENV.PROFILE || "smoke";
// Spends real money and quota on the real LLM. Only for a deliberate smoke run.
const ALLOW_REAL_LLM = __ENV.ALLOW_REAL_LLM === "1";
const PASSWORD = __ENV.LOADTEST_PASSWORD || "LoadTest-Passw0rd!";

const PROFILES = {
  smoke: { vus: 1, duration: "30s" },
  // A busy hour: some shoppers chatting at the same time.
  load: {
    stages: [
      { duration: "1m", target: 10 },
      { duration: "3m", target: 10 },
      { duration: "30s", target: 0 },
    ],
  },
  // Steps past the DB pool (15 connections by default) to find the limit. 7 minutes.
  stress: {
    stages: [
      { duration: "1m", target: 10 },
      { duration: "1m", target: 10 },
      { duration: "1m", target: 25 },
      { duration: "1m", target: 25 },
      { duration: "1m", target: 50 },
      { duration: "1m30s", target: 50 },
      { duration: "30s", target: 0 },
    ],
  },
};

if (!PROFILES[PROFILE]) {
  throw new Error(`Unknown PROFILE "${PROFILE}"; use one of ${Object.keys(PROFILES).join(", ")}`);
}

// The assistant allows 30 messages a minute per IP. Each VU stays under that
// (one message every 4-10 s), but they all share one IP, so above ~3 VUs the
// limit trips. Against a local API, give each VU its own loopback address
// (Linux routes all of 127.0.0.0/8 to lo) with k6's --local-ips flag; k6 v2
// does not accept it in these options:
//
//   k6 run --local-ips=127.0.0.2-127.0.0.254 -e PROFILE=load loadtests/assistant.js
//
// 429s show up as failed requests and as "assistant 200" check failures.

const MSG = "POST /assistant/messages";

export const options = {
  ...PROFILES[PROFILE],
  thresholds: {
    http_req_failed: ["rate<0.01"],
    // Two model calls (MOCK_LATENCY_MS each, 1 s by default) plus the tool
    // call and our own overhead. Raise it if you raise the mock's latency.
    [`http_req_duration{name:${MSG}}`]: ["p(95)<4000", "p(99)<8000"],
    checks: ["rate>0.99"],
  },
  setupTimeout: "2m",
};

const QUESTIONS = [
  "Do you have a jacket?",
  "Show me some rings",
  "I need a new bag for work",
  "Any shirts under 50?",
  "What drives do you sell?",
  "Show me something nice",
  "Do you have watches?",
];

function jsonParams(token, name, extra = {}) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  // A queued request can wait 30 s for a DB connection twice (the message and
  // its tool call): give it longer than k6's default 60 s before cutting off.
  return { headers, tags: { name }, timeout: "90s", ...extra };
}

function pick(list) {
  return list[Math.floor(Math.random() * list.length)];
}

function postWaitingForRateLimit(path, body, name, ...expected) {
  const params = jsonParams(null, name, { responseCallback: http.expectedStatuses(...expected, 429) });
  for (let attempt = 1; attempt <= 6; attempt++) {
    const res = http.post(`${BASE_URL}${path}`, JSON.stringify(body), params);
    if (res.status !== 429) return res;
    const wait = Number(res.headers["Retry-After"]) || 10;
    console.log(`${name} rate-limited, waiting ${wait}s (attempt ${attempt})`);
    sleep(wait);
  }
  fail(`${name} still rate-limited after 6 attempts`);
}

function loginOrRegister(email, name) {
  const login = postWaitingForRateLimit("/auth/login", { email, password: PASSWORD }, "POST /auth/login", 200, 401);
  if (login.status === 200) return login.json("token");
  const register = postWaitingForRateLimit(
    "/auth/register",
    { name, email, password: PASSWORD, confirm_password: PASSWORD },
    "POST /auth/register",
    200,
  );
  if (register.status !== 200) {
    fail(`Could not log in or register ${email}: ${login.status} / ${register.status} ${register.body}`);
  }
  return register.json("token");
}

function mockStats() {
  const res = http.get(`${MOCK_URL}/stats`, { tags: { name: "mock stats" }, responseCallback: http.expectedStatuses(200, 0) });
  return res.status === 200 ? res.json() : null;
}

// ---------------------------------------------------------------- setup

export function setup() {
  const health = http.get(`${BASE_URL}/health`);
  if (health.status !== 200) fail(`API not reachable at ${BASE_URL} (status ${health.status})`);

  // The probe uses its own account, so it doesn't add to any VU's session.
  const probeToken = loginOrRegister("loadtest+1@example.com", "Load Test 1");

  // Send one message and see whether the mock counted it. This is the only
  // way to know the API isn't calling the real (paid) LLM.
  const before = mockStats();
  const probe = http.post(`${BASE_URL}/assistant/messages`, JSON.stringify({ message: "Do you have a jacket?" }),
    jsonParams(probeToken, "setup probe"));
  const after = mockStats();
  const usesMock = before && after && after.calls > before.calls;

  if (probe.status !== 200) fail(`Probe message failed: ${probe.status} ${probe.body}`);
  if (!usesMock) {
    const why = before ? "the API did not call it" : `it is not running at ${MOCK_URL}`;
    if (PROFILE !== "smoke" || !ALLOW_REAL_LLM) {
      fail(`Not using the mock LLM (${why}). Start loadtests/mock_llm.py and the API with ` +
        `ASSISTANT_LLM_BASE_URL=${MOCK_URL}/v1. To smoke-test the real LLM on purpose: ` +
        `-e ALLOW_REAL_LLM=1 (smoke only).`);
    }
    console.warn(`Using the REAL LLM (${why}): this run costs money.`);
  } else {
    console.log(`Mock LLM: ${after.latency_ms} ms per call, ${after.tool_rounds} tool round(s) per message`);
  }

  return { mockBefore: after };
}

// ---------------------------------------------------------------- journey

// The API keeps one agent session per user. If VUs shared accounts, several
// would write to the same session at once and the run would measure ADK's
// write conflicts, not the API. So each VU logs in with its own account
// (loadtest-chat+<VU>@example.com, registered on first use) and its session
// only ever gets one message at a time. With --local-ips each VU also has its
// own IP, so these logins stay under the 10/minute per-IP limit.
let vuToken = null;

export default function (data) {
  if (!vuToken) vuToken = loginOrRegister(`loadtest-chat+${__VU}@example.com`, `Load Test Chat ${__VU}`);
  const res = http.post(`${BASE_URL}/assistant/messages`, JSON.stringify({ message: pick(QUESTIONS) }),
    jsonParams(vuToken, MSG));

  check(res, {
    "assistant 200": (r) => r.status === 200,
    "assistant has reply": (r) => {
      try {
        const reply = r.json("reply");
        return typeof reply === "string" && reply.length > 0;
      } catch (e) {
        return false;
      }
    },
  });
  if (res.status !== 200 && res.status !== 0) {
    console.warn(`${MSG} -> ${res.status} after ${Math.round(res.timings.duration)} ms: ${String(res.body).slice(0, 200)}`);
  }

  // Reading the answer and typing the next question. Also keeps each VU
  // well under the 30 messages/minute limit.
  sleep(4 + Math.random() * 6);
}

export function teardown(data) {
  const stats = mockStats();
  if (!stats || !data.mockBefore) return;
  console.log(
    `Mock LLM during the run: ${stats.calls - data.mockBefore.calls} calls, ` +
      `peak ${stats.peak_in_flight} in flight at once (since the mock started or was reset)`,
  );
}
