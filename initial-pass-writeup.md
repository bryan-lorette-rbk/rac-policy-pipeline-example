# Planning for Policy
This project is going to be to build a an example flow for programitcally writing policies in Rubrik Agent Cloud. The Graph APIs are now available to the public and they can be used to write and publish policies. 

## Graph Contracts

Built-in policies come from Rubrik in packs. Customers can change their settings but not their rule, and cannot delete them.
Custom policies are natural-language rules the customer writes, such as "flag any prompt that contains personal data". They can be created, edited and deleted.
Settings on a policy: status (on or off), enforcement (monitor, block, or ask a person first with a monitor or block fallback), severity, surfaces (prompts, agent responses, tool calls, tool responses), scope (all agents and tools, only some, or all except some) and categories.

### Queries · reads
Operation	What it does
agentCloudPolicies	List policies, filtered by status, enforcement, severity, source, category, framework, pack or name
agentCloudPolicy	Get one policy by ID
allAgentCloudPolicyCategories	List the category names a policy can use
agentCloudPolicyPacks	List built-in packs and whether the account has added each
agentCloudAgents, agentCloudTools	List discovered agents and tools. A policy's scope uses these IDs
allAgentCloudPolicyDrafts	Propose draft policies from a document (PDF, Word or text). Nothing is saved

### Mutations · writes
Operation	What it does
createAgentCloudPolicies	Create 1 to 100 custom policies
updateAgentCloudPolicies	Change 1 to 100 policies, sending only what changes. Also turns them on or off
deleteAgentCloudPolicies	Delete (archive) 1 to 100 custom policies
addAgentCloudPolicyPacks, removeAgentCloudPolicyPacks	Add or remove built-in packs

A typical custom policy: look up the agents and tools it covers, create it inactive and in monitor mode, check it, then turn it on or tighten it. To start from a compliance document, draft policies from it, have someone review them, then create the ones to keep.

## See what is there

```
# List a few policies
query {
  agentCloudPolicies(first: 5) {
    count
    nodes { id name status enforcementType severity source }
  }
}

# Find the policies in a pack, whether or not the account has added it
query {
  agentCloudPolicies(first: 100, filter: { packIds: ["[pack ID]"], subscriptions: [ADDED, NOT_ADDED] }) {
    nodes { id name isAddedToAccount }
  }
}

# Look up an agent and a tool to use in a scope
query {
  agentCloudAgents(first: 5, filter: { nameSearch: "[agent name]" }) { nodes { id name } }
  agentCloudTools(first: 5, filter: { nameSearch: "[tool name]" }) { nodes { id name } }
}
```

### Create and change policies
```
# Create an inactive, monitor-only custom policy
mutation {
  createAgentCloudPolicies(input: {
    policies: [{
      name: "No PII in prompts"
      status: INACTIVE
      enforcementType: MONITOR
      naturalLanguageRule: { instructions: "Flag prompts that contain personal data." }
    }]
  }) {
    results { index policyId isSuccessful errorType errorMessage }
  }
}

# Create a policy that only covers one agent, and every tool except one
mutation {
  createAgentCloudPolicies(input: {
    policies: [{
      name: "Finance agent: no card numbers"
      status: ACTIVE
      enforcementType: MONITOR
      naturalLanguageRule: { instructions: "Flag any response that contains a payment card number." }
      scope: {
        agents: { mode: ONLY, ids: ["[agent ID]"] }
        tools: { mode: ALL_EXCEPT, ids: ["[tool ID]"] }
      }
    }]
  }) {
    results { index policyId isSuccessful errorType errorMessage }
  }
}

# Turn a policy on
mutation {
  updateAgentCloudPolicies(input: { policies: [{ policyId: "[policy ID]", status: ACTIVE }] }) {
    results { index policyId isSuccessful errorType errorMessage }
  }
}

# Switch a policy to block on tool calls (needs the enforcement permission)
mutation {
  updateAgentCloudPolicies(input: {
    policies: [{
      policyId: "[policy ID]"
      enforcementType: BLOCK
      enforcedSurfaces: { values: [TOOL_CALL] }
    }]
  }) {
    results { index policyId isSuccessful errorType errorMessage }
  }
}

# Exclude an agent from a policy (this also closes the open alerts it makes moot)
mutation {
  updateAgentCloudPolicies(input: {
    policies: [{ policyId: "[policy ID]", scopeEdit: { agents: { exclude: ["[agent ID]"] } } }]
  }) {
    results { index policyId isSuccessful errorType errorMessage }
  }
}

# Delete (archive) a custom policy
mutation {
  deleteAgentCloudPolicies(input: { policyIds: ["[policy ID]"] }) {
    results { index policyId isSuccessful errorType errorMessage }
  }
}
```

### Packs and documents
```
# Add a pack
mutation {
  addAgentCloudPolicyPacks(input: { packIds: ["[pack ID]"] }) {
    packs { id displayName isAddedToAccount activeCount totalCount }
  }
}

# Draft policies from a compliance document (the content is the file, base64-encoded)
query {
  allAgentCloudPolicyDrafts(document: { content: "[base64 file]", contentType: PDF, filename: "ai-usage-policy.pdf" }) {
    name
    description
    enforcementType
    naturalLanguageRule { instructions }
  }
}
```

## Thoughts and Initial pass Raw

When I imagine the process of progromatically defining a policy I build it in layers. First I want to be able to manage existing policies. Have a capture of the policies I have in my environment, and have a file that can be read as part of CI/CD to detirmine if the policy is active or not, and if its blocking, or monitoring. 

Then I want to be able to define a policy and store its natural language, from there I want to be able to test if a policy will behave as I need it to. I want to be able to see if the policy will block a specific case and then generate a report on it that can be used to refine the policy. That is a long term want but building out this should account for that in design. 

I should be able to write my poilicy and commit to a repo, have that policy translated and captured. Have metadata on the policy for tracking, and that can be where we also store findings etc. 

We can pull in examples of working setups, and best practices. I want to keep this modular as we build. Python is fine

Thinking out loud: Define a policy -> Policy Deployed -> Capture Policy Def -> Meta data defined -> Set Policy blocking 

Tracking sheets and information. 

Really looking at a progromatic way to first deploy, then configure policies, long term refine them with testing and results parsing. And then have the CI/CD // DevOps experience around them. 