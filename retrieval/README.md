# `retrieval/` — Hybrid Search & LLM Report Generation (Placeholder)

> **Status:** Not implemented yet (scaffold only).

## Planned Responsibilities
- **Hybrid Search:** Combine PostgreSQL `pgvector` semantic similarity (historical incidents/runbooks) with keyword/BM25 filtering and Loki/TimescaleDB evidence queries.
- **Evidence-Backed Report Generation:** Ground an LLM prompt with retrieved evidence snippets and ranked root causes to synthesize a structured `Report` matching [`docs/data-contracts.md`](../docs/data-contracts.md).
