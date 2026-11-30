# Threat model: Rubrik Agent Cloud policy pipeline

Date: 2026-11-30
Status: draft v0.2. Disposition recorded in section 9.
Companions: [design spec](superpowers/specs/2026-11-30-rac-policy-pipeline-design.md), [PRD](prd.md)

This is an adversarial read of the design, not of the code, which does not exist yet. Section references (§) point to the spec. Anything that depends on a Rubrik or GitHub behavior I did not check is marked **unverified** and listed in section 7.

## 1. What is being protected

The pipeline's job is to make guardrails on AI agents match what the repo says. The worst outcomes are:

1. **A guardrail is weakened or turned off without anyone deciding to.** A policy that should block only monitors, is inactive, or no longer covers an agent. Nothing fails, and agents run unchecked.
2. **A guardrail is made so broad that agents stop working.** A blocking policy on every agent is an outage.
3. **Someone obtains the write credential.** With it they can do 1 and 2 directly, bypassing the repo.
4. **The repo and the tenant disagree and nobody can tell.** The pipeline then gives false assurance, and the later deployment gate would pass a release on false state.

| Asset | Why it matters |
|---|---|
| Policies in the tenant | They are the guardrails themselves. |
| Write service account | Can create, change, and delete custom policies. Per the API reference, built-in policies also accept status, enforcement, severity, surface, and scope changes, so this credential can switch off built-ins too, even though this pipeline never deploys them. |
| Read-only service account | Exposes policy rules, agent names, and tool names. |
| `state/*.snapshot.yaml` | Holds the key-to-ID map (which policies the repo may modify or delete) and the baseline (what counts as drift). It is a trust anchor. |
| Rule text | Describes exactly what is detected, which is a map for evasion. |
| CI workflows and dependencies | They run with the credentials. |

## 2. Adversaries

| Actor | Can do | Typical goal |
|---|---|---|
| **A. Careless or rushed author** | Open and merge PRs. | Not an attacker, but the most likely source of a bad change. Treat as an adversary for control design. |
| **B. Malicious or compromised repo writer** | Push branches, open PRs, edit workflows, run workflows. | Weaken a guardrail quietly, or reach a secret. |
| **C. Compromised dependency or Action** | Run code inside CI jobs. | Steal credentials, push to main. |
| **D. Tenant user with UI access** | Edit policies and create custom policies in the Rubrik UI. | Weaken a guardrail outside review, or break the pipeline. |
| **E. Owner of a discovered agent** | Name an agent anything. | Make a policy cover the wrong agent, or skip the right one. |
| **F. Anyone who reads the repo** (today: insiders, later: the public) | Read rules, names, IDs. | Learn how to evade detection. |
| **G. Whoever sends content through the agents** | Craft prompts and tool output. | Get a violation past the LLM judge. Outside this pipeline (T14). |

Out of scope: a compromised Rubrik tenant or platform, and a compromised developer laptop that holds a write credential.

## 3. Findings

Priority: **P0** fix in the spec or config before the first write to any tenant. **P1** before the first real (non-sample) policy, or before production. **P2** accept and monitor.

"Status" says whether the spec already covers it.

