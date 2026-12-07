"""Convert between the API's shapes, the file shapes, and the canonical form.

This is the one place that maps snake_case file fields to the API's camelCase.
"""

from typing import Any

from pydantic import ValidationError

from racpolicy.canon import CanonPolicy, CanonRule, CanonScope, CanonTarget, LivePolicy
from racpolicy.errors import ApiError
from racpolicy.models import DesiredPolicy, Example, Source
from racpolicy.output import scrub


class _Fields(Exception):
    """Failing field paths found below the top level. Carries paths only, no values."""

    def __init__(self, fields: list[str]) -> None:
        super().__init__("invalid fields")
        self.fields = fields


def _locations(error: ValidationError, prefix: str = "") -> list[str]:
    return [prefix + ".".join(str(part) for part in e["loc"]) for e in error.errors()]


def _is_id(value: Any) -> bool:
    """An identifier from the server: a non-empty string. Never coerced with str()."""
    return isinstance(value, str) and bool(value.strip())


def _target_from_api(raw: dict[str, Any] | None, name: str) -> CanonTarget | None:
    if not raw:
        return None
    ids = raw.get("ids")
    if ids is None:
        ids = []
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        # A string would otherwise be split into characters.
        raise _Fields([f"scope.{name}.ids"])
    try:
        return CanonTarget(mode=raw["mode"], ids=tuple(ids))
    except ValidationError as error:
        raise _Fields(_locations(error, f"scope.{name}.")) from None


def _rule_from_api(raw: dict[str, Any] | None) -> CanonRule | None:
    if raw is None:
        return None
    try:
        examples = tuple(
            Example(classification=item["classification"], content=item["content"])
            for item in raw.get("examples") or ()
        )
        return CanonRule(
            instructions=raw["instructions"],
            definitions=raw.get("definitions"),
            safe=raw.get("safe"),
            violates=raw.get("violates"),
            examples=examples,
        )
    except ValidationError as error:
        raise _Fields(_locations(error, "naturalLanguageRule.")) from None


def _failure(node: Any, error: Exception) -> ApiError:
    """An ApiError that names the policy and the failing fields, never server values.

    Exception text is left out on purpose: pydantic and Enum errors repr the server's
    value, which can hide a secret from scrub (repr doubles backslashes).
    """
    raw_id = node.get("id") if isinstance(node, dict) else None
    label = f"policy {raw_id if isinstance(raw_id, str) else '?'}"
    if isinstance(error, _Fields | ValidationError):
        found = error.fields if isinstance(error, _Fields) else _locations(error)
        fields = sorted(set(found))
        detail = "invalid fields: " + ", ".join(fields)
    elif isinstance(error, KeyError):
        detail = f"missing key {str(error.args[0])!r}" if error.args else "missing key"
    else:
        detail = type(error).__name__
    return ApiError(scrub(f"{label}: unexpected shape ({detail})"))


def canon_from_api(node: dict[str, Any]) -> CanonPolicy:
    try:
        scope = node.get("scope") or {}
        return CanonPolicy(
            name=node["name"],
            description=node.get("description"),
            status=node["status"],
            enforcement=node["enforcementType"],
            severity=node["severity"],
            monitored_surfaces=tuple(node["monitoredSurfaces"]),
            enforced_surfaces=tuple(node["enforcedSurfaces"]),
            categories=tuple(item["name"] for item in node.get("categories") or ()),
            rule=_rule_from_api(node.get("naturalLanguageRule")),
            scope=CanonScope(
                agents=_target_from_api(scope.get("agents"), "agents"),
                tools=_target_from_api(scope.get("tools"), "tools"),
            ),
        )
    except (KeyError, TypeError, AttributeError, ValidationError, _Fields) as error:
        raise _failure(node, error) from None


