"""Find and validate the hand-written files under a repo root."""

import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from racpolicy.errors import ConfigError
from racpolicy.models import KEY_PATTERN, DesiredPolicy, EnvironmentConfig
from racpolicy.yamlio import ENVIRONMENT_MAX_BYTES, POLICY_MAX_BYTES, read_mapping

M = TypeVar("M", bound=BaseModel)

POLICY_FILE = "policy.yaml"


def validate_env_name(env: str) -> str:
    """The name becomes part of a file path, so it is checked before anything else."""
    if re.fullmatch(KEY_PATTERN, env) is None:
        raise ConfigError(
            f"invalid --env {env!r}: use lowercase letters, digits, and hyphens, "
            "starting with a letter or digit"
        )
    return env


def environment_path(root: Path, env: str) -> Path:
    return root / "environments" / f"{validate_env_name(env)}.yaml"


def snapshot_path(root: Path, env: str) -> Path:
    return root / "state" / f"{validate_env_name(env)}.snapshot.yaml"


def format_problems(error: ValidationError, label: str) -> list[str]:
    """One readable line per validation problem, with a hint for unquoted YAML scalars."""
    problems = []
    for item in error.errors():
        where = ".".join(str(part) for part in item["loc"]) or "(top level)"
        text = f"{label}: {where}: {item['msg']}"
        if item["type"] == "string_type":
            kind = type(item["input"]).__name__
            text += f" (YAML read {item['input']!r} as {kind}; wrap the value in quotes)"
        problems.append(text)
    return problems


def validate(model: type[M], data: dict[str, Any], label: str) -> M:
    try:
        return model.model_validate(data)
    except ValidationError as error:
        raise ConfigError(*format_problems(error, label)) from None


def load_environment(root: Path, env: str) -> EnvironmentConfig:
    path = environment_path(root, env)
    try:
        exists = path.is_file()
    except OSError as error:
        raise ConfigError(f"{path}: cannot be read ({error.strerror or error})") from None
    if not exists:
        raise ConfigError(f"environment file {path} does not exist")
    config = validate(EnvironmentConfig, read_mapping(path, ENVIRONMENT_MAX_BYTES), str(path))
    return _with_tenant(config, str(path))


def _with_tenant(config: EnvironmentConfig, label: str) -> EnvironmentConfig:
    """Resolve the tenant host: the named variable if it is set, otherwise the file's value."""
    name = config.tenant_env
    value = os.environ.get(name, "").strip() if name else ""
    if value:
        try:
            return EnvironmentConfig.model_validate({**config.model_dump(), "tenant": value})
        except ValidationError:
            # The value is not echoed: say which variable and what a host looks like.
            raise ConfigError(
                f"{label}: ${name} must be a bare host name such as my-org.my.rubrik.com "
                "(no https://, path or port)"
            ) from None
    if config.tenant is None:
        raise ConfigError(f"{label}: set the environment variable {name}, or `tenant` in the file")
    return config


def _duplicate_names(policies: dict[str, DesiredPolicy]) -> list[str]:
    by_name: dict[str, list[str]] = defaultdict(list)
    for key, policy in policies.items():
        by_name[policy.name.casefold()].append(key)
    return [
        f"policies {', '.join(sorted(keys))} share the name {policies[keys[0]].name!r}; "
        "names must be unique, ignoring case, because adoption matches by name"
        for keys in by_name.values()
        if len(keys) > 1
    ]


def load_policies(root: Path) -> dict[str, DesiredPolicy]:
    """Load policies/<key>/policy.yaml. Other files in a policy folder are ignored."""
    directory = root / "policies"
    if not directory.is_dir():
        raise ConfigError(f"{directory} does not exist; run from the repo root or pass --root")
    policies: dict[str, DesiredPolicy] = {}
    problems: list[str] = []
    try:
        folders = sorted(p for p in directory.iterdir() if p.is_dir())
    except OSError as error:
        raise ConfigError(f"{directory}: cannot be read ({error.strerror or error})") from None
    for folder in folders:
        key = folder.name
        if re.fullmatch(KEY_PATTERN, key) is None:
            problems.append(
                f"{folder}: folder name is not a valid key (lowercase letters, digits, hyphens)"
            )
            continue
        file = folder / POLICY_FILE
        try:
            exists = file.is_file()
        except OSError as error:
            problems.append(f"{file}: cannot be read ({error.strerror or error})")
            continue
        if not exists:
            problems.append(f"{folder}: missing {POLICY_FILE}")
            continue
        try:
            data = read_mapping(file, POLICY_MAX_BYTES)
            policies[key] = validate(DesiredPolicy, data, str(file))
        except ConfigError as error:
            problems.extend(error.problems)
    problems.extend(_duplicate_names(policies))
    if problems:
        raise ConfigError(*problems)
    return policies
