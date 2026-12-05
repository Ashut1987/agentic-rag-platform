# Deployment

`compose.yaml` is a local, single-host deployment for development and controlled
POC use. It publishes only loopback ports and runs both containers as a non-root
user with a read-only root filesystem.

1. Copy `.env.example` to `.env` and set `PINECONE_API_KEY`.
2. Set `LOCAL_MODEL_BASE_URL` in `.env` to
   `http://host.docker.internal:11435/v1` when the model server runs on the host.
3. Put permitted documents in the ignored `data_source/` directory.
4. Run `docker compose -f deploy/compose.yaml up --build`.
5. Ingest with `docker compose -f deploy/compose.yaml run --rm api agentic-rag-ingest`.

The Compose file persists the active-corpus manifest and Hugging Face embedding
cache in named volumes. The model server and Pinecone remain external dependencies.
Do not use this Compose file as a production deployment template without adding
authentication, network restrictions, managed secrets, backups, monitoring, and
an explicit data-retention policy.

The release workflow publishes to GHCR but does not change package visibility.
Review the package's access settings after its first release; keep it private
unless public distribution is intentional. Protect `v*` tags so only authorized
release maintainers can publish images.

For a step-by-step build, verification, and stakeholder walkthrough, see the
[local POC demo runbook](../docs/runbooks/poc-demo.md).
