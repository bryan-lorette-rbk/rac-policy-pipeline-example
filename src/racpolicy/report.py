"""Text for the end of an apply run."""

from collections import Counter

from racpolicy.apply import ApplyResult
from racpolicy.plan import Action

_PAST = {
    Action.CREATE: "created",
    Action.RECREATE: "recreated",
    Action.ADOPT: "adopted",
    Action.REKEY: "re-keyed",
    Action.UPDATE: "updated",
    Action.DELETE: "deleted",
}


def render_result(result: ApplyResult) -> str:
    done = Counter(outcome.action for outcome in result.outcomes if outcome.ok)
    parts = [f"{done[action]} {word}" for action, word in _PAST.items() if done[action]]
    lines = ["Applied: " + ", ".join(parts) if parts else "Nothing was applied."]
    if result.refreshed:
        lines.append(f"Refreshed {result.refreshed} snapshot baseline(s); no API call was needed.")
    for outcome in result.failed:
        lines.append(f"FAILED {outcome.key} ({outcome.action.value}): {outcome.message}")
    for skipped in result.skipped:
        item = skipped.item
        lines.append(f"SKIPPED {item.key} ({item.action.value}): {skipped.reason}")
    if result.skipped:
        lines.append("Skipped policies keep this run red until they are resolved. Either run apply")
        lines.append("with the flag named above, or change the repo so it matches the tenant")
        lines.append("(restore a removed file, or copy the tenant's change into the file).")
    return "\n".join(lines) + "\n"
