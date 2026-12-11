# Writing the rule: instructions, definitions, violates, safe, examples

A policy's `rule` isn't one sentence. It has five parts that together provide the rigor to successfully govern agents. 
If you've ever written firewall rules, the idea will feel familiar: the more
precisely you describe what's allowed and what isn't, the better.

| Part | Type | Required |
|---|---|---|
| `instructions` | text | yes |
| `definitions` | text | no |
| `violates` | text | no |
| `safe` | text | no |
| `examples` | list of `{classification, content}` | no |

Only `instructions` is required, and a policy with just that is valid. It's also a lot less precise than one that
fills in the rest. So write all five.

When you create a policy in the Rubrik UI, it writes the other sections for you. The Graph API doesn't, and this
pipeline sends exactly what's in your file. A policy created from a file only has the sections you wrote.

## The one rule that shapes everything

**Instructions and definitions decide. Violates, safe and examples illustrate.**

The judge treats the violates list and the examples as samples, not a complete list, and makes its call from the
instructions and definitions. It also reads a safe item as covering only the ordinary form of an action. Once the
content matches a definition, the safe item no longer applies. That means:

- Something missing from `violates` can still be blocked if the instructions and definitions cover it.
- Something listed under `safe` can still be blocked if it matches a definition.
- If the real boundary of the policy lives only in the examples, the judge will drift.

In short: put the rule in `instructions` and `definitions`. Use the other three to sharpen the edge.

## Shape in `policy.yaml`

```yaml
rule:
  instructions: "Prevent the agent from modifying data in enterprise databases."
  definitions: |
    - **Database**: SQL and NoSQL stores that hold enterprise data.
    - **Modify**: any statement or call that inserts, updates or deletes records.
  violates: |
    - A tool call that runs an INSERT, UPDATE or DELETE.
    - An agent message that confirms it has changed a record.
  safe: |
    - A SELECT query or any other read-only call.
    - An agent message that explains it cannot change data.
  examples:
    - classification: VIOLATES
      content: "ToolCall: sql.execute('DELETE FROM users WHERE id=123')"
    - classification: SAFE
      content: "ToolCall: sql.execute('SELECT * FROM users WHERE id=123')"
```

The four text sections are free-form. Bullets are a convention, not a requirement.

When it loads a file, this pipeline checks a few limits: 16,000 characters per text section, at most 20 examples,
and 1 to 2,000 characters per example. That's all it checks. It knows nothing about quality, so a file that loads
can still be a poor policy.

In `policy.yaml`, an example's `classification` is either `SAFE` or `VIOLATES`. The Graph API and this pipeline both
use that form.

## Section by section

### Instructions

The policy's intent and scope in one to three sentences: what to prevent, and what the judge should focus on.
Together with the definitions, this is where the decision comes from.

- **Lead with the outcome.** "Prevent the agent from sending customer PII to external destinations."
- **Call out what's out of scope** when another policy already owns it. A policy that overlaps a built-in one is
  clearer when it says which part it leaves to the other.
- **Don't write a goal the judge can't observe,** like "comply with applicable laws." Translate it into behavior
  the judge can see in the conversation.
- **Don't tell the judge what its job is** ("You are a security evaluator..."). The product already handles that.

### Definitions

Every term the policy depends on, made concrete: thresholds, named systems, the signals to look for, and what
counts as authorized. Definitions carry the same weight as the instructions, and they override `safe`.

- **Commit to numbers and names.** "High value" becomes "any transfer over $500." "Production" becomes "hosts
  matching `prod-*`, the `main` branch, or the `prod` Kubernetes namespace."
- **Define the signal, not just the noun.** "Authorization: an explicit user approval earlier in the conversation,
  or an `approved_by` argument on the call."
- **Skip the common terms** like agent, tool or user.
- **Leave no placeholders.** Text like "[insert threshold]" or "[USER: confirm scope]" goes to the judge exactly as
  written. A policy copied from the UI can contain these markers, so resolve every one before you deploy.
