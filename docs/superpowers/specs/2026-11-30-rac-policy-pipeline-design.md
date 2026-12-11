# Rubrik Agent Cloud policy pipeline: design (sub-project 1)

Date: 2026-11-30
Status: draft v3, awaiting review (v2 added drift handling on apply, the baseline, and the apply-force workflow. v3 adds the P0 changes from the threat model, except S3.)
Source write-up: the project's initial planning write-up, since removed from the repository.
Companions: [PRD](../../prd.md) (what and why), [threat model](../../threat-model.md) (adversarial review)

## 1. Purpose and intent

Build a working pipeline that manages Rubrik Agent Cloud custom policies as code through the public Graph API, and that doubles as a readable, safe-to-copy reference for others.

- **Who it is for.** The author's own non-production tenant first, and anyone who later copies the repo as an example. Both jobs are design constraints: it must work against a real tenant, and its defaults must be safe if someone points it at production.
- **What success looks like.**
  - A custom policy written as a YAML file in a repo is deployed to the tenant by CI when the change merges.
  - A nightly check fails when the tenant no longer matches the repo.
  - A change made directly in the tenant is never overwritten silently. Overwriting it needs an explicit flag.
  - A change that weakens a policy, and any edit to a rule, is called out in the plan so a reviewer cannot miss it.
  - A generated file records every policy in the tenant, including its ID, status, and enforcement, so a later pipeline can read it.
  - A reader can follow the code and docs end to end without prior Rubrik knowledge.
- **Assumptions (confirmed during brainstorming).** Python. A dedicated non-production tenant to build against. GitHub Actions as the sample CI. Policies flow from the repo to Rubrik, never the other way.

## 2. Scope

### In this spec

1. `capture`: snapshot every policy in the tenant, built-ins included.
2. Deploy custom policies from the repo (`plan`, `apply`).
3. Drift check (`check`).
4. One sample GitHub Actions setup.
5. README, docs, a starter template, and sample policies.

### Build order after this spec

Each item gets its own spec, plan, and implementation.

1. Deployment gate: a command that fails a release unless named policies are active and blocking, reading the snapshot.
2. The rest of the CI/CD wrapper.
3. Policy testing and reports.

### Out of scope here

- Built-in policy settings and pack add/remove from the repo. The snapshot records built-ins, but nothing deploys them. When wanted, this becomes a second, stripped-down file type (settings only, no rule) that reuses the shared settings schema. Each file therefore carries a `kind` field now. Only `custom` exists.
- Testing a policy against sample cases, and reports. The data model carries the rule fields testing will need (section 5).
- Drafting policies from documents (`allAgentCloudPolicyDrafts`).
- `import`: writing a `policies/<key>/` folder from an existing tenant custom policy. Planned for a later release. Until then, an existing custom policy is brought under management by adding a file with the same name (adoption).
- Production deployment. The sample targets one environment, and the structure supports more.
- Publishing. The repo is private during the initial build and goes public afterward. The snapshot and fixtures carry tenant data and git history keeps every earlier version, so publication is a sanitized copy with fresh history, not a visibility change on this repo. The checklist is in the PRD.

## 3. Decisions

| Topic | Decision |
|---|---|
| Layout | One folder per policy under `policies/`. The folder name is the stable key. |
| State artifacts | Two. Hand-written desired-state files. A generated snapshot. The pipeline never writes into hand-written files. |
| Matching repo policy to tenant policy | Stable key. The snapshot maps key to policy ID. With no entry, deploy adopts one custom policy with the same name. |
| Desired-state semantics | Declarative. A file states the final state, and apply sets exactly that. |
| Safety | Starter template is INACTIVE and MONITOR. Plans flag risky changes. Deletes need an explicit flag. |
| Deleting | The repo deletes only policies it manages. Everything else is reported as unmanaged and never touched. |
| Drift on apply | `apply` skips any managed policy whose tenant state changed since the pipeline last applied it, lists it with its diff, and exits 1. `--overwrite-drift` forces it. |
| Plan flags | Both directions. WEAKENING and ESCALATION are flagged, and any rule edit is flagged as RULE CHANGED with the full before and after. |
| Input hygiene | `--env` is validated before it becomes a path. YAML is read with `safe_load` and a size cap. No workflow input is free text. |
| Secret handling | One output function scrubs secrets. Request and response bodies are never logged. A test forces every error path with a fake secret. |
| Built-ins | Visible in the snapshot, not deployed. |
| Scope references | Agent and tool names in the repo, resolved to IDs at deploy time. |
| Auth | One service account per environment. Credentials in CI secrets. The repo names the secrets and never holds values. |
| Diff target | `plan` diffs against live tenant state. The snapshot supplies the key-to-ID mapping, ownership, and a baseline for drift attribution. |
| Snapshot storage in CI | The apply job commits it to main. |
| Stack | Plain Python: `httpx`, Pydantic v2, `typer`, PyYAML. Hand-written client. Python 3.11 or later. |