| ID | Threat | How it plays out | Pri | Status |
|---|---|---|---|---|
| T1 | **Weakening is not flagged.** | §9 flags escalations (INACTIVE to ACTIVE, move to BLOCK or ASK) and scope widening. Those are the changes that can break agents. The changes that remove protection are not flagged: ACTIVE to INACTIVE, BLOCK or ASK to MONITOR, scope narrowing, a surface removed, severity lowered. A reviewer skimming a plan sees nothing alarming for a PR that turns a blocking policy off. | P0 | **Gap in the spec** |
| T2 | **Rule text can be gutted with no flag.** | A PR changes `rule.instructions` to "Flag nothing" or to something vacuous. The enum-based risk flags never fire. The pipeline cannot judge whether a rule still does its job. | P0 | **Gap in the spec** |
| T3 | **The snapshot is editable and decides what the pipeline may touch.** | Anyone with repo write can edit `state/*.snapshot.yaml`. (a) Point a key at the ID of an unmanaged policy, and the next apply overwrites that policy. This breaks R6, "unmanaged policies are never modified". (b) Add a `key` to an unmanaged custom policy so deleting a file deletes it. (c) Set `baseline` equal to the live state to hide tenant drift. The bot commit bypasses branch protection (§12), so a bot-authored change is not reviewed either. | P0 | **Gap in the spec** |
| T4 | **Write secret reachable from a feature branch.** | `workflow_dispatch` can be run against any branch that contains the workflow. A branch with an edited workflow or edited `src/` runs with the apply environment's secrets unless the environment limits deployment branches. | P0 | Config, not in the spec |
| T5 | **Read-only secret reachable from any PR.** | §12 gives plan jobs a read-only secret on `pull_request`. For same-repo PRs the workflow file and `src/` come from the PR, so a PR can print or send the secret. Impact is read access to every policy rule and every agent and tool name. | P1 | Partly covered. §12 already requires read-only credentials. |
| T6 | **Review can be bypassed.** | Merge is the only gate before a policy that may block goes live. An admin can merge without review, the author can approve their own change, and there is no CODEOWNERS on `policies/`, `state/`, or `.github/`. | P0 | Config. PRD advisory B. |
| T7 | **Supply chain.** | A compromised `httpx`, `pydantic`, `typer`, `PyYAML`, or a GitHub Action referenced by tag runs inside the apply job with the write secret and a token that can push to main. Also, `yaml.load` instead of `safe_load` would run code from a file in a PR. | P0 | Not in the spec |
| T8 | **Inputs reach the shell and the filesystem.** | `--env` is free text that becomes a path (`environments/<env>.yaml`, `state/<env>.snapshot.yaml`), so `--env ../../x` reads outside the repo layout. If a workflow interpolates an input with `${{ inputs.x }}` inside `run:`, it becomes command injection. | P0 | Not in the spec |
| T9 | **Names are not identities.** | Scope uses agent and tool names. Agents are discovered automatically, so a rogue agent can be named like a real one. The resolver already fails on zero or several matches, which is good. The residual case: the real agent is not yet discovered or is renamed, and a lookalike is the only match. A policy scoped ONLY to it covers the wrong agent, or an ALL_EXCEPT excludes the wrong one. | P1 | Partly covered (exact match, fail on 0 or 2+) |
| T10 | **A tenant user changes a managed policy in the UI.** | Detected by the nightly `check` (§12), so up to about 24 hours with a weakened guardrail, and the only signal is a red badge. | P1 | Partly covered. Detection exists. Latency and alerting do not. |
| T11 | **A tenant user breaks the pipeline.** | Managed policies match by ID, so a duplicate name cannot break them. It can break adoption: a custom policy created in the UI with the name of a not-yet-deployed file makes that file's adoption ambiguous (exit 2), or, if it is the only match, gets adopted. An adopt that changes settings needs `--overwrite-drift`, so a lookalike with different settings makes the run skip and stay red. Drift on any managed policy does the same. These fail closed, but they are a cheap denial of service. | P2 | Accept. Fails safe. |
| T12 | **One merge can change everything.** | A single PR can edit up to hundreds of policy files. Deletes are gated by `--allow-delete`. Mass weakening is not gated. | P1 | **Gap in the spec** |
| T13 | **The write credential is broad, long-lived, and not revoked.** | Tokens last 12 to 24 hours and are never revoked after a run. The permission names are unknown, so least privilege is unproven. One account can disable guardrails across the tenant. | P1 | Partly covered (separate accounts per environment, token in memory only) |
| T14 | **Secrets in output.** | Logs, GraphQL error echoes, exception traces, `httpx` debug logging, and the plan posted as a job summary can all carry the token, the secret, or policy detail. | P0 | Covered in §10 and §11 in words. Needs a test. |
| T15 | **The snapshot commit-back is a write path to main.** | The apply job pushes to main with `contents: write`, even when the command failed (`if: always()`). A compromised step in that job could push more than `state/`. | P1 | Partly covered |
| T16 | **Rules are a map for evasion.** | Anyone who reads the repo learns exactly what is detected and which examples count as safe. Today that is insiders. After the public release it is everyone, if real policies are published. | P1 | PRD advisory C covers the data, not the rule text. |
| T17 | **Reviewed plan differs from applied plan.** | Reviewers approve the PR's plan, and apply recomputes at merge time (§10). The two can differ if the tenant or main moved in between. | P2 | Accept. Recomputing is the safer choice. Apply must log what it did. |
| T18 | **Evading the judge.** | Prompt injection, encoding tricks, or split payloads aim to pass a violation through the LLM judge. This is a property of the Rubrik product, not of the pipeline. | n/a | Out of scope, but shapes the testing layer. See section 6. |

