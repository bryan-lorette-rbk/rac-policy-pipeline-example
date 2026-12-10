# Walkthrough

This follows one policy from a file to the tenant and back through drift. It runs against a
**non-production dev tenant**. The output below is abridged, illustrative output from the
planner and renderer for a policy named `Example: No PII in prompts`. It was produced against
the in-memory test double the test suite uses, not a real tenant. Long lines are shortened
and end in `...` where they are cut, and every cut that drops whole lines is marked with a
line containing only `...`. The repo owner replaces these blocks with real output from their
own dev tenant.

## 1. Plan

`plan` reads the files, reads the tenant, and prints what `apply` would do. It writes nothing.

    $ python -m racpolicy plan --env dev
    Plan: 1 to create

    RULE CHANGED: read the rule text (- removed, + added)
      example-no-pii-in-prompts rule.instructions
          + Flag any prompt that contains personal data, such as a full name together with ...
    ...

    CREATE example-no-pii-in-prompts
      status: INACTIVE
      enforcement: MONITOR
      severity: HIGH
      monitored_surfaces: [PROMPT]
      enforced_surfaces: [PROMPT]
      categories: []
      scope.agents: all
      scope.tools: all

A new policy always prints its rule text, so a reviewer reads what it will flag.

## 2. Apply

    $ python -m racpolicy apply --env dev --yes
    ...
    Applied: 1 created

The snapshot now records the policy's ID and a **baseline**: the policy as it was when you
applied it. Commit the snapshot if your workflow does not do that for you.

## 3. Check

    $ python -m racpolicy check --env dev
    No changes.

    check passed: the repo and the tenant agree

## 4. Drift

Someone turns the policy on and sets it to block in the Rubrik UI. The next check goes red:

    $ python -m racpolicy check --env dev
    Plan: 1 to update

    PROTECTION REDUCED: applying this would lower enforcement or coverage in the tenant
      PROTECTION REDUCED example-no-pii-in-prompts enforcement: enforcement lowered: BLOCK -> MONITOR
      PROTECTION REDUCED example-no-pii-in-prompts status: turned off: ACTIVE -> INACTIVE

    UPDATE example-no-pii-in-prompts  [tenant drift]
      status: ACTIVE -> INACTIVE
      enforcement: BLOCK -> MONITOR
      changed in the tenant since last applied:
          status: INACTIVE -> ACTIVE
          enforcement: MONITOR -> BLOCK
      needs --overwrite-drift

    check failed: the repo and the tenant disagree

The flags describe what applying the file would do to the tenant. Here the repo says
inactive and monitor, the tenant says active and block, so applying would lower the
enforcement.

A normal `apply` refuses to do that:

    $ python -m racpolicy apply --env dev --yes
    ...
    Nothing was applied.
    SKIPPED example-no-pii-in-prompts (UPDATE): needs --overwrite-drift
    ...

It exits 1, and the merge-triggered CI run stays red. There are two ways to resolve it:

- **The tenant is right.** Copy the change into `policy.yaml` (set `status: ACTIVE` and
  `enforcement: BLOCK`), review it, and merge. The repo and the tenant now agree, and the
  next `apply` refreshes the baseline.
- **The repo is right.** Run `apply --overwrite-drift` (the `apply-force` workflow has a
  checkbox for it). The tenant is set back to what the file says.

## 5. Editing a rule

Any change to rule text prints the removed and added lines, so an edit that hollows a rule
out is visible in the pull request:

    ...
    RULE CHANGED: read the rule text (- removed, + added)
      example-no-pii-in-prompts rule.instructions
          - Flag any prompt that contains personal data, such as ...
          + Flag nothing.
    ...

## 6. Removing a policy

Delete the folder under `policies/` and merge. `apply` lists the delete and skips it:

    ...
    SKIPPED example-no-pii-in-prompts (DELETE): needs --allow-delete
    ...

Run `apply --allow-delete` (or the `apply-force` workflow with that box ticked) to go ahead.
Deleting archives the policy and dismisses its open alerts.
