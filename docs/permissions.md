# Permissions

What the service account needs, and what happens without it.

The Graph API reference does not name the permissions for Agent Cloud policy operations.
This page records what was found by trying a narrow service account against the dev tenant
(see `docs/api-findings.md`, items 8 and 9). Fill in the table from those findings.

| Command | Operations | Needs |
|---|---|---|
| `capture`, `plan`, `check` | `agentCloudPolicies`, `agentCloudAgents`, `agentCloudTools`, `allAgentCloudPolicyCategories` | read access to Agent Cloud policies, agents, and tools |
| `apply` (create) | `createAgentCloudPolicies` | permission to create custom policies |
| `apply` (update) | `updateAgentCloudPolicies` | permission to edit policies |
| `apply` (enforcement) | `updateAgentCloudPolicies` with `enforcementType` | the enforcement permission, separately |
| `apply --allow-delete` | `deleteAgentCloudPolicies` | permission to delete custom policies |

`apply` sends only the fields that changed. A service account without the enforcement
permission can still deploy changes that leave enforcement alone, and only the policies that
change enforcement fail, with the API's own error text, which `apply` prints.

Authentication is the OAuth2 client credentials grant: a form-encoded `POST` to
`https://<tenant>/api/client_token` with `client_id`, `client_secret`, and
`grant_type=client_credentials`. The token is held in memory for one run and never written
to disk. See the [authentication reference](https://developer.rubrik.com/Rubrik-Security-Cloud-API/authentication/).
