# ADR 0001: Package layout and container release boundary

- Status: Accepted
- Date: 2026-12-05

## Context

The repository is moving from a local proof of concept toward a maintainable
platform. It needs explicit domain/application/infrastructure boundaries,
repeatable installs, and a release artifact without prematurely choosing a
production cloud or queue.

## Decision

- Use a `src/agentic_rag_platform` package with domain, application, retrieval,
  ingestion, and storage subpackages.
- Keep runtime dependencies in `requirements.txt` and package metadata,
  developer tools, and lint/test configuration in `pyproject.toml`.
- Publish a non-root OCI image to GHCR only from version tags after verification.
- Emit an image SBOM and provenance and attach a GitHub build-provenance
  attestation.
- Keep environment-specific deployment out of the release workflow until a
  deployment target and approval model are selected.

## Consequences

The package can be installed and launched consistently in local and container
environments. CI and release permissions are separated. GHCR publishing is not
equivalent to deploying a production service; production environments still need
protected approvals, runtime secrets, network policy, and a selected hosting
platform.
