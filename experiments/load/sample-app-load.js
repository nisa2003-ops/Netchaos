import http from "k6/http";
import { check, sleep } from "k6";
import { Counter, Rate, Trend } from "k6/metrics";

const BASE_URL = (__ENV.BASE_URL || "http://localhost:8081").replace(/\/+$/, "");
const VUS = Number(__ENV.VUS || 5);
const DURATION = __ENV.DURATION || "15s";
const REQUEST_TIMEOUT = __ENV.REQUEST_TIMEOUT || "5s";
const SLEEP_SECONDS = Number(__ENV.SLEEP_SECONDS || 0.1);

const responseLatency = new Trend("sample_app_response_latency_ms", true);
const errorRate = new Rate("sample_app_error_rate");
const requestCount = new Counter("sample_app_requests_total");

const ITEM_IDS = ["item-1", "item-2", "item-3", "item-42", "item-99"];

export const options = {
  vus: VUS,
  duration: DURATION,
  thresholds: {
    http_req_failed: ["rate<0.05"],
    http_req_duration: ["p(95)<500"],
    sample_app_error_rate: ["rate<0.05"],
  },
};

export function setup() {
  const healthRes = http.get(`${BASE_URL}/health`, { timeout: REQUEST_TIMEOUT });
  check(healthRes, {
    "setup: /health returns 200": (r) => r.status === 200,
  });

  const readyRes = http.get(`${BASE_URL}/ready`, { timeout: REQUEST_TIMEOUT });
  check(readyRes, {
    "setup: /ready returns 200": (r) => r.status === 200,
  });

  if (healthRes.status !== 200 || readyRes.status !== 200) {
    throw new Error(
      `Sample application is not healthy/ready at ${BASE_URL} (health=${healthRes.status}, ready=${readyRes.status})`
    );
  }
}

export default function () {
  const itemId = ITEM_IDS[(__VU + __ITER) % ITEM_IDS.length];
  const requestId = `k6-${__VU}-${__ITER}-${Date.now()}`;
  const headers = {
    "Content-Type": "application/json",
    "X-Request-ID": requestId,
  };

  let res;
  if (__ITER % 10 < 7) {
    res = http.get(`${BASE_URL}/api/v1/orders/${itemId}`, {
      headers,
      timeout: REQUEST_TIMEOUT,
      tags: { endpoint: "get_order_preview" },
    });
    const ok = check(res, {
      "GET /api/v1/orders/{item_id} status is 200": (r) => r.status === 200,
      "GET response echoes X-Request-ID": (r) =>
        (r.headers["X-Request-Id"] || r.headers["X-Request-ID"]) === requestId,
    });
    errorRate.add(!ok);
  } else {
    const payload = JSON.stringify({
      item_id: itemId,
      quantity: ((__ITER % 4) + 1),
    });
    res = http.post(`${BASE_URL}/api/v1/orders`, payload, {
      headers,
      timeout: REQUEST_TIMEOUT,
      tags: { endpoint: "create_order" },
    });
    const ok = check(res, {
      "POST /api/v1/orders status is 201": (r) => r.status === 201,
      "POST response status is confirmed": (r) => {
        try {
          return r.json("status") === "confirmed";
        } catch (_) {
          return false;
        }
      },
    });
    errorRate.add(!ok);
  }

  requestCount.add(1);
  responseLatency.add(res.timings.duration);
  sleep(SLEEP_SECONDS);
}
