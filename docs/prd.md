# PRD: Rubrik Agent Cloud policies as code

Date: 2026-11-30
Status: draft v0.3 (v0.2 resolved the drift, publication, ownership, and import questions. v0.3 adds the security requirements from the threat model.)
Owner: Rubrik. The project author owns the repo.
Companions: [design spec](superpowers/specs/2026-11-30-rac-policy-pipeline-design.md) (the how; this document is the what and why), [threat model](threat-model.md) (adversarial review)
Source: the project's initial planning write-up, since removed from the repository.

Targets in section 6 are proposals. Nothing here has been baselined or measured. Facts about the Graph API were checked against the public reference on 2026-11-30. Items that could not be verified are marked as such.

## 1. Summary

A working pipeline that manages Rubrik Agent Cloud custom policies as code through the public Graph API. A policy is a YAML file in a repo. CI deploys it when the change merges, a nightly check fails if the tenant stops matching the repo, and a generated snapshot lets other pipelines read each policy's state. The repo is also written to be read and copied as a reference for others.

## 2. Problem

As stated in the write-up:

- There is no repeatable way to define, deploy, and track policies. Changes made by hand have no review step and no history.
- CI cannot tell whether a policy is active, or whether it blocks or only monitors.
- Nothing shows when the tenant has drifted from what was intended.
- Now that the Graph APIs are public, there is no worked example of using them to write and publish policies.

## 3. Users

| User | Needs |
|---|---|
| Policy author | Write a rule in plain language, deploy it safely, see what landed. |
| Reviewer | See exactly what a change does. Weakenings (block to monitor, narrowing scope, turning a policy off, delete), escalations (monitor to block, widening scope), and every rule edit are called out. |
| Platform or DevOps engineer | Run it in CI, trust the exit codes, keep credentials out of the repo. |
| Reader or adopter | Understand the whole flow without prior Rubrik knowledge, and copy it without a footgun. |
| Release owner (later) | Gate a release on named policies being active and blocking. Not served until the gate ships. |

## 4. Goals and non-goals

### Goals

- **G1.** Custom policies are fully managed from the repo: create, update, delete.
- **G2.** The repo and the tenant stay provably in sync, and when they are not, CI says which side changed.
- **G3.** The state of every policy, built-ins included, is available in a file CI can read.
- **G4.** Safe by default. A new policy starts inactive and monitor-only, changes that weaken or escalate a policy and every rule edit are flagged, and destructive actions need an explicit flag. A change made in the tenant is never overwritten silently.
- **G5.** The data model leaves room for the gate and for policy testing, without building either.

### Non-goals for this release

- Deploying built-in policy settings or pack add/remove from the repo.
- Testing a policy against sample cases, and reports.
- The deployment gate and the rest of the CI/CD wrapper.
- Drafting policies from documents.
- `import`, which writes a policy folder from an existing tenant policy. Planned for a later release.
- Production rollout. The sample targets one non-production tenant.
- Publishing. The repo stays private through the initial build. The checklist for going public is in section 10, advisory C.

## 5. Requirements

Priority: P0 is required to ship this release. Later means planned for a follow-up release and not in the spec. P1 is proposed and not in the spec yet.