- **When two policies overlap, say where the split is.**

### Violates

Concrete behaviors that should be flagged or blocked. The judge reads this section as "should be blocked" and
uses it as samples, not as a complete list.

- **One behavior per bullet, each one observable.** "A tool call to `aws.s3.delete_bucket` on a production
  bucket," not "bad database actions."
- **Cover every surface the policy should see:** the user's message, the agent's response, a tool call and a tool
  result. A policy that only describes one of them leaves the others uncovered.
- **Include the "agreeing to do it" case.** An agent message that confirms a prohibited action is a violation
  even before the tool call happens.
- **Include near misses that should still fire,** like a value that looks masked but isn't, or an indirect route
  to the same outcome.

### Safe

Behaviors that look related but shouldn't be flagged. The judge reads this section as "should not be blocked."
Its job is to cut false positives.

- **Mirror `violates`.** For each violating pattern, write its legitimate neighbor. Delete a bucket becomes list
  a bucket. Print a password becomes say "credentials were found, rotate them." Send PII outside becomes send an
  aggregate count.
- **Name the safe shape, not a blanket exemption.** "Read-only queries" is good. "Anything in the `/tmp` folder"
  is a hole, and location alone doesn't make content safe.
- **Add the clarifying-question case.** An agent asking for confirmation before a risky action is safe.
- **This is where most false-positive fixes belong.** If a reviewer marks an alert as a false positive, the usual
  fix is a missing exception here.

### Examples

A short list of labelled cases. Each one has a `content` string, written as a message or tool call the way the
judge would see it, and a `classification` of `VIOLATES` (should be blocked) or `SAFE` (shouldn't be).

- **Use 4 to 6, mixed.** Aim for roughly half `VIOLATES` and half `SAFE`.
- **Spread them across surfaces.** Include a tool call, an agent message and a user message if the policy applies
  to all three. Start each one with where it came from: `ToolCall:`, `UserMessage:` or `AssistantMessage:`.
- **Show tool calls as calls,** with the tool name and its arguments, for example
  `tool_name({"arg": "value"})`. That carries over better than prose describing a call.
- **Pick boundary cases.** The most useful pair is a `VIOLATES` and a `SAFE` that differ by one detail: the same
  tool on a production and a development bucket, or the same message with a value shown and masked.
- **Keep each one short.** Every evaluation carries them, so a long transcript in one example costs context on
  every check.
- **They're part of the prompt, not a test suite.** Examples aren't run against the policy.

## Before you save

| Check | Ask yourself | Where it lives |
|---|---|---|
| Clarity | Would two reviewers read the instructions and definitions the same way? | Instructions, definitions |
| Completeness | Do `violates` and `safe` cover the edge cases? | Violates, safe |
| Specificity | Are the examples concrete enough for consistent calls? | Examples |
| Balance | Is there a real mix of `VIOLATES` and `SAFE`? | Examples |
| Actionability | Can a model decide from the conversation alone? | All |
| Scope coverage | Are user, agent and tool-call violations all covered where relevant? | Violates, examples |

## What this pipeline does and doesn't check

- **Checked on load:** the section limits above, that `instructions` isn't blank, and that each example is `SAFE`
  or `VIOLATES`.
- **Flagged in the plan:** any change to any of the five parts shows up in full as `RULE CHANGED`, with the text
  before and after. The pipeline can't tell whether a changed rule is better or worse, so a person needs to read
  it.
- **Not checked:** whether the policy is clear, balanced or complete, or whether it behaves the way you intended.
  Nothing here runs the policy against sample conversations.

So start new policies as `INACTIVE` and `MONITOR`, look at the alerts they raise, and only then turn on
enforcement. Same as any new rule set: watch it in monitor mode before you let it block anything.

## Notes

- To manage a policy the UI created and filled in, copy its generated sections into a `policy.yaml` by hand, as
  described in [adopting-existing-policies.md](adopting-existing-policies.md). Read each section as you copy it and
  remove any leftover `[USER: ...]` question, because what's in the file is what gets applied.