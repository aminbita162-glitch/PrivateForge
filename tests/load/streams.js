// 20 users, each with one answer of 500 tokens at a time (Phase 17 D3), run by scripts/load.sh.
// k6 shares the network of the target, so nothing here talks to anybody else.
import http from "k6/http";
import { check, sleep } from "k6";
import { Rate, Trend } from "k6/metrics";

const target = JSON.parse(open("/state/target.json"));
const base = `http://127.0.0.1:${target.port}/api/v1`;
const host = `127.0.0.1:${target.port}`;
const SESSION = "__Host-sid";
const TURNS_PER_CONVERSATION = 5;
// About the length of one answer. The first questions are spread over it: with one common start
// all users would ask in the same moment for the whole run, and the test would measure bursts of
// 20 questions instead of 20 answers at a time.
const SPREAD_S = 10;

const failures = new Rate("pf_failures");
const overhead = new Trend("pf_overhead_ms");

export const options = {
  scenarios: {
    streams: {
      executor: "constant-vus",
      vus: target.users.length,
      duration: __ENV.PF_LOAD_DURATION,
      gracefulStop: "60s",
    },
  },
  thresholds: {
    pf_failures: ["rate<=0.001"],
    pf_overhead_ms: [`p(95)<=${__ENV.PF_LOAD_P95_MS}`],
  },
  summaryTrendStats: ["med", "p(95)", "p(99)", "max", "count"],
};

// Numbers in letters. Digits in a question can look like a card number to the redactor; then the
// masked questions of several users are equal, and the budget breaker takes them for a loop.
const words = (number) => [...String(number)].map((digit) => "abcdefghij"[digit]).join("");

let headers = null;
let conversation = null;
let turns = 0;
let reported = 0;

function call(path, body, extra) {
  const reply = http.post(`${base}${path}`, JSON.stringify(body), {
    headers: { ...headers, ...extra },
    timeout: "60s",
  });
  // A session gets a new token every 15 minutes. The cookie is Secure, so the jar of k6 would
  // not send it over the loopback connection.
  const renewed = Object.entries(reply.cookies).find(([name]) => name === SESSION);
  if (renewed) {
    const csrf = headers.Cookie.split("; ").filter((part) => !part.startsWith(`${SESSION}=`));
    headers.Cookie = [`${SESSION}=${renewed[1][0].value}`, ...csrf].join("; ");
  }
  return reply;
}

export default function () {
  if (headers === null) {
    sleep(((__VU - 1) * SPREAD_S) / target.users.length);
    headers = { ...target.users[__VU - 1], Host: host, "Content-Type": "application/json" };
  }
  if (conversation === null || turns >= TURNS_PER_CONVERSATION) {
    const created = call("/conversations", { title: "load" }, {});
    const made = check(created, { "conversation created": (r) => r.status === 201 });
    if (!made) {
      failures.add(true);
      return;
    }
    conversation = created.json("id");
    turns = 0;
  }
  turns += 1;
  const key = `load-${__VU}-${__ITER}-${Date.now()}`;
  const reply = call(
    `/conversations/${conversation}/messages`,
    { content: `question ${words(__ITER)} of user ${words(__VU)}, mail sara@example.org` },
    { "Idempotency-Key": key },
  );
  const complete = check(reply, {
    "answer complete": (r) =>
      r.status === 200 && r.body.includes('"status":"COMPLETED"') && r.body.includes("token499 "),
  });
  failures.add(!complete);
  if (!complete && reported < 3) {
    reported += 1;
    const end = reply.body ? reply.body.slice(-300) : reply.error;
    console.error(`user ${__VU} turn ${__ITER}: status ${reply.status}: ${end}`);
  }
  overhead.add(reply.timings.waiting);
}

export function handleSummary(data) {
  return { "/state/summary.json": JSON.stringify(data) };
}