## 4. What the design already handles

Worth keeping, and worth testing so they stay true:

- Unmanaged policies are never touched, and deletes need an explicit flag (R6). T3 is how this guarantee could be bypassed, which is why it is P0.
- Name resolution fails on zero or several matches, and uses exact matching, never substring search (§7).
- Drift blocks apply unless `--overwrite-drift` is passed (R11). A tenant-side weakening is not silently reverted or silently kept.
- `capture` never changes a baseline, so running it cannot hide drift (§6).
- Credentials come from the environment only, never flags or files, and dev and prod are separate accounts (§11).
- `apply` recomputes from live state and never trusts a saved plan (§10).
- Fork PRs get no secrets, so plan does not run for them (§12).
- Samples and the starter template are INACTIVE and MONITOR.

## 5. Proposed changes

### To the spec

| # | Change | Fixes | Pri |
|---|---|---|---|
| S1 | **Flag both directions.** Keep escalation flags (they warn of outages). Add weakening flags: ACTIVE to INACTIVE, BLOCK or ASK to MONITOR, scope narrowing (ONLY list shrinks, ALL_EXCEPT list grows, ALL to ONLY), a surface removed, severity lowered, a category removed. Label each class in the plan, for example `ESCALATION` and `WEAKENING`, and print weakenings first. | T1 | P0 |
| S2 | **Always flag rule text changes**, with the full before and after, as `RULE CHANGED`. The pipeline cannot judge a rule, so it makes sure a person reads it. | T2 | P0 |
| S3 | **Identity check before any write.** For every managed key, `apply` verifies that the live policy with the recorded ID exists, has source `CUSTOM`, and has a name equal to the baseline name or the file name. Otherwise it refuses with exit 2 and names the record. Also fail if two records share an ID or a key. | T3 | P0 |
| S4 | **Validate `--env`** against `^[a-z0-9][a-z0-9-]*$` and require the file to exist under `environments/`. Workflows pass inputs through `env:`, never inline `${{ }}` in `run:`. Workflow inputs are booleans and a fixed choice, never free text. | T8 | P0 |
| S5 | **Parser hygiene.** `yaml.safe_load` only, a size cap on each file, and a test that a file using a YAML tag to build an object is rejected. | T7 | P0 |
| S6 | **Circuit breaker.** `apply` refuses when it would weaken more than N policies, or change more than M in one run, unless `--allow-bulk` is passed. Start with N = 3 and M = 20 and adjust. | T12 | P1 |
| S7 | **Revoke the token at the end of every run.** The authentication page documents `DELETE /api/session` with the bearer token. Do it in a `finally`. | T13 | P1 |
| S8 | **Show what each scope name resolved to**: ID, discovery time, and authorization status. Flag any resolved agent or tool whose status is not authorized. | T9 | P1 |
| S9 | **Commit only `state/`.** The commit-back step checks that its diff touches nothing outside `state/` before pushing, and fails otherwise. | T15 | P1 |
| S10 | **Secret-scrubbing test.** Force an error on every code path (bad token, 401, GraphQL error, timeout) with a recognizable fake secret, and assert it never appears in output or in a captured exception. Never enable `httpx` debug logging. Mask the secrets with `::add-mask::` in the workflows. | T14 | P0 |
| S11 | **Alert on a red `check`**, not only a red badge, and run it more often than nightly (hourly is cheap, since it only reads). | T10 | P1 |

### To GitHub configuration (a checklist for day one)

- **Environments.** `dev-apply` holds the write secret, with deployment restricted to branch `main`. Apply-force requires a reviewer. Plan and check use a separate read-only environment. (T4, T5)
- **Branch protection on `main`.** Require a pull request, at least one approval from someone other than the last pusher, and no admin bypass except for the snapshot bot. (T6)
- **CODEOWNERS** covering `policies/`, `state/`, `environments/`, `src/`, and `.github/`, with a named owner group. (T3, T6)
- **Pin every Action to a full commit SHA**, lock dependencies with hashes (`pip install --require-hashes`), keep dependencies few, and turn on Dependabot. (T7)
- **Workflow permissions** default to read-only. Only the commit-back job gets `contents: write`. (T15)
- **Never use `pull_request_target` to check out and run PR code.** (T5)
- **Secret scanning and push protection** on. (T14, T16)

