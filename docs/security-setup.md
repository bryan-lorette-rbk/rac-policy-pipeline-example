# Security setup

The workflows assume the GitHub settings below. They are written from the spec
(section 12) and from general knowledge of how GitHub behaves; **check each against
GitHub's current documentation for your organisation before relying on it**, and
record anything that differs in `docs/api-findings.md`. None of these settings has been
configured or tested for this repository, and GitHub's behaviour for each is not verified.

## Environments

Create three environments in the repository settings.

| Environment | Used by | Secrets | Deployment branches | Reviewers |
|---|---|---|---|---|
| `dev-read` | `plan.yml`, `check.yml` | `TENANT`, `RAC_DEV_CLIENT_ID`, `RAC_DEV_CLIENT_SECRET` for a **read-only** service account | any (main only if the account can write; see below) | none |
| `dev-apply` | `apply.yml` | the same three names, for the **write** service account | `main` only | none |
| `dev-force` | `apply-force.yml` | the same three names, for the write service account | `main` only | at least one required reviewer |

For `dev-force`, also turn on **Prevent self-review** for its required reviewers.
Without it, the person who dispatches apply-force with `allow_delete` can approve their
own run, which archives policies and dismisses their alerts with no second person. The
spec requires an approving reviewer for `dev-force`, and that means someone other than
the person who started the run.

Why: a pull request can edit a workflow or `src/`, and `plan.yml` runs that edited code
with `dev-read`'s secrets. The write secrets are only released to runs of `main`, so a
branch with an edited workflow cannot read them.

`TENANT` holds the tenant's host name, such as `my-org.my.rubrik.com`. The workflows pass it
to the CLI as `RAC_DEV_TENANT`, which `environments/dev.yaml` names as the tenant source.
A host name is not a credential, but keeping it out of the repository means a public copy
never carries it.

Store `TENANT`, `RAC_DEV_CLIENT_ID`, `RAC_DEV_CLIENT_SECRET` and any App key only as environment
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
nothing, because a branch can put a `pull_request` trigger back. So restrict the
deployment branches to `main`, and also change `plan.yml`'s trigger to
`workflow_dispatch` so the plan does not run on pull requests at all (this requires
updating `test_triggers_are_exactly_the_documented_ones` in `tests/test_workflows.py`),
and accept that `check.yml` then also runs only from
`main`. Otherwise anyone who can push a branch could run either workflow from that branch
with edited code and obtain a credential that can write.

Switching `plan.yml` to `workflow_dispatch` also means removing the job's
`if: github.event.pull_request.head.repo.full_name == github.repository`. That
condition reads pull request data, which a manual run does not have, so the job would
always be skipped. Update `test_plan_skips_pull_requests_from_forks` in
`tests/test_workflows.py` in the same change.

Use separate service accounts for dev and prod, and give each only the permissions
listed in `docs/permissions.md`.

## Pull requests from forks

Keep **Send secrets to workflows from fork pull requests** turned off (repository
settings, Actions). That setting is what withholds `dev-read`'s secrets from a fork's
pull request. The fork check in `plan.yml` only skips the job early; it does not stop a
fork's edited workflow from asking for secrets. The spec relies on fork pull requests
getting no secrets.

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

Instead, push the snapshot with a GitHub App token whose App is on `main`'s bypass list.
This has not been verified against GitHub's current documentation, so check it and record
the result in `docs/api-findings.md`. The conditions:

- Store the App's private key only as a secret of the `dev-apply` and `dev-force`
  environments, which allow `main` only, and never as a repository or organisation
  secret; otherwise any branch could read it and push to `main`.
- Install the App only on this repository, with repository contents write and no other
  permission.
- Keep `[skip ci]` in the snapshot commit message, because pushes made with an App token
  can trigger workflows.
- Mint the App token only in the commit step, after apply has finished, and give it to
  that step's push alone. Do not route it through `actions/checkout` with
  `persist-credentials`, which would leave a token that can bypass `main`'s protection in
  `.git/config` while apply runs code that handles untrusted input (rule text from the
  repo and responses from the tenant).
- Limit who can manage the App (organisation owners and App managers). Anyone who can
  manage the App can generate a new private key, and that key can push to `main`.

This needs code changes, not only settings: an App-token step pinned to a full commit SHA
in both apply workflows, the checkout and push steps changed to use that token instead of
`GITHUB_TOKEN`, and `tests/test_workflows.py` updated to match (its checkout and
commit-step tests). **None of this is built yet.**

Until it is built and verified, every push the apply workflows make to a protected `main`
is rejected and the job goes red. No run can record the snapshot, so a later run does not
fix it either:

- Each policy the pipeline updates keeps its old baseline in the committed snapshot.
- The next edit to that policy then reads as "both changed" and is skipped, and the run
  goes red again.
- Clearing that with apply-force and `--overwrite-drift` every time would teach operators
  to overwrite drift routinely. That defeats the drift gate, because a change made
  directly in the tenant would no longer be caught.

So do not rely on the apply workflows on a protected `main` until the App-token change is
built and you have verified, against GitHub's current documentation and a test
repository, that its push is accepted. The snapshot is only correct again after the first
push that succeeds.

Do not keep the snapshot on a branch that anyone who can push branches can write to. The
snapshot decides which tenant policy each file manages and what counts as drift, so
rewriting it can make apply overwrite a policy without `--overwrite-drift`.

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