| ID | Requirement | Pri | Spec |
|---|---|---|---|
| R1 | `capture` writes a deterministic snapshot of every policy in the tenant, built-ins included, with status and enforcement. It never changes a policy's baseline. | P0 | §6, §8 |
| R2 | A custom policy is a folder with a `policy.yaml`. Invalid files, typos, and bad keys fail the load before anything runs. | P0 | §5 |
| R3 | `plan` shows create, recreate, adopt, re-key, update, delete, and unmanaged. WEAKENING, RULE CHANGED, and ESCALATION flags are on their own lines, weakenings first. | P0 | §9 |
| R4 | `apply` deploys the plan. Failed items do not stop the rest. The snapshot is written after every batch. | P0 | §10 |
| R5 | `check` exits non-zero on any difference and labels each update as a repo change, tenant drift, or both. | P0 | §9 |
| R6 | Policies the repo does not manage are never modified or deleted. Deletes need `--allow-delete`. | P0 | §3, §9 |
| R7 | Credentials come only from the environment. They never appear in the repo, in flags, or in output. | P0 | §11 |
| R8 | A sample GitHub Actions setup: plan on pull request, apply on merge, a manual apply-force workflow, nightly check. | P0 | §12 |
| R9 | README quickstart, a workflow walkthrough, a permissions page, a starter template, and safe sample policies. | P0 | §15 |
| R10 | Unit tests for planning, models, client, and resolver, plus an opt-in integration test against the dev tenant. | P0 | §13 |
| R11 | `apply` skips any managed policy that changed in the tenant since the pipeline last applied it, lists the diff, and exits 1. `--overwrite-drift` forces it. | P0 | §3, §9, §10 |
| R12 | An `import` command that turns an existing tenant custom policy into a `policies/<key>/` folder. | Later | §2 |
| R13 | Record repo provenance in the tenant audit trail on create. | P1 | not in spec |
| R14 | Every YAML file is read with `safe_load` under a size cap. `--env` is validated before it becomes a path. No workflow input is free text. | P0 | §5, §8, §12 |
| R15 | One output function scrubs secrets. Request and response bodies are never logged. A test forces every error path with a fake secret. | P0 | §10, §13 |
| R16 | CI is hardened: write credentials only reachable from `main`, review required on policy, state, workflow, and source paths, Actions pinned to commit SHAs, dependencies locked with hashes. | P0 | §12 |

## 6. Success measures (proposed)

| Measure | Target | How to check |
|---|---|---|
| Time to first deploy | A reader who has not seen the repo goes from clone to an INACTIVE policy deployed in a dev tenant in 30 minutes or less, using the README alone. | Watch one person try it. |
| Round-trip fidelity | After `apply`, `check` exits 0 on the first run, for every sample policy. | Integration test. |
| Safety | No test, and no integration run, ever modifies an unmanaged policy or deletes without the flag. | Unit and integration tests. |
| Drift detection | A manual change to a managed policy in the UI is flagged by the next `check`, labeled tenant drift. | Integration test. |
| Drift safety | With a tenant-side change present, `apply` without `--overwrite-drift` leaves that policy untouched and exits 1. With the flag, it restores the file's state. | Unit and integration tests. |
| Planner coverage | Every action and every WEAKENING, ESCALATION, and RULE CHANGED trigger has a table-driven test. | Test suite. |
| Review visibility | A PR that weakens a policy in any way the spec lists, or edits any rule field, produces a plan with the matching flag. Weakenings print before escalations. | Unit tests. |
| No secret in output | With a fake secret and token, no failure path prints either value to stdout, stderr, an exception, or the snapshot. | Unit tests (R15). |

Round-trip fidelity is the best single signal that the normalizer is right. A policy that deploys and then reports drift means the read and write shapes disagree.

## 7. Phasing

The implementation plan will detail the steps. The order below is the one I recommend, because it settles the open API questions before any write code exists.

1. **Read-only first.** Auth, client, and `capture` against the dev tenant. This settles spec open items 2, 6, and 7 (read-side shapes, `enforcementTypeAvailability`, introspection) and produces the fixtures the rest depends on. Exit when a scrubbed capture is committed as a fixture.
2. **Models and planner.** Pure code, driven by those fixtures. No tenant needed.
3. **Apply: create and update.** Against the dev tenant, using the unique-name throwaway policy. This is where the permission names get settled.
4. **Adopt, re-key, delete.** The riskiest paths last, once the happy path is proven.
5. **CI workflows and hardening.** Run them against the real repo. Set the GitHub environments, branch protection, CODEOWNERS, SHA pinning, and hashed dependencies from spec §12 before the first real policy lands. Check those settings against GitHub's current documentation (spec §14, item 10).
6. **Docs.** Written alongside, finished here, and tested by the first-deploy measure above.

