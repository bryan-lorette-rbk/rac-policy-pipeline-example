"""Safe YAML reading and deterministic, atomic writing."""

import os
from pathlib import Path
from typing import Any

import yaml

from racpolicy.errors import ConfigError

POLICY_MAX_BYTES = 512 * 1024
ENVIRONMENT_MAX_BYTES = 16 * 1024
SNAPSHOT_MAX_BYTES = 32 * 1024 * 1024

_MERGE_TAG = "tag:yaml.org,2002:merge"


class _SafeLoader(yaml.SafeLoader):
    """SafeLoader that also rejects aliases, merge keys, and duplicate keys.

    Aliases are how a small file expands into a huge one, and duplicate keys
    silently drop data, so neither has a place in a policy file.
    """

    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise yaml.constructor.ConstructorError(
                None, None, "aliases are not allowed", self.peek_event().start_mark
            )
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            if key_node.tag == _MERGE_TAG:
                raise yaml.constructor.ConstructorError(
                    None, None, "merge keys are not allowed", key_node.start_mark
                )
            key = self.construct_object(key_node, deep=deep)
            try:
                if key in seen:
                    raise yaml.constructor.ConstructorError(
                        None, None, f"duplicate key {key!r}", key_node.start_mark
                    )
                seen.add(key)
            except TypeError:
                continue  # unhashable key: the parent class reports it
        return super().construct_mapping(node, deep=deep)


def _describe(error: yaml.YAMLError) -> str:
    problem = getattr(error, "problem", None) or str(error).splitlines()[0]
    mark = getattr(error, "problem_mark", None)
    return f"{problem} (line {mark.line + 1})" if mark else problem


def read_mapping(path: Path, max_bytes: int) -> dict[str, Any]:
    """Read a YAML file that must hold a non-empty mapping."""
    try:
        with path.open("rb") as handle:
            raw = handle.read(max_bytes + 1)
    except OSError as error:
        raise ConfigError(f"{path}: cannot read file ({error.strerror})") from None
    if len(raw) > max_bytes:
        raise ConfigError(f"{path}: file is larger than the {max_bytes} byte cap")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ConfigError(f"{path}: file is not valid UTF-8") from None
    try:
        data = yaml.load(text, Loader=_SafeLoader)
    except yaml.YAMLError as error:
        raise ConfigError(f"{path}: invalid YAML: {_describe(error)}") from None
    except RecursionError:
        raise ConfigError(f"{path}: YAML is nested too deeply") from None
    except (ValueError, AttributeError, OverflowError, TypeError) as error:
        raise ConfigError(
            f"{path}: invalid YAML: cannot read a value ({type(error).__name__})"
        ) from None
    if data is None:
        raise ConfigError(f"{path}: file is empty")
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: top level must be a mapping")
    return data


class _Dumper(yaml.SafeDumper):
    def ignore_aliases(self, data: Any) -> bool:
        return True


def _represent_str(dumper: yaml.SafeDumper, value: str) -> yaml.ScalarNode:
    style = "|" if "\n" in value else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


_Dumper.add_representer(str, _represent_str)


def dump_yaml(data: Any) -> str:
    """Dump plain data with stable key order and block style for multi-line text."""
    return yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=120)


def write_yaml(path: Path, data: Any, header: str = "") -> None:
    """Write YAML atomically. The dump happens first, so a failure changes nothing."""
    text = header + dump_yaml(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    try:
        temp.write_text(text, encoding="utf-8", newline="\n")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