def live_from_api(node: dict[str, Any]) -> LivePolicy:
    policy = canon_from_api(node)
    try:
        try:
            source = Source(node["source"])
        except ValueError:
            raise _Fields(["source"]) from None
        raw_id = node["id"]
        if not _is_id(raw_id):
            raise _Fields(["id"])
        return LivePolicy(
            id=raw_id,
            source=source,
            is_added_to_account=bool(node.get("isAddedToAccount", True)),
            policy=policy,
        )
    except (KeyError, ValueError, ValidationError, _Fields) as error:
        raise _failure(node, error) from None


def canon_from_desired(desired: DesiredPolicy, scope: CanonScope) -> CanonPolicy:
    """The canonical form of a file, with its scope names already resolved to IDs."""
    rule = desired.rule
    return CanonPolicy(
        name=desired.name,
        description=desired.description,
        status=desired.status,
        enforcement=desired.enforcement,
        severity=desired.severity,
        monitored_surfaces=desired.monitored_surfaces,
        enforced_surfaces=desired.enforced_surfaces,
        categories=desired.categories,
        rule=CanonRule(
            instructions=rule.instructions,
            definitions=rule.definitions,
            safe=rule.safe,
            violates=rule.violates,
            examples=rule.examples,
        ),
        scope=scope,
    )


def _rule_input(rule: CanonRule) -> dict[str, Any]:
    item: dict[str, Any] = {"instructions": rule.instructions}
    for field in ("definitions", "safe", "violates"):
        value = getattr(rule, field)
        if value is not None:
            item[field] = value
    if rule.examples:
        item["examples"] = [
            {"classification": e.classification.value, "content": e.content} for e in rule.examples
        ]
    return item


def _scope_input(scope: CanonScope) -> dict[str, Any]:
    item: dict[str, Any] = {}
    for dimension in ("agents", "tools"):
        target = getattr(scope, dimension)
        if target is not None:
            item[dimension] = {"mode": target.mode.value, "ids": list(target.ids)}
    return item


def _values(items: tuple[Any, ...]) -> list[str]:
    return [getattr(item, "value", item) for item in items]


def create_input(policy: CanonPolicy) -> dict[str, Any]:
    """The create shape: plain lists, optional fields left out when empty."""
    if policy.rule is None:
        raise ValueError("a custom policy needs a rule")
    item: dict[str, Any] = {
        "name": policy.name,
        "status": policy.status.value,
        "enforcementType": policy.enforcement.value,
        "severity": policy.severity.value,
        "monitoredSurfaces": _values(policy.monitored_surfaces),
        "enforcedSurfaces": _values(policy.enforced_surfaces),
        "naturalLanguageRule": _rule_input(policy.rule),
    }
    if policy.description is not None:
        item["description"] = policy.description
    if policy.categories:
        item["categories"] = list(policy.categories)
    scope = _scope_input(policy.scope)
    if scope:
        item["scope"] = scope
    return item


def update_input(policy_id: str, live: CanonPolicy, want: CanonPolicy) -> dict[str, Any] | None:
    """The update shape: only what changed. Update keeps every field that is left out.

    A rule change sends the whole rule and a scope change sends the whole scope.
    Clearing needs an explicit empty value, never an omitted field.
    """
    item: dict[str, Any] = {"policyId": policy_id}
    if want.name != live.name:
        item["name"] = want.name
    if want.description != live.description:
        item["description"] = want.description or ""
    if want.categories != live.categories:
        item["categories"] = {"values": list(want.categories)}
    if want.monitored_surfaces != live.monitored_surfaces:
        item["monitoredSurfaces"] = {"values": _values(want.monitored_surfaces)}
    if want.enforced_surfaces != live.enforced_surfaces:
        item["enforcedSurfaces"] = {"values": _values(want.enforced_surfaces)}
    if want.enforcement != live.enforcement:
        item["enforcementType"] = want.enforcement.value
    if want.severity != live.severity:
        item["severity"] = want.severity.value
    if want.status != live.status:
        item["status"] = want.status.value
    if want.rule != live.rule and want.rule is not None:
        item["naturalLanguageRule"] = _rule_input(want.rule)
    if want.scope != live.scope:
        item["scope"] = _scope_input(want.scope)
    return item if len(item) > 1 else None