## 4. Repository layout

```
policies/
  <key>/
    policy.yaml            # the only file the pipeline reads
                           # later: tests/, findings/, notes.md
environments/
  dev.yaml                 # tenant host + names of credential variables
state/
  dev.snapshot.yaml        # generated, never hand-edited
templates/
  policy.yaml              # INACTIVE + MONITOR starter
src/racpolicy/
  models.py                # Settings, DesiredPolicy, Snapshot
  client.py                # token + GraphQL transport + the API operations
  resolve.py               # names to IDs, exact match
  normalize.py             # API shape and file shape to one canonical form
  snapshot.py              # read, write, key-to-ID lookup
  plan.py                  # pure: desired + live + snapshot -> Plan
  apply.py                 # executes a Plan
  cli.py                   # capture | plan | apply | check
tests/
docs/
.github/workflows/
```

Boundaries:

- `client.py` is the only module that knows GraphQL.
- `plan.py` does no I/O. It takes data in and returns a plan, so it is testable without a tenant and is the core of the example.
- The loader reads only `policies/<key>/policy.yaml` and ignores other files in the folder.
- Hand-written and generated content never share a file. Findings and reports will be separate files inside the policy folder.
- The snapshot lives in `state/` because it also covers built-in and unmanaged policies that have no folder.

## 5. Desired-state file

`policies/<key>/policy.yaml`:

```yaml
kind: custom
name: "Finance agent: no card numbers"
description: Flags responses that contain payment card numbers.
status: ACTIVE
enforcement: MONITOR
severity: HIGH
monitored_surfaces: [AGENT_RESPONSE]
enforced_surfaces: [AGENT_RESPONSE]
categories: []
rule:
  instructions: Flag any response that contains a payment card number.
scope:                       # omit a dimension to cover all of it
  agents:
    mode: ONLY
    names: [Finance Assistant]
metadata:                    # repo only, never sent to Rubrik
  owner: finance-security
  tags: [pci, pilot]
```

### Fields

| Field | Required | Notes |
|---|---|---|
| `kind` | no | Defaults to `custom`. The only accepted value today. |
| `name` | yes | 1 to 255 characters. |
| `description` | no | At most 2,000 characters. |
| `status` | yes | `ACTIVE` or `INACTIVE`. |
| `enforcement` | yes | `MONITOR`, `BLOCK`, `ASK_FALLBACK_TO_MONITOR`, or `ASK_FALLBACK_TO_BLOCK`. |
| `severity` | yes | `LOW`, `MEDIUM`, `HIGH`, or `CRITICAL`. Required so an API default can never hide drift. |
| `monitored_surfaces` | yes | Where alerts are raised. At least one of `PROMPT`, `AGENT_RESPONSE`, `TOOL_CALL`, `TOOL_RESPONSE`. |
| `enforced_surfaces` | yes | Where BLOCK or ASK acts. Same values. Required because omitting means "all current surfaces", which would hide drift. |
| `categories` | no | Names from `allAgentCloudPolicyCategories`. |
| `rule.instructions` | yes | At most 16,000 characters. |
| `rule.definitions`, `rule.safe`, `rule.violates` | no | At most 16,000 characters each. Carried through now for the later testing layer. |
| `rule.examples` | no | At most 20 items. Each is `{classification: SAFE or VIOLATES, content}`, with content at most 2,000 characters. |
| `scope.agents`, `scope.tools` | no | `{mode: ONLY or ALL_EXCEPT, names: [...]}`, with 1 to 500 names. Omit a dimension to cover all agents or all tools. For ALL_EXCEPT with nothing to exclude, omit the dimension. |
| `metadata.owner`, `metadata.tags` | no | Repo-side tracking. Never sent to Rubrik. |

Validation:

