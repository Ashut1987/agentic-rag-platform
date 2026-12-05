# Security policy

## Supported versions

Security fixes are applied to the default branch and the latest published
container release. Older container tags are not guaranteed to receive fixes.

## Reporting a vulnerability

Do not open a public issue for a suspected vulnerability. Use GitHub's private
security advisory reporting for this repository. Include affected versions,
impact, and reproducible details while avoiding real credentials or private
document contents.

Reports are triaged as soon as practical. We will coordinate a fix and disclosure
timeline with the reporter before publishing details.

## Handling secrets and sensitive data

- Never commit `.env`, API keys, model weights, private source documents, or
  production data. `.gitignore` is not a substitute for reviewing Git history.
- Store CI credentials in GitHub Actions secrets or, preferably, use
  short-lived OIDC credentials with a cloud provider.
- If a credential is exposed, revoke/rotate it immediately, assess access logs,
  then remove the exposure from active branches and coordinate history cleanup.
- Keep prompts and retrieved document content out of logs, traces, CI artifacts,
  and issue reports unless explicitly approved and scrubbed.