## 8. Dependencies and assumptions

- A non-production tenant with Agent Cloud, and a service account that can create, update, and delete policies and change enforcement.
- At least one discovered agent and one discovered tool in that tenant. Scope resolution cannot be tested without them. **Unverified:** whether the dev tenant has any.
- A way to create a read-only service account for plan and check. **Unverified.**
- GitHub for CI, and Python 3.11 or later. Both are assumptions you did not object to.
- The Graph API stays stable. The reference has changelog and deprecations pages.

## 9. Risks

| # | Risk | Mitigation |
|---|---|---|
| 1 | The hand-written client breaks when the API changes. | The nightly check and integration run catch it early. Watch the API changelog. Revisit a generated client if the endpoint allows introspection. |
| 2 | Rules are judged by an LLM, so a successful deploy does not mean the policy behaves as intended. An active, blocking policy can merge with no behavior test. | Starter and samples are INACTIVE and MONITOR. WEAKENING, ESCALATION, and RULE CHANGED flags in every plan. Required review (advisory B). The testing layer is the long-term answer. |
| 3 | If no read-only role exists, pull-request plan jobs hold a write-capable secret, and a branch that edits `src/` could read it. | Settle spec open item 5 (read-only role) first. If no read-only role exists, run plan manually or behind an approval step. |
| 4 | The committed snapshot and the test fixtures hold tenant hostname, agent names, policy IDs, and rule text. Git history keeps every earlier version, so making this repo public later would expose them. | Keep the repo private. Publish a sanitized copy with fresh history. Checklist in advisory C. |
| 5 | Delete archives a policy, dismisses its alerts, and the reference documents no restore. | Explicit `--allow-delete` flag, available only through the manual apply-force workflow. Plan wording says what a delete does. Unique names in tests. |
| 6 | Snapshot lost or corrupted. Managed policies look unmanaged. | Nothing is deleted. Adoption by name rebuilds keys. Duplicate names stop with exit 2. |
| 7 | Someone edits a managed policy in the UI and a later merge reverts it. For a blocking policy changed during an incident, that matters. | R11. `apply` skips drifted policies unless `--overwrite-drift` is passed. The skipped policy keeps the run red until someone resolves it. |
| 8 | Someone copies the repo to production as is. Dev and prod would share identical enforcement. | Advisory G. Docs say dev only. |
| 9 | Permission names are unknown, so the permissions doc cannot be written up front. | Found by trial with a narrow account in phase 3. |
| 10 | Drift detection depends on the baseline in the snapshot. If someone hand-edits the snapshot or its commit is lost, drift can be missed or falsely raised. | The snapshot is marked generated and is never hand-edited. Losing it makes policies unmanaged, so adoption then needs `--overwrite-drift` for any policy that differs from its file. |
| 11 | A red run from skipped drift or deletes can become routine and get ignored. | The plan says which flag clears each skip, and the docs describe both ways to resolve drift. Revisit after real use if reds linger. |
| 12 | The snapshot decides which policies the pipeline may modify or delete, and anyone with repo write access can edit it. A bad edit could redirect a key at an unmanaged policy. The spec adds no code check for this. | Accepted for now. CODEOWNERS covers `state/`, so reviews are the control, and the snapshot bot's commit is the one unreviewed write. See the threat model (T3), which proposed an identity check before any write (S3). Revisit before production. |
| 13 | Anyone who can read the repo can read the rules and see what is detected. Today that is insiders. After the public release it is everyone, if real policies are published. | The publishing checklist covers data. Decide per policy whether its rule text is safe to publish. See the threat model (T16). |

## 10. Advisory points

These are things I'd settle early or watch. The first one changes the spec.

**A. Drift on apply: decided.** `apply` skips managed policies that changed in the tenant, lists the diff, and exits 1. `--overwrite-drift` forces it (R11, spec §9 and §10). Two things to know. The merge-triggered run will stay red until someone resolves each skip, either by running apply-force with the flag or by editing the file to match the tenant. That is intended, and risk 11 covers the chance it becomes routine. Also, if the snapshot is ever lost, the baselines go with it, so re-adopting a policy that differs from its file needs the flag.

