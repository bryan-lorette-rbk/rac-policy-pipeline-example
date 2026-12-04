# Adopting policies you already have

`capture` records every policy in the tenant, including custom policies someone created in
the Rubrik UI. They show up as **unmanaged**: the repo never modifies or deletes them.

## Bring one under management

An `import` command that writes the `policy.yaml` for you is **not built yet**. Until it
exists, adopt a policy by hand:

1. Run `capture` and note the policy's name exactly as the tenant shows it.
2. Create `policies/<key>/policy.yaml` from `templates/policy.yaml`. Set `name` to that exact
   name (case is ignored), and copy its status, enforcement, severity, surfaces, scope, and
   rule text into the file.
3. Run `plan`. The policy appears as `ADOPT`. If your file differs from the tenant in any
   setting, the plan lists each difference and says `needs --overwrite-drift`, because the
   pipeline has never seen those settings. If you copied everything correctly there are no
   differences and adoption writes nothing to the tenant.
4. Run `apply`. The snapshot now records the key and a baseline, and the policy is managed.

## What can go wrong

- Two custom policies with the same name: adoption stops with exit 2 and lists both IDs.
  Rename one in the Rubrik UI.
- A built-in policy with the same name: adoption stops with exit 2. Built-ins cannot be
  adopted or deployed. Choose a different name.
- If you lose the snapshot, managed policies look unmanaged and nothing is deleted. The next
  `apply` re-adopts them by name, and any whose settings differ from their file need
  `--overwrite-drift`.
