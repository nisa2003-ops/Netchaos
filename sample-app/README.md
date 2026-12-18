# NetChaos Sample Distributed Application

A small two-service distributed application built specifically as an isolated target for testing NetChaos network chaos experiments.

## Architecture

- **`api-service`** (`sample-backend-api`, port `8081`): FastAPI backend API service that accepts client requests, calls `downstream-service` over HTTP with configurable timeouts and retries, propagates `X-Request-ID` correlation headers, emits structured JSON logs, and exposes Prometheus metrics.
- **`downstream-service`** (`sample-downstream-service`, port `8082`): Separate FastAPI inventory & fulfillment service running in its own container on the isolated `netchaos-sample-net` Docker bridge network.

### Endpoints

#### Backend API (`http://localhost:8081`)

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/health` | Liveness check (`200 OK`) |
| `GET` | `/ready` | Readiness check verifying runtime and `downstream-service` readiness (`200` or `503`) |
| `GET` | `/metrics` | Prometheus-compatible metrics (latency histograms, request counts, error counts, downstream retries & timeouts) |
| `GET` | `/api/v1/orders/{item_id}` | Calls downstream `GET /api/v1/inventory/{item_id}` and returns an order preview |
| `POST` | `/api/v1/orders` | Calls downstream `POST /api/v1/fulfill` to create and reserve an order |

#### Downstream Service (`http://localhost:8082`)

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/health` | Liveness check (`200 OK`) |
| `GET` | `/ready` | Readiness check (`200 OK`) |
| `GET` | `/metrics` | Prometheus-compatible metrics |
| `GET` | `/api/v1/inventory/{item_id}` | Returns item inventory data (`item-1`, `item-2`, `item-3`, or synthetic items; `missing`/`unknown` returns `404`) |
| `POST` | `/api/v1/fulfill` | Reserves inventory for an order |

---

## Configuration

### Backend API Environment Variables (`API_*`)

| Variable | Default | Description |
| --- | --- | --- |
| `API_DOWNSTREAM_BASE_URL` | `http://downstream-service:8082` | Base URL of the downstream service |
| `API_DOWNSTREAM_TIMEOUT_SECONDS` | `1.5` | Per-attempt downstream request timeout (seconds) |
| `API_DOWNSTREAM_CONNECT_TIMEOUT_SECONDS` | `0.5` | Downstream TCP connect timeout (seconds) |
| `API_DOWNSTREAM_READINESS_TIMEOUT_SECONDS` | `1.0` | Timeout used by `/ready` probe (seconds) |
| `API_DOWNSTREAM_MAX_RETRIES` | `2` | Maximum number of retries after the initial attempt (`total = 1 + max_retries`) |
| `API_DOWNSTREAM_RETRY_BACKOFF_SECONDS` | `0.1` | Base exponential backoff delay before retries (seconds) |
| `API_DOWNSTREAM_RETRY_MAX_BACKOFF_SECONDS` | `1.0` | Maximum backoff cap between retries (seconds) |
| `API_DOWNSTREAM_RETRY_STATUS_CODES` | `500,502,503,504` | Comma-separated HTTP status codes eligible for retry |
| `API_LOG_LEVEL` | `INFO` | Logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `API_LOG_FORMAT` | `json` | Log format (`json` or `text`) |

### Downstream Service Environment Variables (`DOWNSTREAM_*`)

| Variable | Default | Description |
| --- | --- | --- |
| `DOWNSTREAM_PROCESSING_DELAY_MS` | `10` | Baseline simulated processing time per request (ms) |
| `DOWNSTREAM_LOG_LEVEL` | `INFO` | Logging level |
| `DOWNSTREAM_LOG_FORMAT` | `json` | Log format (`json` or `text`) |

---

## Operations Guide

Run all commands from the repository root (`d:\NetChaos` or `/path/to/NetChaos`).

### 1. Starting the Application

Build and start the isolated sample services in the background:

```bash
docker compose -f infrastructure/docker/docker-compose.sample-app.yml up -d --build
```

*(Optional)* Include a Prometheus container preconfigured to scrape both services on `http://localhost:9091`:

```bash
docker compose -f infrastructure/docker/docker-compose.sample-app.yml --profile monitoring up -d --build
```

### 2. Checking Service Health

Check container status and Docker health checks:

```bash
docker compose -f infrastructure/docker/docker-compose.sample-app.yml ps
```

Verify liveness, readiness, and downstream calls directly:

```bash
curl -s http://localhost:8081/health
curl -s http://localhost:8081/ready
curl -s http://localhost:8082/health
curl -s http://localhost:8082/ready
curl -s http://localhost:8081/api/v1/orders/item-1
```

Inspect Prometheus metrics and structured JSON logs:

```bash
curl -s http://localhost:8081/metrics
curl -s http://localhost:8082/metrics
docker compose -f infrastructure/docker/docker-compose.sample-app.yml logs -n 20 api-service
```

### 3. Generating Traffic with k6

Run the baseline k6 load test against the backend API:

```bash
k6 run experiments/load/sample-app-load.js
```

Customize virtual users, duration, or target URL:

```bash
k6 run -e BASE_URL=http://localhost:8081 -e VUS=10 -e DURATION=30s experiments/load/sample-app-load.js
```

After traffic runs, inspect updated request counts, latency histograms, and error counters at `http://localhost:8081/metrics` and `http://localhost:8082/metrics`.

### 4. Stopping the Application

Stop and remove the containers and isolated bridge network:

```bash
docker compose -f infrastructure/docker/docker-compose.sample-app.yml --profile monitoring down
```

*(Or without `--profile monitoring` if you started only the application services:)*

```bash
docker compose -f infrastructure/docker/docker-compose.sample-app.yml down
```