### To the PRD

Add the new requirements and risks for T1 to T3, add a "security" success measure (below), and add the checklist above to phase 5 (CI workflows).

Proposed measure: *a PR that weakens a policy in any of the ways in S1, or edits a rule, produces a plan with the matching flag. A snapshot edited to redirect a key to an unmanaged policy makes `apply` exit 2 before any write. Both are covered by tests.*

## 6. Notes for the testing layer (deferred)

T18 cannot be fixed in a deployment pipeline, but the testing layer you plan is the right place for it. Two requests for when it is designed:

- **Test cases should include adversarial variants**, not only clean positives: encoded or obfuscated payloads, content split across fields, instructions embedded in tool output, and "ignore the policy" phrasing. Store them with `classification: VIOLATES`.
- **`rule.examples` allows at most 20 items.** A realistic corpus is larger, so keep the full corpus in the policy folder's `tests/` directory and send only a curated subset in `examples`. This is another reason for the folder-per-policy layout.

## 7. Not verified

Each needs the dev tenant, the GitHub settings, or a check against Rubrik docs.

1. Whether the tenant supports a least-privilege or read-only role for service accounts (the PRD already lists this). It decides T5 and T13.
2. Whether `DELETE /api/session` works for a service account token. The documentation says it ends the session with a 204. I have not tried it.
3. What other values exist for an agent's or tool's authorization status. I saw only `AUTHORIZED` in a sample.
4. Whether the tenant offers an audit export, and whether policy changes appear in it with the actor. If so, alerting on changes that did not come from the pipeline's service account would catch T10 and T13 directly. Nothing I fetched said either way.
5. Exact GitHub behavior for the environment, branch-restriction, and `workflow_dispatch` settings in T4. This is how I understand them, and I did not check current GitHub documentation.
6. Whether branch protection allows a bypass for only the snapshot bot in your organization's setup.

## 8. Residual risk after these changes

- A reviewer who approves a bad rule or a weakening change. S1 and S2 make it hard to miss, and nothing stops a person from approving it.
- A tenant user who weakens a policy and is caught only at the next `check`. S11 shortens the window, and does not close it.
- An attacker who holds the write credential. S7 and least privilege reduce the window and the reach, and the credential still can do everything its role allows.
- A rule that passes review and fails against real attacks. Only the testing layer addresses this.

## 9. Disposition (2026-11-30)

The repo owner reviewed section 5. This records what the spec and PRD now do. Sections 3 and 5 are left as written, so the original reasoning stays visible.

| Change | Result | Where |
|---|---|---|
| S1 weakening flags | **Adopted.** WEAKENING and ESCALATION, printed weakenings first. | Spec §9 |
| S2 rule text always flagged | **Adopted.** RULE CHANGED with the full before and after. | Spec §9 |
| S3 identity check before any write | **Declined by the repo owner.** T3 is accepted as a known risk. The control is review: CODEOWNERS covers `state/`. The snapshot bot's commit is the one unreviewed write. Revisit before production. | Spec §6, PRD risk 12 |
| S4 validate `--env`, no free-text inputs | **Adopted.** | Spec §8, §12 |
| S5 parser hygiene | **Adopted.** `safe_load` and size caps. | Spec §5, §13 |
| S10 secret-scrubbing test | **Adopted.** Also adds `::add-mask::` under GitHub Actions. | Spec §10, §13 |
| GitHub configuration, P0 items (T4, T6, Action pinning and hashed dependencies from T7) | **Adopted** as required settings and repo files. | Spec §12, §15 |
| S6 circuit breaker, S7 token revocation, S8 resolved-name display, S9 commit only `state/`, S11 alert on red check | **Deferred.** P1, for the implementation plan. | none yet |

Two things changed since the first version:

- **T3 is now an accepted risk.** With S3 declined, a hand-edited snapshot can redirect a key at an unmanaged policy, and the next apply would modify or delete it. That contradicts requirement R6 ("unmanaged policies are never modified or deleted") for anyone who can edit `state/`. The PRD and spec say so, and the guarantee holds only as far as review does.
- **Two items need checking against real behavior**, and are listed in spec §14 as items 9 and 10: whether the runner consumes `::add-mask::` without echoing it, and the GitHub settings in this document.
