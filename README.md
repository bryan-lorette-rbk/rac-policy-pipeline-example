# Rubrik Agent Cloud policies as code

Manage Rubrik Agent Cloud **custom policies** from a Git repository through the public
Graph API. A policy is a YAML file. A pull request shows exactly what a change does, CI
deploys it when it merges, and a scheduled check goes red when the tenant stops matching
the repo.

This is a working pipeline and a reference you can copy. It is built and tested against a
**dev tenant**. Read [docs/security-setup.md](docs/security-setup.md) before pointing it at
anything else.

## What it does

| Command | What it does | Writes? |
|---|---|---|
| `capture` | Records every policy in the tenant, built-ins included, in `state/<env>.snapshot.yaml`. | snapshot only |
| `plan` | Shows what `apply` would do, with reduced protection and rule edits called out. | no |
| `apply` | Makes the tenant match the repo. | tenant and snapshot |
| `check` | Like `plan`, but exits 1 when the repo and the tenant disagree. | no |

Only **custom** policies are deployed. Built-in policies appear in the snapshot and are
never changed. Policies you created in the Rubrik UI are listed as *unmanaged* and are
never modified or deleted.

## Safe by default

- A new policy starts **inactive and monitor-only**. Turning it on or making it block is a
  one-line change in a reviewed pull request.
- Every plan flags `PROTECTION REDUCED` (a policy turned off, enforcement or severity
  lowered, scope narrowed, a surface or category removed, a delete), `RULE CHANGED`
  (any edit to rule text, shown in full), and `ESCALATION` (a policy turned on or made
  to block). These flags compare settings. They do not judge whether a rule is any good.
- A change someone made directly in the tenant is never overwritten silently. `apply`
  skips it and exits 1 until you pass `--overwrite-drift`.
- A removed policy file does not delete anything until you pass `--allow-delete`.
  Deleting archives the policy and dismisses its alerts, and the API reference documents no
  way to restore it.

## Quickstart (dev tenant)

You need Python 3.11 or later, a dev tenant with Agent Cloud, and a service account for it.

```bash
uv venv --python 3.12 .venv && source .venv/bin/activate
uv pip install --require-hashes -r requirements-dev.lock
export PYTHONPATH=src
export RAC_DEV_TENANT='my-org.my.rubrik.com'
export RAC_DEV_CLIENT_ID='client|...'
export RAC_DEV_CLIENT_SECRET='...'
```

The lock files install the dependencies but not the project itself, so run the commands
below from the repo root with `PYTHONPATH=src` set, which is also what the workflows do.

1. Set `RAC_DEV_TENANT` to your tenant's host name, with no `https://`. `environments/dev.yaml`
   names that variable, so your host name never has to be committed.
2. Record what is already there: `python -m racpolicy capture --env dev`.
3. Copy `templates/policy.yaml` to `policies/my-first-policy/policy.yaml` and edit it.
4. See the plan: `python -m racpolicy plan --env dev`.
5. Deploy it: `python -m racpolicy apply --env dev`.
6. Confirm it: `python -m racpolicy check --env dev` prints `check passed`.

[docs/walkthrough.md](docs/walkthrough.md) shows the output of each step, including what
drift looks like.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success. |
| 1 | `check` found differences, an item in `apply` failed, or `apply` skipped something (a delete without `--allow-delete`, or drift without `--overwrite-drift`). |
| 2 | Invalid files, an invalid `--env`, a name that does not resolve, an unknown category, a snapshot for a different tenant, or an authentication error. |

## Layout

```
policies/<key>/policy.yaml   one hand-written file per custom policy; the folder name is the key
environments/<env>.yaml      the names of the variables that hold the tenant host and the credentials
state/<env>.snapshot.yaml    generated; never edit by hand
templates/policy.yaml        a starter that is inactive and monitor-only
```

**The snapshot is not safe to publish.** `state/<env>.snapshot.yaml` records every policy in
the tenant, built-ins and policies made in the UI included, with their full rule text, and it
carries the tenant host name. Keep a repository that holds a real snapshot private. To share
this project, publish a copy with fresh history and invented data in place of the snapshot,
as the checklist in [docs/prd.md](docs/prd.md) (advisory C) describes.

## More

- [docs/walkthrough.md](docs/walkthrough.md): the whole flow with real output.
- [docs/writing-policy-rules.md](docs/writing-policy-rules.md): what each part of a rule means and how to write it well.
- [docs/adopting-existing-policies.md](docs/adopting-existing-policies.md): bring a policy you already have under management.
- [docs/permissions.md](docs/permissions.md): what the service account needs.
- [docs/security-setup.md](docs/security-setup.md): GitHub settings the workflows rely on.
- [docs/superpowers/specs/2026-11-30-rac-policy-pipeline-design.md](docs/superpowers/specs/2026-11-30-rac-policy-pipeline-design.md): the design.

## Maintenance

The Graph client is hand-written, so an API change shows up as a failed run, not a compile
error. Watch the changelog and deprecations pages in the
[API reference](https://developer.rubrik.com/Rubrik-Security-Cloud-API/API-Reference/).
