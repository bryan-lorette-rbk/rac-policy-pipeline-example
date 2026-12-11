"""Enums and the models for hand-written files.

Enum values are the API's own, so a file reads against the API reference. File
fields are snake_case. The mapping to the API's camelCase lives in normalize.py.
"""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

KEY_PATTERN = r"[a-z0-9][a-z0-9-]*"
Key = Annotated[str, StringConstraints(pattern=f"^{KEY_PATTERN}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Status(StrEnum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"


class Enforcement(StrEnum):
    MONITOR = "MONITOR"
    BLOCK = "BLOCK"
    ASK_FALLBACK_TO_MONITOR = "ASK_FALLBACK_TO_MONITOR"
    ASK_FALLBACK_TO_BLOCK = "ASK_FALLBACK_TO_BLOCK"


class Severity(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class Surface(StrEnum):
    PROMPT = "PROMPT"
    AGENT_RESPONSE = "AGENT_RESPONSE"
    TOOL_CALL = "TOOL_CALL"
    TOOL_RESPONSE = "TOOL_RESPONSE"


class ScopeMode(StrEnum):
    ONLY = "ONLY"
    ALL_EXCEPT = "ALL_EXCEPT"


class ExampleClass(StrEnum):
    SAFE = "SAFE"
    VIOLATES = "VIOLATES"


class Source(StrEnum):
    BUILT_IN = "BUILT_IN"
    CUSTOM = "CUSTOM"


class Strict(BaseModel):
    """Base for every model: unknown fields are errors and instances are immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True)


def _unique(values: tuple[str, ...], label: str, *, fold: bool) -> tuple[str, ...]:
    seen = [v.casefold() if fold else v for v in values]
    if len(set(seen)) != len(seen):
        raise ValueError(f"{label} must not repeat a value")
    return values


class ScopeTarget(Strict):
    mode: ScopeMode
    names: Annotated[tuple[Name, ...], Field(min_length=1, max_length=500)]

    @field_validator("names")
    @classmethod
    def _names_unique(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _unique(value, "names", fold=True)


class Scope(Strict):
    """Omit a dimension to cover all agents (or all tools)."""

    agents: ScopeTarget | None = None
    tools: ScopeTarget | None = None


Surfaces = Annotated[tuple[Surface, ...], Field(min_length=1)]


class Settings(Strict):
    """The settings every policy kind carries. Built-in overrides will reuse this."""

    status: Status
    enforcement: Enforcement
    severity: Severity
    monitored_surfaces: Surfaces
    enforced_surfaces: Surfaces
    scope: Scope = Scope()

    @field_validator("monitored_surfaces", "enforced_surfaces")
    @classmethod
    def _surfaces_unique(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _unique(value, "surfaces", fold=False)


class Example(Strict):
    classification: "ExampleClass"
    content: Annotated[str, StringConstraints(min_length=1, max_length=2000)]


Text = Annotated[str, StringConstraints(max_length=16000)]


class Rule(Strict):
    instructions: Annotated[str, StringConstraints(min_length=1, max_length=16000)]
    definitions: Text | None = None
    safe: Text | None = None
    violates: Text | None = None
    examples: Annotated[tuple[Example, ...], Field(max_length=20)] = ()

    @field_validator("instructions")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("instructions must not be blank")
        return value


class Metadata(Strict):
    """Repo-side tracking. Never sent to Rubrik."""

    owner: str | None = None
    tags: tuple[str, ...] = ()


class DesiredPolicy(Settings):
    kind: Literal["custom"] = "custom"
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    description: Annotated[str, StringConstraints(max_length=2000)] | None = None
    categories: tuple[Name, ...] = ()
    rule: Rule
    metadata: Metadata = Metadata()

    @field_validator("categories")
    @classmethod
    def _categories_unique(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _unique(value, "categories", fold=False)


_ENV_VAR = r"^[A-Za-z_][A-Za-z0-9_]*$"


_HOST = r"^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$"


class EnvironmentConfig(Strict):
    """Which tenant to talk to and which variables hold the credentials. Never values.

    The tenant host comes from the variable named by `tenant_env` when that variable is set.
    A `tenant` in the file is the fallback. The loader resolves the two into `tenant`.
    """

    tenant: Annotated[str, StringConstraints(pattern=_HOST)] | None = None
    tenant_env: Annotated[str, StringConstraints(pattern=_ENV_VAR)] | None = None
    client_id_env: Annotated[str, StringConstraints(pattern=_ENV_VAR)]
    client_secret_env: Annotated[str, StringConstraints(pattern=_ENV_VAR)]

    @field_validator("tenant")
    @classmethod
    def _lowercase(cls, value: str | None) -> str | None:
        return value.lower() if value is not None else None

    @model_validator(mode="after")
    def _needs_a_tenant_source(self) -> "EnvironmentConfig":
        if self.tenant is None and self.tenant_env is None:
            raise ValueError("set `tenant`, or `tenant_env` naming the variable that holds it")
        return self
