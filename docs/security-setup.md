# Security setup

The workflows assume the GitHub settings below. They are written from the spec
(section 12) and from general knowledge of how GitHub behaves; **check each against
GitHub's current documentation for your organisation before relying on it**, and
record anything that differs in `docs/api-findings.md`.

## Environments

Create three environments in the repository settings.

| Environment | Used by | Secrets | Deployment branches | Reviewers |
|---|---|---|---|---|
| `dev-read` | `plan.yml`, `check.yml` | `RAC_DEV_CLIENT_ID`, `RAC_DEV_CLIENT_SECRET` for a **read-only** service account | any | none |
| `dev-apply` | `apply.yml` | the same two names, for the **write** service account | `main` only | none |
| `dev-force` | `apply-force.yml` | the same two names, for the write service account | `main` only | at least one required reviewer |

Why: a pull request can edit a workflow or `src/`, and `plan.yml` runs that edited code
with `dev-read`'s secrets. The read-only account limits what it can reach. The write
secrets are only released to runs of `main`, so a branch with an edited workflow cannot
read them. If the tenant cannot issue a read-only service account (`docs/api-findings.md`
item 9), do not run `plan.yml` on pull requests: change its trigger to `workflow_dispatch`.

Use separate service accounts for dev and prod, and give each only the permissions
listed in `docs/permissions.md`.

## Branch protection on `main`

- Require a pull request before merging.
- Require approval from a code owner, and from someone other than the last person to push.
- Do not allow administrators to bypass, except for the account that pushes the snapshot.
- Allow the snapshot bot (`racpolicy-bot`) to push. `apply.yml` and `apply-force.yml` commit
  `state/` straight to `main`. If your organisation does not allow a bypass for one bot,
  point those workflows at a `state` branch instead and say so in `docs/api-findings.md`.

## Code owners

`.github/CODEOWNERS` assigns every security-relevant path to `@OWNER/policy-reviewers`.
Replace that placeholder with a real group, then require code-owner review in branch
protection. Without both, nobody is required to read a plan before it is applied.

## Repository settings

- Turn on secret scanning and push protection.
- Set the default workflow permissions to read-only.
- Never add a workflow that uses `pull_request_target` to check out and run pull request code.

## Dependencies

`requirements.lock` is generated and hash-pinned. Regenerate it only deliberately:

    uv pip compile pyproject.toml --universal --generate-hashes --python-version 3.11 -o requirements.lock

Review the diff of a regenerated lock file like any other code change. Dependabot proposes
updates to the pinned Actions and to the lock file.
