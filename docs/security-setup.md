# Security setup

The workflows assume the GitHub settings below. They are written from the spec
(section 12) and from general knowledge of how GitHub behaves; **check each against
GitHub's current documentation for your organisation before relying on it**, and
record anything that differs in `docs/api-findings.md`.

## Environments

Create three environments in the repository settings.

| Environment | Used by | Secrets | Deployment branches | Reviewers |
|---|---|---|---|---|
| `dev-read` | `plan.yml`, `check.yml` | `RAC_DEV_CLIENT_ID`, `RAC_DEV_CLIENT_SECRET` for a **read-only** service account | any (main only if the account can write; see below) | none |
| `dev-apply` | `apply.yml` | the same two names, for the **write** service account | `main` only | none |
| `dev-force` | `apply-force.yml` | the same two names, for the write service account | `main` only | at least one required reviewer |

Why: a pull request can edit a workflow or `src/`, and `plan.yml` runs that edited code
with `dev-read`'s secrets. The write secrets are only released to runs of `main`, so a
branch with an edited workflow cannot read them.

Store `RAC_DEV_CLIENT_ID`, `RAC_DEV_CLIENT_SECRET` and any App key only as environment
secrets, never as repository or organisation secrets; repository and organisation secrets
are readable from any branch and bypass the environment rules.

If the tenant can issue a read-only service account (`docs/api-findings.md` item 9), put
it in `dev-read`. Even then, assume that any contributor who can push a branch or open a
same-repo pull request can read every policy in the tenant, because their edited code
runs with `dev-read`'s secrets. Treat the plan summary as untrusted for any pull request
that changes `src/` or `.github/`.

If the tenant cannot issue a read-only service account, `dev-read` must not hold a
credential that can write while it allows any branch. The control is restricting
`dev-read`'s deployment branches to `main`; changing `plan.yml`'s trigger alone protects
nothing, because a branch can put a `pull_request` trigger back. Restrict `dev-read`'s
deployment branches to `main`, change `plan.yml`'s trigger to `workflow_dispatch` so the
plan does not run on pull requests at all, and accept that `check.yml` then also runs only from
`main`. Otherwise anyone who can push a branch could run either workflow from that branch
with edited code and obtain a credential that can write.

Use separate service accounts for dev and prod, and give each only the permissions
listed in `docs/permissions.md`.

## Branch protection on `main`

- Require a pull request before merging.
- Require approval from a code owner, and from someone other than the last person to push.
- Do not allow administrators to bypass.

`apply.yml` and `apply-force.yml` commit `state/` straight to `main`. The push is
authenticated by the workflow's `GITHUB_TOKEN`, which GitHub shows as
`github-actions[bot]`. `racpolicy-bot` is only the commit author name the workflow sets;
it is not an account and cannot be added to a bypass list.

Do not put the workflow's `GITHUB_TOKEN` (`github-actions[bot]`) on `main`'s bypass list:
any workflow on any branch can ask for a write token, so that would let anyone who can
push a branch write to `main` without review.

Choose one of these options instead. None of them has been verified against GitHub's
current documentation, so check the one you pick and record the result in
`docs/api-findings.md`:

- (a) Push with a GitHub App token whose App is on the bypass list, instead of
  `GITHUB_TOKEN`. Store the App's private key only as a secret of the `dev-apply` and
  `dev-force` environments, which allow `main` only, and never as a repository or
  organisation secret; otherwise any branch could read it and push to `main`. The
  `[skip ci]` in the snapshot commit message then matters, because pushes made with an
  App token can trigger workflows.
- (b) Commit the snapshot to a separate `state` branch instead of `main`. This needs code
  changes, not only a setting: both apply workflows push to `main` today
  (`git push origin HEAD:main`), and `tests/test_workflows.py` checks that commit step,
  so both would have to change.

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