- Every model uses `extra="forbid"`, so a typo such as `enforcment:` fails the load.
- Every YAML file is read with `yaml.safe_load` and nothing else, so a file cannot construct objects. A file over its size cap is rejected before it is parsed. The caps are 512 KiB for `policy.yaml`, 16 KiB for an environment file, and 32 MiB for the snapshot. The caps are safety bounds, not exact fits. The documented text limits (name, description, and the rule fields) total about 106,000 characters, or about 425 KB at four bytes each, which fits under the `policy.yaml` cap. Scope names and metadata have no documented length limit, so a policy near those limits could exceed it, and the error says which cap was hit.
- Keys are lowercase letters, digits, and hyphens. The folder name is the key and `policy.yaml` does not repeat it.
- Enum values are the API's own, so the file reads against the API reference. File fields are snake_case, and the mapping to the API's camelCase lives in one function in `normalize.py`.
- Scope uses names. Scope target IDs are UUIDs for agents and strings for tools.

## 6. Snapshot

`state/<env>.snapshot.yaml` is written by `capture` and `apply`. It holds one record per policy in the tenant.

```yaml
captured_at: 2026-11-30T12:00:00Z
tenant: example.my.rubrik.com
policies:
  - key: finance-agent-no-card-numbers     # present means repo-managed
    id: 3f2c9e1a-...
    source: CUSTOM
    policy: { ... }      # as last observed in the tenant, rule text and scope included
    baseline: { ... }    # as the pipeline last applied or confirmed it
  - id: 9b1d7e42-...                       # no key means unmanaged
    source: BUILT_IN
    policy: { ... }
```

- A record with a `key` is repo-managed. A record without one is unmanaged. Ownership and state share a record, so they cannot disagree.
- `policy` is the full normalized policy as last observed, including rule text. `baseline` has the same shape and is the policy as the pipeline last applied or confirmed it. It exists only on managed records. Drift (section 9) means the live policy differs from its `baseline`. Fields the server sets itself, such as `lastUpdatedAt`, are excluded from every comparison.
- Capture reads policies with `subscriptions: [ADDED]` (the API default), meaning policies in effect for the account. Each record carries `isAddedToAccount`. Built-ins from packs the account has not added are not recorded.
- The read side returns scope as IDs only. Capture turns IDs back into names using the `ids` filter on `agentCloudAgents` and `agentCloudTools`, so the file is readable in review. If an ID resolves to no name, the ID is kept and the name is null. Scope is compared by ID.
- Output is deterministic: records sorted by key, then ID, with stable field order, so diffs stay small.
- `tenant` must match the environment's tenant. Otherwise every command exits 2.
- The snapshot decides which policies the pipeline may modify or delete, so it is a trust anchor. No code checks a record against the tenant beyond the comparisons in section 9. Protection against a hand-edited snapshot is review: CODEOWNERS covers `state/` (section 12), and the snapshot bot's commit is the only unreviewed write. The threat model records this as accepted (T3).
- If the snapshot is lost, managed policies appear unmanaged and nothing is deleted. Adoption by name rebuilds the keys on the next apply. With no baselines left, any adopted policy whose settings differ from its file needs `--overwrite-drift`.
- `capture` on an existing snapshot preserves keys and baselines. It refreshes `policy` on every record and adds unmanaged records. It never changes a `baseline`, so running capture cannot hide drift.

## 7. Graph API usage

