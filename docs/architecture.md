# NetChaos Architecture & Repository Structure

NetChaos is organized as a clean, maintainable monorepo built around a **modular monolith** backend so it remains straightforward to develop, test, and deploy within a limited timeline while maintaining strict separation of concerns.

## Top-Level Directories

| Directory | Responsibility |
| --- | --- |
| `backend/` | FastAPI modular monolith handling API endpoints, experiment orchestration, metrics ingestion, ML integration, database persistence, and report generation. |
| `frontend/` | React + TypeScript + Vite single-page application providing the dashboard, experiment management, history views, and reports UI. |
| `infrastructure/` | Environment setup and deployment manifests separated into Docker and Kubernetes resources. |
| `experiments/` | Reusable chaos experiment definitions (Pumba/NetEm for Docker, Chaos Mesh manifests for Kubernetes) and k6 load-testing scripts. |
| `monitoring/` | Observability stack configuration for Prometheus scraping/rules and Grafana provisioning/dashboards. |
| `ml/` | Scikit-learn pipeline modules for dataset preparation, feature engineering, anomaly detection, classification, evaluation, and model persistence. |
| `tests/` | Automated test suites partitioned across backend, frontend, ML, and cross-component integration tests. |
| `docs/` | Architecture notes, design decisions, and operational documentation. |
| `.github/` | GitHub Actions CI/CD workflows and repository automation. |

---

## Backend (`backend/app/`)

The backend follows a layered modular monolith design:

- **`api/routes/`**: FastAPI route handlers grouped by domain (experiments, targets, metrics, reports, health).
- **`core/`**: Application configuration, environment settings, logging, and shared constants.
- **`db/`**: PostgreSQL connection management, session lifecycle, and database setup.
- **`models/`**: ORM / persistence models representing experiments, runs, metrics snapshots, and reports.
- **`schemas/`**: Pydantic request and response schemas for API validation and serialization.
- **`services/`**: Core business logic coordinating API requests, persistence, ML inference, and orchestration.
- **`adapters/`**: Execution-environment abstraction layer:
  - `base.py`: Common interface defining how chaos experiments are validated, injected, monitored, and rolled back regardless of runtime.
  - `docker.py`: Docker-specific adapter using Docker SDK, Pumba, and Linux `tc`/NetEm.
  - `kubernetes.py`: Kubernetes-specific adapter using the Kubernetes API and Chaos Mesh CRDs.
- **`lifecycle/`**: Experiment state machine and lifecycle management (scheduling, pre-flight checks, execution windows, abort/rollback, completion).
- **`metrics/`**: Collection and aggregation of performance and system metrics from Prometheus and load test outputs.
- **`reports/`**: Generation of structured experiment summaries and downloadable reports combining metrics, timeline events, and ML findings.

---

## Frontend (`frontend/src/`)

- **`pages/`**: Top-level route views organized by feature:
  - `dashboard/`: System overview, active experiments, and live health metrics.
  - `experiments/`: Creation, configuration, and execution control for chaos experiments.
  - `history/`: Searchable archive of past experiment runs and outcomes.
  - `reports/`: Experiment report viewer and export controls.
- **`components/`**: Reusable UI building blocks shared across pages (layouts, tables, charts, status badges, forms).
- **`api/`**: Typed HTTP client functions communicating with the FastAPI backend.
- **`hooks/`**: Custom React hooks for data fetching, polling, and shared UI state.
- **`types/`**: Shared TypeScript interfaces and domain types matching backend schemas.

---

## Machine Learning (`ml/`)

- **`dataset/`**: Dataset generation and preparation from historical experiment metrics and labels.
- **`features/`**: Feature extraction and transformation (latency percentiles, error rates, jitter, resource deltas).
- **`anomaly/`**: Scikit-learn anomaly detection models to flag unexpected service degradation.
- **`classification/`**: Experiment outcome and fault-impact classification models.
- **`evaluation/`**: Model validation, cross-validation, and metric reporting utilities.
- **`persistence/`**: Serialization and loading helpers for trained models.
- **`artifacts/`**: Storage directory for serialized model binaries and metadata.

---

## Infrastructure, Experiments, Monitoring, and Tests

- **`infrastructure/`**
  - `docker/`: Dockerfiles, Docker Compose definitions for local WSL2 development, PostgreSQL, and sample target services.
  - `kubernetes/`: Kubernetes manifests, namespaces, target workloads, and Chaos Mesh installation/RBAC resources.
- **`experiments/`**
  - `docker/`: Declarative definitions/presets for Pumba and `tc`/NetEm network impairments.
  - `kubernetes/`: Chaos Mesh YAML templates (e.g., `NetworkChaos` for delay, loss, corruption, and partition).
  - `load/`: k6 scripts to generate controlled baseline and chaos-period traffic.
- **`monitoring/`**
  - `prometheus/`: Prometheus scrape configurations and alert/recording rules.
  - `grafana/provisioning/` & `grafana/dashboards/`: Data source provisioning and JSON dashboards for experiment telemetry.
- **`tests/`**
  - `backend/`: Unit and API tests for FastAPI services, adapters, and lifecycle logic.
  - `frontend/`: Component and UI unit tests.
  - `ml/`: Data pipeline and model behavior tests.
  - `integration/`: End-to-end verification tests across backend, database, and chaos targets.
- **`.github/workflows/`**: CI/CD pipelines for linting, testing, and container/build verification.
