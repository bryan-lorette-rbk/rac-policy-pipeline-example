# API findings

This file is filled in when the repo owner runs the dev-tenant steps of Task 10 against the dev tenant. Nothing in it is a finding yet. Each item below is a question that is still open, with what to check and which spec item or task the answer settles.

## 1. Unscoped policy

Status: open, needs the dev tenant

Check what `scope` looks like in `raw-capture.json` for a policy with no scope (`{agents: null, tools: null}`, `{}`, or something else); this settles Task 7's normalizer, which already treats null, `{}`, and an `ALL_EXCEPT` with no IDs as the same.

## 2. Default surfaces

Status: open, needs the dev tenant

Check whether a policy created without surface lists has all four surfaces in `monitoredSurfaces` and `enforcedSurfaces`; this settles Task 7.

## 3. Tool scope shape

Status: open, needs the dev tenant

Check whether a tool's `id` is a string in `scope.tools.ids`, and whether `AgentCloudScopeMode` has values besides `ONLY` and `ALL_EXCEPT` (query `{ __type(name: "AgentCloudScopeMode") { enumValues { name } } }`); this settles Task 7.

## 4. Introspection

Status: open, needs the dev tenant

Check whether `{ __schema { queryType { name } } }` works, and if so note it as an option for later; this settles spec item 7.

## 5. enforcementTypeAvailability

Status: open, needs the dev tenant

Check which values `status` takes and whether any policy shows an enforcement type as not available; this settles spec item 6, and if any type can be unavailable the repo owner must decide the planner rule before work continues.

## 6. Stable comparison

Status: open, needs the dev tenant

Run `capture` twice a few minutes apart with no changes and compare the `policy:` blocks, since any difference means a server-set field leaked into the canonical form and must be dropped in `canon_from_api`; this settles Task 7 and spec item 8.

## 7. Duplicate names

Status: open, needs the dev tenant

Create two custom policies with the same name through the API, note whether the second is rejected, then archive both; this settles spec item 4.

## 8. Permissions

Status: open, needs the dev tenant

Create a service account with the narrowest role possible and try `capture`, then a create, then an enforcement change, recording the exact error text for each denial and the role that works; this settles spec item 1 and feeds `docs/permissions.md` in Task 18.

## 9. Read-only role

Status: open, needs the dev tenant

Check whether the tenant can issue a service account that can run `capture` but not create, because that decides whether plan jobs can run safely on pull requests; this settles spec item 5 and spec section 12.

## 10. Partial create failure

Status: open, needs the dev tenant

If one can be provoked (101 policies where one is invalid), record how the saved IDs appear in the error; this settles spec item 3, and is a nice-to-know because apply re-lists the tenant.

## 11. Token revocation

Status: open, needs the dev tenant

Check whether `DELETE /api/session` with the bearer token returns 204 for a service account token; this settles threat model S7, which is deferred.