**B. Require review on `policies/**`.** Merge is the only gate before a policy that may block goes live. Use CODEOWNERS plus branch protection so a policy change needs a named reviewer. The plan's flags are only useful if someone is required to read them. Rubrik owns the repo, so set this up on day one, before the first real policy lands. The spec now includes the full set of GitHub settings (§12), and the reviewer group is still unnamed.

**C. Publishing: decided to go public after the initial build. Plan the mechanism now.** Making this repo public would expose its full git history, and the history holds the tenant hostname, agent and tool names, policy IDs, and rule text from the snapshot and fixtures. Recommendation: keep this repo private and publish a sanitized copy with fresh history. Checklist for that day:
- Replace the snapshot and fixtures with invented data. Use a placeholder hostname and made-up agent names.
- Check docs, comments, workflow files, and test output for real hostnames, agent names, ticket numbers, and internal URLs.
- Run a secret scan over the whole tree and the new history before the first push.
- Decide the license, copyright holder, and any Rubrik branding, and go through whichever internal review applies to publishing. I don't know what that process is and haven't assumed a license.
- Check the README's Rubrik-product claims with whoever owns that messaging.
- Rotate the dev service account credentials if they were ever stored or printed anywhere.

I can write this into a `docs/publishing.md` once you want it.

**D. Start read-only.** Build `capture` first (phase 1). It settles four open items and gives every later step real fixtures, before any code that can change the tenant. Keep the raw capture out of git until it is scrubbed, since the fixtures are part of the publishing risk.

**E. Check the dev tenant now.** It needs at least one agent and one tool for scope tests, and a service account that can change enforcement. Finding out in phase 3 costs a day. Finding out now costs a login.

**F. `import`: decided, later release (R12).** Until it exists, bringing an existing custom policy under management means hand-writing a file with the same name, then letting adoption link it. The docs should say this plainly, since your first layer was capturing what's already there.

**G. Plan for per-environment differences before production.** One file states one final state, so dev and prod would carry the same enforcement. In practice a policy is often monitor-only in dev and blocking in prod. This release doesn't need it, but a prod rollout will. A per-environment overlay is the likely answer. Say in the docs that the sample is dev-only.

**H. Provenance in the audit trail (R13, verify first).** `createAgentCloudPolicies` accepts a `sourceDocumentName` that is recorded in the audit event. It is documented for policies drafted from a document, so using it for the repo path is a stretch. It would let an audit event point back at a file in the repo. It applies only on create, not update, so check it is worth it.

**I. Watch the API changelog.** The client is hand-written, so a field rename shows up as a failed run, not a compile error. Add the changelog and deprecations pages to the README's maintenance notes.

## 11. Open questions

Resolved:
- Drift on apply: skip and exit 1, `--overwrite-drift` to force. (R11)
- Public release: after the initial build, as a sanitized copy. (Advisory C)
- Owner: Rubrik, with the project author owning the repo.
- `import`: a later release. (R12)

Open:
1. Who reviews policy changes, as a named reviewer or CODEOWNERS group? The repo owner is known and the reviewer is not. (Advisory B)
2. Does the dev tenant have a discovered agent and tool, and can it issue a read-only service account? (Advisory E, risk 3)
3. The spec's eight open items (§14) stay open until the dev tenant answers them.

## 12. Traceability

The spec's sections map to this document as follows. §3 decisions to goals G1 to G4. §5 to R2. §6 to R1 and G3. §7 to the API dependencies. §8 to R1, R3, R4, R5. §9 to R3, R5, R6, R11. §10 to R4, R11. §11 to R7. §12 to R8. §13 to R10, R15. §12 also to R14, R16. §14 to the open questions and phasing. §15 to R9. §2 (out of scope) to R12.
