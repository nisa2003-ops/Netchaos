# NetChaos

**NetChaos** is a Network Chaos Engineering Platform designed to execute controlled network failure experiments against applications running in Docker and Kubernetes environments, collect performance metrics, analyse experiment results using machine learning, and generate experiment reports.

## Key Capabilities

- **Controlled Network Fault Injection**: Introduce latency, packet loss, jitter, bandwidth throttling, and network partitions across Docker (via Docker SDK, Pumba, and Linux `tc`/NetEm) and Kubernetes (via Kubernetes API and Chaos Mesh).
- **Automated Load & Metrics Collection**: Pair chaos experiments with k6 load generation and Prometheus/Grafana observability.
- **ML-Assisted Analysis**: Detect anomalies and classify experiment impacts from collected telemetry using Scikit-learn.
- **Experiment Lifecycle & Reporting**: Track experiment execution states in PostgreSQL and generate structured experiment reports through a unified web interface.

## Technology Stack

- **Frontend**: React, TypeScript, Vite
- **Backend**: Python, FastAPI (modular monolith)
- **Database**: PostgreSQL
- **Docker Experimentation**: Docker SDK, Pumba, Linux `tc` / NetEm
- **Kubernetes Experimentation**: Kubernetes API, Chaos Mesh
- **Load Testing**: k6
- **Monitoring**: Prometheus, Grafana
- **Machine Learning**: Scikit-learn
- **CI/CD**: GitHub Actions
- **Development Environment**: Windows 11 with WSL2

## Repository Layout

See [docs/architecture.md](docs/architecture.md) for a detailed breakdown of every folder and module in this monorepo.