Checked against the [API reference](https://developer.rubrik.com/Rubrik-Security-Cloud-API/API-Reference/) on 2026-11-30.

### Auth and transport

- Token: `POST https://<tenant>/api/client_token`, form-encoded, with `client_id`, `client_secret`, and `grant_type=client_credentials`. The response includes `access_token` and `expires_in`. The default lifetime is 12 hours and is configurable up to 24. See [Authentication](https://developer.rubrik.com/Rubrik-Security-Cloud-API/authentication/).
- GraphQL: `POST https://<tenant>/api/graphql`, with `Authorization: Bearer <token>` and a JSON body of `query` and `variables`.
- The client treats a non-empty GraphQL `errors` array as a failure even on HTTP 200.

### Operations used

| Purpose | Operation |
|---|---|
| Read policies | `agentCloudPolicies` (paged with `first` and `after`; `count`, `nodes`, `pageInfo`) |
| Valid categories | `allAgentCloudPolicyCategories` |
| Name to ID | `agentCloudAgents`, `agentCloudTools` with the `names` filter. `ids` filter for the reverse. |
| Create, update, delete | `createAgentCloudPolicies`, `updateAgentCloudPolicies`, `deleteAgentCloudPolicies`, 1 to 100 items per call |

Not used: `agentCloudPolicy`, `agentCloudPolicyPacks`, `allAgentCloudPolicyDrafts`, and pack add/remove. These fit the deferred work.

### Behaviors the design depends on

- **Per-item results.** Each item in a batch succeeds or fails on its own. A mutation returns `results` entries with `index`, `policyId`, `isSuccessful`, `errorType`, and `errorMessage`. Create fails as a whole only if no item succeeded. If a create fails after some policies were saved, the error lists the saved IDs.
- **Exact names.** The agent, tool, and policy filters have a `names` field that matches whole names, ignoring case. `nameSearch` is a substring match and is never used for resolution.
- **Policy source.** The policy filter takes `sources` (`BUILT_IN` or `CUSTOM`). Adoption is limited to `CUSTOM`.
- **Create and update shapes differ.** Create takes plain lists for `categories`, `monitoredSurfaces`, and `enforcedSurfaces`. Update takes `{values: [...]}` wrappers for the same fields. The client has one function per shape.
- **Update keeps omitted fields.** Clearing needs an explicit value: empty string for `description`, `{values: []}` for `categories`, an empty `scope` for "all agents and tools". Surfaces cannot be cleared.
- **Rule updates replace the whole rule.** Sending only `instructions` would clear `definitions`, `safe`, `violates`, and `examples`. The client always sends the full rule.
- **Scope.** `scope` and `scopeEdit` are mutually exclusive. This pipeline always uses `scope`, as a full replacement.
- **Delete archives.** "A deleted policy is archived: its alerts are dismissed and it is no longer found." The reference documents no restore. Built-ins cannot be deleted. Archived policies are not returned by `agentCloudPolicies`.

## 8. Commands

All commands take `--env <name>` and read `environments/<name>.yaml` and `state/<name>.snapshot.yaml`. The name is used to build those paths, so it must match `^[a-z0-9][a-z0-9-]*$` and the environment file must exist. Anything else exits 2 before any file is read.

- **`capture`** reads the tenant and writes the snapshot. It is the manual first-run step.
- **`plan`** loads the files, reads live state, and prints the plan. It never writes.
- **`apply`** runs the plan. It prints the plan first and asks for confirmation unless `--yes` is passed. Deletes need `--allow-delete`. Overwriting a tenant-side change needs `--overwrite-drift` (section 9).
- **`check`** is `plan` that exits non-zero when there is a difference. It shares all its code with `plan`.

Exit codes: 0 success. 1 differences found by `check`, a failed item in `apply`, or a policy `apply` skipped (a delete without `--allow-delete`, or drift without `--overwrite-drift`). 2 invalid files, an invalid `--env`, name resolution failure, unknown category, snapshot or tenant mismatch, or an auth error.

## 9. Planning

### Steps

1. Load and validate every `policy.yaml`. One invalid file stops the run with exit 2, so there is never a partial plan.
2. Fetch every live policy by paging `agentCloudPolicies`.
3. Resolve scope names to IDs with the exact-match `names` filter. A name that matches zero or several fails the run. Validate categories against `allAgentCloudPolicyCategories`.
4. Normalize both sides to one canonical form: lists sorted, null, empty, and omitted treated as equal where the API treats them as equal, scope compared by ID. The read side's exact shapes (unscoped policies, empty rules, default surfaces) are confirmed against the first dev capture, and `normalize.py` is written from that fixture.
5. Diff and label each policy.

### Actions

| Action | When |
|---|---|
| create | No snapshot key for the file, and no custom policy with that name. |
| recreate | The key is in the snapshot but its policy is gone from the tenant (archived or deleted outside the repo). The policy gets a new ID. This is tenant drift and needs `--overwrite-drift`. |
| adopt | No snapshot key, and exactly one custom policy with that name. Records the key and sets the baseline. If its settings differ from the file, the update needs `--overwrite-drift`, because the pipeline has never seen those settings. More than one match, or a match that is built-in, is an error with exit 2. |
| re-key | A file's name matches a managed policy whose own file is gone. The key and its baseline move to the new file, and nothing is deleted or recreated. This covers renaming a policy folder. |
| update | Key exists and compared fields differ. Labeled by origin (see Drift below). |
| delete | Key is in the snapshot and its file is gone. Requires `--allow-delete`. If the policy is already gone from the tenant, the record is dropped from the snapshot and nothing is sent. |
| unmanaged | A tenant policy with no key and no file. Reported, never touched, and never counted as drift. |

### Flags

Flags make sure a person reads the changes that matter. They are printed in the plan and never change an exit code. Each flag is on its own line and names the policy and the field. A change can carry several flags.

Flags compare the live policy to the file, which is what apply would change. For a recreate there is no live policy, so the baseline is compared to the file instead. Create has nothing to compare, so only the ESCALATION rule for a new blocking policy applies.

The plan prints the groups in this order, so the changes that remove protection come first.

**WEAKENING** lowers protection. A policy that stops protecting is the quiet failure, because nothing breaks.

- `status` ACTIVE to INACTIVE.
- `enforcement` moves down this rank: BLOCK, then ASK_FALLBACK_TO_BLOCK, then ASK_FALLBACK_TO_MONITOR, then MONITOR.
- A surface removed from `monitored_surfaces` or `enforced_surfaces`.
- `severity` lowered.
- A category removed.
- Scope narrowing: an ONLY list that shrinks, an ALL_EXCEPT list that grows, or a dimension that covered everything gaining a list.
- **DELETE.** The plan states that delete archives the policy, dismisses its alerts, and that no restore is documented.

**RULE CHANGED** is any change to `rule.instructions`, `definitions`, `safe`, `violates`, or `examples`. The pipeline cannot judge whether a rule still does its job, so it prints each changed field in full, before and after. A create or an adopt prints the full rule. A rule can be emptied of meaning while every enum stays the same, which is why this flag does not depend on any other field.

**ESCALATION** can block or interrupt agents. A reviewer reads these to avoid an outage.

- `status` INACTIVE to ACTIVE.
- `enforcement` moves up the rank above. Creating a policy that is ACTIVE with BLOCK or either ASK type gets the same flag.
- Scope widening: an ONLY list that grows, an ALL_EXCEPT list that shrinks, or a dimension removed.

Two details:

- The enforcement rank is the pipeline's own ordering, used only for flagging. The ASK types sit between MONITOR and BLOCK because they interrupt a person's action but can fall back. An ASK type that falls back to monitor is the weaker of the two.
- A scope change that cannot be classified carries both WEAKENING and ESCALATION. That means a switch between ONLY and ALL_EXCEPT, or a list that both gains and loses IDs. Comparing the covered sets would mean listing every agent, so the pipeline flags both and lets a person decide.

### Drift

For each managed policy, `plan` compares three states: the file (desired), the live policy, and the snapshot's `baseline`. Drift means live differs from baseline, which means the tenant changed outside the pipeline.

| File vs live | Live vs baseline | Result |
|---|---|---|
| equal | equal | Nothing to do. |
| equal | differ | Nothing to apply, because the repo already matches the tenant. `apply` refreshes the baseline. |
| differ | equal | Update, labeled **repo change**. |
| differ | differ, and file equals baseline | Update, labeled **tenant drift**. Applying reverts the tenant to what the repo says. |
| differ | differ, and file differs from baseline | Update, labeled **both changed**. The plan shows both diffs. |

An update labeled tenant drift or both changed, a recreate, and an adopt that changes settings all need `--overwrite-drift`. Without it, `apply` skips them (section 10). There are two ways to resolve drift: run the manual apply workflow with `--overwrite-drift` to make the tenant match the repo, or edit the file to match the tenant and merge, after which the repo and tenant agree and `apply` refreshes the baseline.

Delete is gated by `--allow-delete` alone. The plan prints any tenant-side changes next to a pending delete so the person approving it sees them.

`check` fails on any create, recreate, adopt, re-key, update, or pending delete.

## 10. Apply

- `apply` recomputes the plan from current live state and never trusts a saved plan. A plan from a pull request can be stale by merge time.
- Order: creates, then updates, then deletes. Each runs in batches of up to 100.
- An update sends only the fields that changed. A service account without the enforcement permission can still deploy changes that leave enforcement alone, and the permission error appears only when enforcement changes. Rule changes send the full rule. Scope changes send the full scope.
- Without `--overwrite-drift`, `apply` skips every policy with tenant drift (section 9): updates labeled tenant drift or both changed, recreates, and adopts that change settings. It lists each skipped policy with its diff, applies everything else, and exits 1, the same way skipped deletes behave.
- The snapshot is rewritten after every batch. Policies saved by a partially failed create are recorded, and the error output names them. A successful create, update, or adopt sets `baseline` to the state just written. A managed policy whose file already equals live gets its baseline refreshed with no API call.
- A failed item does not stop the run. `apply` finishes everything it can, prints each failure with `errorType` and `errorMessage`, and exits 1.
- Without `--allow-delete`, pending deletes are listed as skipped and the run exits 1.
- The token is held in memory only. Every line the CLI prints goes through one function that replaces the client secret, the access token, and the `Authorization` header value with `***`. The client never logs request or response bodies, and the `httpx` and `httpcore` loggers are pinned at WARNING. Under GitHub Actions the CLI also prints `::add-mask::` for the access token, because GitHub masks stored secrets but cannot know about a token created at run time.

## 11. Configuration

```yaml
# environments/dev.yaml
tenant: example.my.rubrik.com
client_id_env: RAC_DEV_CLIENT_ID
client_secret_env: RAC_DEV_CLIENT_SECRET
```

- The file holds the hostname and the names of the variables that hold credentials. Credentials come only from the environment, never from flags.
- Dev and prod each get their own environment file, service account, and snapshot.
- Required permissions are documented after the first dev run, because the reference does not name them (section 14).

## 12. CI: GitHub Actions

| Workflow | Trigger | Does | Writes |
|---|---|---|---|
| plan | pull request | `plan --env dev`, posted as the job summary | no |
| apply | merge to main | `apply --env dev --yes`, then commits the snapshot to main | yes |
| apply-force | manual dispatch | `apply --env dev --yes` with optional `--allow-delete` and `--overwrite-drift`, chosen by checkbox inputs | yes |
| check | nightly schedule | `check --env dev` | no |

- **Apply runs on every merge**, under a per-environment `concurrency` group, in the `dev-apply` GitHub environment (see Input handling below). The apply-force workflow joins the same group, so two writes never run at once. Production would get its own environments and can require a reviewer on every apply.
- **The merge-triggered apply never passes `--allow-delete` or `--overwrite-drift`.** If a file was removed, or a managed policy was changed in the tenant, apply does the rest, lists what it skipped, and exits 1. The run stays red until someone either runs apply-force with the matching checkbox or edits the repo so it agrees with the tenant.
- **Both write workflows commit the snapshot** (apply and apply-force), and they do so even when the command fails (`if: always()`), so partial progress is never lost. The commit step runs `git pull --rebase` before pushing, because main may have moved during the run. Commits made with `GITHUB_TOKEN` do not trigger workflows, and the message also carries `[skip ci]`. The workflows need `contents: write`, and a branch-protection bypass for the bot if main is protected.
- **Plan and check use read-only credentials.** A pull request that edits `src/` runs with these secrets, so they must never be write-capable. The workflows map a read-only service account's secrets into the same variable names. Pull requests from forks get no secrets, so plan does not run for them.
- **`capture`** is a manual bootstrap step and is not in a workflow.

### Input handling and required GitHub settings

- Workflow inputs are booleans only (`allow_delete` and `overwrite_drift`). The environment name is fixed inside each workflow file and is never an input. Any value that reaches a `run:` step goes through `env:`, and no step interpolates `${{ inputs.* }}` or other event data inside a script.
- The merge-triggered apply and apply-force run as two GitHub environments, `dev-apply` and `dev-force`. Both hold the write credential and allow deployments only from `main`, so a workflow edited on a feature branch cannot read it. `dev-force` also requires an approving reviewer. Plan and check run in a third environment that holds only the read-only credential.
- Branch protection on `main` requires a pull request and an approval from someone other than the last person to push. It allows no bypass except the snapshot bot.
- `.github/CODEOWNERS` assigns an owner group to `policies/`, `state/`, `environments/`, `src/`, and `.github/`. The group is not named yet (PRD, open question 1). This must be settled before the first real policy lands.
- Every Action is pinned to a full commit SHA. Python dependencies are locked with hashes and installed with `pip install --require-hashes`. Dependabot is on for both.
- Secret scanning and push protection are on.
- The exact settings and their behavior are confirmed against GitHub's current documentation when the workflows are written (section 14, item 10).

## 13. Testing

- **`plan.py`** is table-driven and needs no tenant. It covers each action, every WEAKENING, ESCALATION, and RULE CHANGED trigger, scope narrowing and widening, an unclassifiable scope change carrying both flags, flag ordering in the printed plan, every row of the drift table, ambiguous adoption, an adopt that changes settings, a built-in name match, re-key, recreate, and a pending delete on a drifted policy.
- **Drift gate.** Tests assert that `apply` skips each drifted case and exits 1 without `--overwrite-drift`, applies it with the flag, that `capture` never changes a `baseline`, and that a successful apply sets the baseline to the state it wrote.
- **Models.** Unknown fields, bad keys, missing required fields, and out-of-range lengths and list sizes are rejected.
- **Parser and input hygiene.** A `policy.yaml` that uses a YAML tag to construct an object is rejected. A file over its size cap is rejected before parsing. `--env` values such as `../x`, `Dev`, an empty string, and a name with no environment file exit 2 without reading any file.
- **Secret handling.** Run the CLI with a recognizable fake client secret and token, and force each failure path: a bad token request, a 401, a GraphQL `errors` array that echoes the secret, a timeout, and an unexpected exception. Assert that neither fake value appears in stdout, stderr, a captured exception, or the snapshot file. Assert that the `::add-mask::` line is printed under `GITHUB_ACTIONS=true` and not otherwise.
- **Client.** `httpx.MockTransport` with recorded responses. Tests assert the exact variables sent: update carries only changed fields, scope is a full replacement, create and update use their different list shapes, and a partially failed create is parsed.
- **Resolver.** Exact match with zero, one, and several hits, including names that differ only by case.
- **Integration**, marked `integration` and skipped unless dev credentials are set. It creates a uniquely named throwaway policy, then runs plan, apply, and check, expecting exit 0. It then changes the policy directly through the API, expects `check` to report tenant drift and `apply` to skip it, and expects `apply --overwrite-drift` to restore it. Last, it deletes the policy with `--allow-delete`. Delete archives with no documented restore, so names are unique per run.
- **Fixtures.** The first dev `capture` is scrubbed and becomes the fixture set for the normalizer and client tests.

## 14. Open items to settle in the dev tenant

The API reference does not settle these. Each is confirmed during implementation.

1. **Permission names.** Which permissions a service account needs to read, write, and change enforcement. Try with a narrow account and read the error.
2. **Read-side shapes.** What the API returns for an unscoped policy, an empty rule, and default surfaces. The first capture shows this before `normalize.py` is written. The same capture confirms the tool scope read type (only the agent one was checked) and whether `AgentCloudScopeMode` has values beyond `ONLY` and `ALL_EXCEPT`.
3. **Partial create failure format.** How the saved policy IDs appear in the error. If the error cannot be parsed, apply re-reads the tenant by exact name among custom policies and reports what it found.
4. **Duplicate policy names.** Whether the API rejects duplicates. Adoption and re-key assume nothing either way.
5. **Read-only role.** Whether the tenant can create a read-only service account for plan and check.
6. **`enforcementTypeAvailability`.** The policy read type has this field. It may limit which enforcement types a policy accepts, and may affect plan validation.
7. **Schema introspection.** Whether the endpoint allows introspection. If it does, a generated typed client becomes an option later.
8. **Baseline comparison fields.** Which read-side fields change on their own (`lastUpdatedAt` is excluded already) and so must stay out of the drift comparison. Settled from two captures taken a few minutes apart with no changes in between.
9. **Runner masking.** Whether GitHub consumes an `::add-mask::` line printed by the CLI without echoing it into the log. If the line is echoed, the masking is worse than none, and the CLI drops it.
10. **GitHub settings.** The behavior of environment deployment-branch restrictions, required reviewers, `workflow_dispatch` on non-default branches, and a branch-protection bypass limited to one bot, in your organization's setup. The section 12 settings are written from my understanding of GitHub and were not checked against its current documentation.

## 15. Deliverables for the example role

- `README.md` with a quickstart.
- `docs/` with a walkthrough of the workflow and a permissions page.
- `templates/policy.yaml`, a starter that is INACTIVE and MONITOR.
- Two or three sample policies in `policies/`, all INACTIVE and MONITOR, so a first apply is safe.
- `pytest` and `ruff` configured.
- `.github/CODEOWNERS`, `.github/dependabot.yml`, and a hash-locked requirements file, so the security settings in section 12 are in the repo and not only in the GitHub UI.
