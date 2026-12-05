# `ml/ranking/` — Root-Cause Ranking (Placeholder)

> **Status:** Not implemented yet (scaffold only).

## Planned Responsibilities
- Build a service dependency graph from distributed traces (`checkout -> payment -> db-service`).
- Score and rank candidate root causes using anomaly timestamps, downstream error propagation, and deployment events.
- Output ranked `RootCause` objects matching [`docs/data-contracts.md`](../../docs/data-contracts.md).
- Incorporate engineer `feedback` (`correct` / `incorrect` / `uncertain`) to calibrate rankings over time.
