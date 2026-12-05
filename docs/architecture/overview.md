# Architecture overview

## Repository boundaries

```text
src/agentic_rag_platform/
  api.py                 HTTP transport and lifecycle
  ui.py                  Streamlit client
  domain/tasks.py        Versioned request and result contracts
  application/           Bounded task registry and orchestration
  retrieval/             LangGraph retrieval and answer-quality workflow
  ingestion/             Document parsing, chunking, and ingestion entry point
  storage/               Active-corpus manifest adapter
tests/
  unit/                  Fast deterministic tests with mocked external services
docs/
  architecture/          Current boundaries and operational design
  adr/                   Material architecture decisions
deploy/
  compose.yaml           Hardened local container deployment
```

The `src` layout prevents the checkout root from masking packaging/import errors.
HTTP, task contracts, orchestration, retrieval, ingestion, and storage have
separate ownership boundaries. Split modules further into ports/adapters when
more than one implementation exists; avoid empty abstraction layers in advance.

## Runtime flow

`api.py` validates a discriminated task request and dispatches only to a registered
workflow. Workflows compose bounded Python and LLM steps. The existing query
endpoint remains a compatibility client of the retrieval graph. One configured
local model endpoint is reused sequentially; workflows do not create an
unbounded number of agents or concurrently loaded models.

Pinecone access remains behind the retrieval/ingestion boundary. Ingestion writes
to a unique staging namespace, verifies the vector count, and atomically switches
the active namespace manifest. The local manifest is suitable for a single
instance or shared filesystem only; replace it with transactional shared state
before multi-replica deployment.

## Reliability and scale path

The synchronous task endpoint has bounded request timeouts. Before scaling long
tasks, introduce a durable task store and queue, idempotency keys, explicit
status/cancel APIs, checkpointed human approval, and task-level traces. Define
service ports and persistence contracts as those concrete requirements arrive.
Do not treat in-memory API state or the local active-corpus file as distributed
coordination.

## Quality and operations

Pull requests run a Python-version test matrix, lint/format checks, package build,
Bandit, dependency audit, secret scan, and CodeQL. Tagged releases build a
non-root container, attach SBOM/provenance metadata, publish to GHCR, and add a
build-provenance attestation. Cloud deployment remains environment-specific and
must use protected environments and short-lived identity rather than static
cloud keys. Use the protected `main` and short-lived work-branch flow described
in the [GitHub branching strategy](./branching-strategy.md).
