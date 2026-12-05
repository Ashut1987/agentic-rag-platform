# Initial threat model

## Assets

- Pinecone API credentials and indexed document content
- Local model endpoint and prompt/retrieval inputs
- Active-corpus manifest and versioned namespaces
- GHCR image, release tags, and GitHub Actions identity

## Trust boundaries and controls

- API requests are schema-validated and task types must be registered. Authentication
  and tenant isolation are not implemented; do not expose the API publicly.
- Local documents are read-only in Compose and excluded from the build context.
- Ingestion stages data separately and activates it only after vector-count
  validation. Old namespaces remain for rollback and require an explicit retention
  policy.
- Container runs as a non-root UID with a read-only root filesystem, dropped
  capabilities, no-new-privileges, and loopback-only host port bindings.
- CI uses read-only defaults, separate package-publish permissions, immutable
  action commit pins, CodeQL, Bandit, dependency auditing, and secret scanning.
- Release provenance and SBOM are produced with the OCI image. Protect version
  tags and review the published digest before deploying.

## Known gaps

Authentication/authorization, tenant-aware index isolation, durable task state,
shared transactional active-corpus state, approval workflows, tracing, production
retention/deletion, and cloud runtime network policies remain unimplemented.
Treat the current system as a controlled POC, not a production multi-tenant
service.
