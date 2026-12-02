"""The canonical form of a policy. Both sides of every comparison are converted to it.

Canonical means: lists sorted and unique, empty text treated as missing, scope held
as IDs. Fields the server sets itself (lastUpdatedAt and the like) are not part of it,
so they can never show up as a difference.
"""

from pydantic import field_validator

from racpolicy.models import (
    Enforcement,
    Example,
    ScopeMode,
    Severity,
    Source,
    Status,
    Strict,
    Surface,
)


class CanonTarget(Strict):
    mode: ScopeMode
    ids: tuple[str, ...]

    @field_validator("ids")
    @classmethod
    def _sorted_unique(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(sorted(set(value)))


class CanonScope(Strict):
    agents: CanonTarget | None = None
    tools: CanonTarget | None = None

    @field_validator("agents", "tools")
    @classmethod
    def _no_empty_exclusion(cls, value: CanonTarget | None) -> CanonTarget | None:
        """ALL_EXCEPT with nothing to exclude covers everything, the same as no target."""
        if value is not None and value.mode is ScopeMode.ALL_EXCEPT and not value.ids:
            return None
        return value


class CanonRule(Strict):
    instructions: str
    definitions: str | None = None
    safe: str | None = None
    violates: str | None = None
    examples: tuple[Example, ...] = ()

    @field_validator("definitions", "safe", "violates")
    @classmethod
    def _blank_is_missing(cls, value: str | None) -> str | None:
        return value or None


class CanonPolicy(Strict):
    name: str
    description: str | None = None
    status: Status
    enforcement: Enforcement
    severity: Severity
    monitored_surfaces: tuple[Surface, ...]
    enforced_surfaces: tuple[Surface, ...]
    categories: tuple[str, ...] = ()
    rule: CanonRule | None = None
    scope: CanonScope = CanonScope()

    @field_validator("description")
    @classmethod
    def _blank_description(cls, value: str | None) -> str | None:
        return value or None

    @field_validator("monitored_surfaces", "enforced_surfaces", "categories")
    @classmethod
    def _sorted_unique(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(sorted(set(value)))


class LivePolicy(Strict):
    """A policy as it exists in the tenant."""

    id: str
    source: Source
    is_added_to_account: bool = True
    policy: CanonPolicy
