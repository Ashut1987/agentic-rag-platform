# GitHub branching strategy

This repository uses a lightweight pull-request workflow with a protected
`main` integration branch, short-lived work branches, and version tags for
container releases.

## Branch naming

Use lowercase prefixes and concise kebab-case names:

```text
<type>/<short-description>
<type>/<issue-number>-<short-description>
```

| Prefix | Use | Example |
| --- | --- | --- |
| `feature/` | New capability | `feature/durable-task-status` |
| `fix/` | Bug fix | `fix/pinecone-timeout` |
| `docs/` | Documentation-only work | `docs/github-branching-strategy` |
| `chore/` | Maintenance without product behavior changes | `chore/update-python-actions` |
| `security/` | Security remediation | `security/upgrade-runtime-dependencies` |
| `hotfix/` | Urgent production correction | `hotfix/reject-empty-query` |
| `release/` | Optional stabilization branch for a release | `release/v1.2.0` |

Keep branches scoped to one change and delete them after merge. Include a
GitHub issue number when one exists, for example `fix/42-pinecone-timeout`.
Avoid personal names, dates, spaces, and long-lived environment branches such
as `dev` or `qa`.

## Pull request flow

1. Start from the latest `main` and create a branch using the convention above.
2. Keep commits and the pull request focused. Update tests and documentation
   where applicable; never include `.env`, private documents, model weights, or
   generated artifacts.
3. Open a pull request back to `main`. Complete the repository pull request
   template, explain risk/rollback for operational changes, and wait for checks
   and review.
4. Merge only after required checks pass, conversations are resolved, and at
   least one reviewer approves. Use squash merging to keep `main` history
   concise, then delete the source branch.

For emergency fixes, create `hotfix/<description>` from the current `main`,
open a pull request with the same checks and review, merge it, and publish a
new patch version. If a supported older release must be fixed, cherry-pick the
approved fix to that release line and back to `main`.

## GitHub repository settings

Repository administrators should:

- Set `main` as the default branch and protect it with a ruleset.
- Require pull requests, one approval, CODEOWNERS review, and resolution of
  review conversations. Do not allow direct pushes, force pushes, or deletion
  of `main`.
- Require the CI matrix jobs (`Python 3.11 quality`, `Python 3.12 quality`,
  `Python 3.13 quality`), the Security jobs (`python-audit`, `container-scan`,
  `secret-scan`), CodeQL (`Analyze Python`), and Dependency Review before merge.
  Confirm the check names in GitHub after the first workflow run; GitHub only
  offers checks that have reported at least once.
- Allow squash merging and enable automatic deletion of merged head branches.
- Restrict creation of `v*` release tags to release maintainers. Keep the GHCR
  package private unless public distribution is intentional.
- Enable Dependabot security updates and review its proposed updates through
  pull requests.

Workflow files cannot enforce all repository-level rules. Configure and verify
these settings in GitHub's repository rulesets and package settings.

## Releases

Merge release-ready changes to `main`. Once checks pass, create and push an
annotated semantic-version tag from the reviewed commit:

```powershell
git switch main
git pull --ff-only origin main
git tag -a v1.2.0 -m "Release v1.2.0"
git push origin v1.2.0
```

The current release workflow runs for tags matching `v*.*.*`, re-verifies the
source, then publishes the container image with an SBOM and provenance to GHCR.
It does not deploy the image to a cloud environment. A `release/` branch is
optional and should be used only when stabilization must continue separately
from normal `main` development.

## Initial repository bootstrap

This checkout currently has no commit and no remote `main` branch. The
`docs/github-branching-strategy` branch created for this work is therefore
local and unborn: it has no commit to push, and GitHub cannot yet use it as a
pull request source.

Before normal pull requests can begin, the repository owner needs to review and
commit the initial project snapshot on `main`, push it to GitHub, set `main` as
the default branch, and configure the ruleset above. After that bootstrap,
create task branches from `origin/main` and submit them as pull requests.
Do not treat the current local branch as a substitute for initializing the
default branch.
