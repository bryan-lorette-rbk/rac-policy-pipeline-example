# Rubrik Agent Cloud Policy Pipeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a Python CLI and a sample GitHub Actions setup that manage Rubrik Agent Cloud custom policies as code: `capture`, `plan`, `apply`, and `check`.

**Architecture:** Hand-written policy folders (`policies/<key>/policy.yaml`) are the desired state. A generated snapshot (`state/<env>.snapshot.yaml`) holds the key-to-ID mapping, ownership, and a per-policy baseline used to detect tenant drift. `plan.py` is a pure function over (desired, live, snapshot). `client.py` is the only module that knows GraphQL. `apply.py` executes a plan in batches and rewrites the snapshot after every batch.

**Tech Stack:** Python 3.11+, `httpx`, Pydantic v2, `typer`, PyYAML, `pytest`, `ruff`, `uv` (for hash-locked requirements), GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-11-30-rac-policy-pipeline-design.md` (v3). Companions: `docs/prd.md`, `docs/threat-model.md`. Read the spec first; this plan argues from it.

## Global Constraints

Every task's requirements include this section. Values are copied from the spec.

- Python 3.11 or later. Stack: `httpx`, Pydantic v2, `typer`, PyYAML. Hand-written client, no schema codegen.
- Policy keys: lowercase letters, digits, and hyphens (`^[a-z0-9][a-z0-9-]*$`). The folder name is the key and `policy.yaml` does not repeat it.
- Every Pydantic model uses `extra="forbid"`.
- Every YAML file is read with the safe loader only, so a file cannot construct objects. Size caps: 512 KiB for `policy.yaml`, 16 KiB for an environment file, 32 MiB for the snapshot. A file over its cap is rejected before it is parsed.
- `--env` must match `^[a-z0-9][a-z0-9-]*$` and `environments/<env>.yaml` must exist. Anything else exits 2 before any file is read.
- Exit codes: 0 success. 1 differences found by `check`, a failed item in `apply`, or a policy `apply` skipped (a delete without `--allow-delete`, or drift without `--overwrite-drift`). 2 invalid files, an invalid `--env`, name resolution failure, unknown category, snapshot or tenant mismatch, or an auth error.
- Auth: `POST https://<tenant>/api/client_token`, form-encoded, `client_id`, `client_secret`, `grant_type=client_credentials`. GraphQL: `POST https://<tenant>/api/graphql` with `Authorization: Bearer <token>`. A non-empty GraphQL `errors` array is a failure even on HTTP 200.
- Credentials come only from the environment, never from flags or files. `environments/<env>.yaml` holds the tenant hostname and the names of the credential variables only.
- Create, update, and delete take 1 to 100 items per call. Each item succeeds or fails on its own.
- Name resolution uses the `names` filter (exact, ignoring case) and never `nameSearch`.
- Adoption matches `CUSTOM` policies only. A built-in name match, or more than one match, exits 2.
- Create takes plain lists for `categories`, `monitoredSurfaces`, `enforcedSurfaces`. Update takes `{values: [...]}` wrappers for the same fields. Update keeps omitted fields. A rule update replaces the whole rule. Scope is always sent as a full `scope`, never `scopeEdit`.
- Delete archives the policy, dismisses its alerts, and the API reference documents no restore. Built-in policies are never deleted or deployed.
- Every line the CLI prints goes through one scrubbing function. The client never logs request or response bodies. The `httpx` and `httpcore` loggers are pinned at WARNING. Under GitHub Actions the CLI prints `::add-mask::` for the access token.
- Workflow inputs are booleans only. No step interpolates `${{ inputs.* }}` or other event data inside a script. Every Action is pinned to a full commit SHA. Python dependencies are installed with `pip install --require-hashes`.
- The starter template and every sample policy are `INACTIVE` and `MONITOR`.
- Plain, readable code: no abstractions the spec does not call for. Match the surrounding style: short docstrings, no commented-out code.

## Review Focus

These are the inputs the spec implies but does not spell out. Each one has a test in the task that owns the code.

1. **Unquoted YAML scalars.** `name: 2026-01-01`, `name: yes`, `name: 012` parse as a date, a bool, an int. Expected: a clear error that names the file and field and tells the author to quote the value. (Task 4)
2. **Empty, BOM, CRLF, or non-mapping files.** An empty `policy.yaml`, a UTF-8 BOM, Windows line endings, or a top-level list. Expected: BOM and CRLF load normally; empty and non-mapping files exit 2 naming the file. (Tasks 2 and 4)
3. **Names that differ only by case or Unicode form.** Two policy files named `PII` and `pii`; an agent named `Finance Assistant` written as `finance assistant`. Expected: duplicate policy names are rejected at load; scope names match the tenant's exact name ignoring case; a name matching two agents fails and lists both IDs. (Tasks 4 and 7)
4. **A run killed or failing between batches.** 101 new policies, the second create call fails or the process dies. Expected: the first 100 are already in the snapshot on disk, and re-running apply creates only the remaining one. (Task 14)
5. **A hand-edited or corrupt snapshot.** A bad `key`, a record with a `key` and no `baseline`, a wrong tenant, a duplicate ID. Expected: exit 2 with one readable message per problem, never a traceback. (Tasks 9 and 15)

## File Structure

```
pyproject.toml                 # dependencies, pytest and ruff config
requirements.lock              # generated: hash-locked runtime deps
requirements-dev.lock          # generated: hash-locked runtime + dev deps
src/racpolicy/
  __init__.py
  __main__.py                  # python -m racpolicy
  yamlio.py                    # safe YAML read, deterministic atomic write
  models.py                    # enums, Settings, DesiredPolicy, EnvironmentConfig
  loader.py                    # --env validation, load policies and environments
  output.py                    # scrubbing, emit(), ::add-mask::, logger pinning
  client.py                    # token + GraphQL transport + the API operations
  canon.py                     # canonical policy form and LivePolicy
  resolve.py                   # scope names -> IDs, category validation
  normalize.py                 # API shape and file shape <-> canonical form
  snapshot.py                  # snapshot models, read/write, capture merge
  flags.py                     # WEAKENING / RULE CHANGED / ESCALATION
  plan.py                      # pure: desired + live + snapshot -> Plan
  apply.py                     # executes a Plan, rewrites the snapshot per batch
  render.py                    # plan and outcome text
  cli.py                       # capture | plan | apply | check
tests/                         # one test module per source module, plus fakes
policies/                      # sample policies (INACTIVE + MONITOR)
environments/dev.yaml
state/                         # generated snapshot lives here
templates/policy.yaml
scripts/capture_fixture.py     # dev tool: raw capture, scrubbed into a fixture
.github/                       # workflows, CODEOWNERS, dependabot
docs/                          # walkthrough, permissions, security setup
README.md
```

`canon.py` is a split from the spec's file list: the canonical form is used by six modules, so it gets its own small file instead of living inside `models.py` or `snapshot.py`.

---
## Task Index

| # | Deliverable |
|---|---|
| 1 | Project scaffold, hash-locked dependencies, error types |
| 2 | Safe YAML read, deterministic atomic write |
| 3 | Models for hand-written files |
| 4 | `--env` validation and the file loader |
| 5 | Secret-scrubbing output |
| 6 | GraphQL client |
| 7 | Canonical policy form and API normalization |
| 8 | Name resolution and the in-memory fake tenant |
| 9 | Snapshot and the `capture` command |
| 10 | Dev-tenant checkpoint: scrubbed fixture, settle the open API items (needs the tenant) |
| 11 | Plan flags (WEAKENING, RULE CHANGED, ESCALATION) |
| 12 | The planner |
| 13 | Plan rendering |
| 14 | `apply` (extends the fake tenant with the write side) |
| 15 | `plan`, `check`, and `apply` commands |
| 16 | Opt-in integration test |
| 17 | GitHub Actions workflows and repo security files |
| 18 | Template, samples, README, and docs |

Run every command from the repo root with the virtualenv from Task 1 active. Commit messages are shown without attribution trailers; add whichever your tooling requires.

---

### Task 1: Project scaffold, locked dependencies, error types

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `src/racpolicy/__init__.py`, `src/racpolicy/errors.py`
- Create: `tests/__init__.py`, `tests/test_errors.py`
- Generate: `requirements.lock`, `requirements-dev.lock`

**Interfaces:**
- Consumes: nothing.
- Produces: `racpolicy.errors.PipelineError(*problems: str)` with `.problems: list[str]`; subclasses `ConfigError` and `ApiError`. The CLI turns any `PipelineError` into exit code 2, printing one line per problem.

- [ ] **Step 1: Create the project files**

```toml file=pyproject.toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "racpolicy"
version = "0.1.0"
description = "Manage Rubrik Agent Cloud custom policies as code"
requires-python = ">=3.11"
dependencies = [
    "httpx>=0.29,<1",
    "pydantic>=2.14,<3",
    "typer>=0.29,<1",
    "PyYAML>=6.0.4,<7",
]

[project.optional-dependencies]
dev = [
    "pytest>=9.2,<10",
    "ruff>=0.17,<1",
]

[project.scripts]
racpolicy = "racpolicy.cli:app"

[tool.setuptools.packages.find]
where = ["src"]

[tool.pytest.ini_options]
pythonpath = ["src"]
testpaths = ["tests"]
markers = ["integration: talks to a real dev tenant; skipped unless credentials are set"]

[tool.ruff]
line-length = 100
target-version = "py311"
src = ["src", "tests"]

[tool.ruff.lint]
select = ["E", "F", "I", "B", "UP", "SIM"]
```

```text file=.gitignore
.venv/
__pycache__/
*.pyc
.pytest_cache/
.ruff_cache/
*.egg-info/
*.tmp
# Raw captures hold real tenant data. Only scrubbed fixtures are committed.
.local/
```

```python file=src/racpolicy/__init__.py
"""Manage Rubrik Agent Cloud custom policies as code."""
```

```python file=tests/__init__.py

```

- [ ] **Step 2: Generate the hash-locked requirements and create the virtualenv**

```bash
uv pip compile pyproject.toml --universal --generate-hashes --python-version 3.11 -o requirements.lock
uv pip compile pyproject.toml --extra dev --universal --generate-hashes --python-version 3.11 -o requirements-dev.lock
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python --require-hashes -r requirements-dev.lock
source .venv/bin/activate
```

Expected: both lock files exist, every package has `--hash=` lines, and the install succeeds. `uv` is a developer convenience only. CI installs the committed lock files with `pip install --require-hashes`.

- [ ] **Step 3: Write the failing test**

```python file=tests/test_errors.py
from racpolicy.errors import ApiError, ConfigError, PipelineError


def test_pipeline_error_keeps_each_problem():
    error = ConfigError("a is bad", "b is bad")
    assert error.problems == ["a is bad", "b is bad"]
    assert str(error) == "a is bad; b is bad"


def test_subclasses_are_pipeline_errors():
    assert isinstance(ConfigError("x"), PipelineError)
    assert isinstance(ApiError("x"), PipelineError)
```

- [ ] **Step 4: Run it and confirm it fails**

Run: `python -m pytest tests/test_errors.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'racpolicy.errors'`

- [ ] **Step 5: Write the implementation**

```python file=src/racpolicy/errors.py
"""Errors the CLI turns into exit code 2."""


class PipelineError(Exception):
    """A problem the operator can fix. Carries one message per problem."""

    def __init__(self, *problems: str) -> None:
        super().__init__("; ".join(problems))
        self.problems = list(problems)


class ConfigError(PipelineError):
    """Invalid files, a bad --env, a name that does not resolve, a snapshot mismatch."""


class ApiError(PipelineError):
    """The Graph API refused or failed a request, including authentication."""
```

- [ ] **Step 6: Run the tests and lint**

Run: `python -m pytest -q && ruff check src tests`
Expected: `2 passed`, `All checks passed!`

- [ ] **Step 7: Commit**

```bash
git add pyproject.toml .gitignore requirements.lock requirements-dev.lock src tests
git commit -m "Add project scaffold, hash-locked dependencies, and error types"
```

---

### Task 2: Safe YAML read and deterministic atomic write

**Files:**
- Create: `src/racpolicy/yamlio.py`
- Test: `tests/test_yamlio.py`

**Interfaces:**
- Consumes: `racpolicy.errors.ConfigError`.
- Produces:
  - Constants `POLICY_MAX_BYTES = 512 * 1024`, `ENVIRONMENT_MAX_BYTES = 16 * 1024`, `SNAPSHOT_MAX_BYTES = 32 * 1024 * 1024`.
  - `read_mapping(path: Path, max_bytes: int) -> dict[str, Any]`. Raises `ConfigError` (message starts with the path) for: unreadable file, over the cap (checked before parsing), invalid UTF-8, invalid YAML, aliases, duplicate keys, merge keys, non-safe tags, nesting too deep, empty file, non-mapping top level. A UTF-8 BOM and CRLF line endings load normally.
  - `dump_yaml(data: Any) -> str` and `write_yaml(path: Path, data: Any, header: str = "") -> None`. Data must be plain (dict, list, str, int, float, bool, None). Output is deterministic: key order kept, multi-line strings in block style. The write goes to a temp file and is renamed into place, so a failed dump never damages an existing file.

- [ ] **Step 1: Write the failing tests**

```python file=tests/test_yamlio.py
import pytest
import yaml

from racpolicy.errors import ConfigError
from racpolicy.yamlio import dump_yaml, read_mapping, write_yaml


def put(tmp_path, content, name="f.yaml"):
    path = tmp_path / name
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    return path


def test_reads_a_mapping(tmp_path):
    path = put(tmp_path, "a: 1\nb:\n  - x\n  - y\n")
    assert read_mapping(path, 1000) == {"a": 1, "b": ["x", "y"]}


def test_utf8_bom_and_crlf_load_normally(tmp_path):
    path = put(tmp_path, b"\xef\xbb\xbfa: 1\r\nb: two\r\n")
    assert read_mapping(path, 1000) == {"a": 1, "b": "two"}


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("", "empty"),
        ("# only a comment\n", "empty"),
        ("- a\n- b\n", "mapping"),
        ("a: 1\na: 2\n", "duplicate key"),
        ("x:\n  k: 1\n  k: 2\n", "duplicate key"),
        ("a: &x [1]\nb: *x\n", "aliases"),
        ("a: !!python/object/apply:os.system ['echo hi']\n", "invalid YAML"),
        ("a: [1\n", "invalid YAML"),
        ("<<: {x: 1}\n", "merge keys"),
        ("a: 2001-13-45\n", "invalid YAML"),
        ("a: !!int abc\n", "invalid YAML"),
        ("a: !!float abc\n", "invalid YAML"),
        ("a: !!timestamp nope\n", "invalid YAML"),
    ],
)
def test_rejects_unsafe_or_unusable_files(tmp_path, text, fragment):
    path = put(tmp_path, text)
    with pytest.raises(ConfigError) as error:
        read_mapping(path, 1000)
    message = str(error.value)
    assert str(path) in message
    assert fragment in message


def test_rejects_an_integer_with_too_many_digits(tmp_path):
    path = put(tmp_path, "a: " + "1" * 5000 + "\n")
    with pytest.raises(ConfigError) as error:
        read_mapping(path, 10_000)
    assert str(path) in str(error.value)
    assert "invalid YAML" in str(error.value)


def test_rejects_deep_nesting(tmp_path):
    path = put(tmp_path, "[" * 5000 + "]" * 5000)
    with pytest.raises(ConfigError, match="nested too deeply"):
        read_mapping(path, 100_000)


def test_rejects_a_file_over_the_cap_before_parsing(tmp_path):
    path = put(tmp_path, "a: [" * 100)
    with pytest.raises(ConfigError, match="larger than the 50 byte cap"):
        read_mapping(path, 50)


def test_rejects_invalid_utf8(tmp_path):
    path = put(tmp_path, b"a: \xff\xfe\n")
    with pytest.raises(ConfigError, match="not valid UTF-8"):
        read_mapping(path, 1000)


def test_missing_file_is_a_config_error(tmp_path):
    with pytest.raises(ConfigError, match="cannot read"):
        read_mapping(tmp_path / "nope.yaml", 1000)


def test_write_is_deterministic_and_round_trips(tmp_path):
    data = {
        "z": "last",
        "a": "line one\nline two\n\n  indented",
        "u": "ünï",
        "n": None,
        "e": {},
        "l": ["x", "y"],
    }
    path = tmp_path / "out" / "f.yaml"
    write_yaml(path, data, header="# generated\n")
    first = path.read_bytes()
    write_yaml(path, data, header="# generated\n")
    assert path.read_bytes() == first
    assert first.startswith(b"# generated\n")
    assert list(yaml.safe_load(first)) == list(data)
    assert read_mapping(path, 10_000) == data
    assert list(path.parent.glob("*.tmp")) == []


def test_a_failed_dump_leaves_the_existing_file_alone(tmp_path):
    path = put(tmp_path, "keep: me\n")
    with pytest.raises(yaml.YAMLError):
        write_yaml(path, {"bad": object()})
    assert path.read_text() == "keep: me\n"
    assert list(tmp_path.glob("*.tmp")) == []


def test_dump_keeps_key_order():
    assert dump_yaml({"b": 1, "a": 2}) == "b: 1\na: 2\n"
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_yamlio.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'racpolicy.yamlio'`

- [ ] **Step 3: Write the implementation**

```python file=src/racpolicy/yamlio.py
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
```

- [ ] **Step 4: Run the tests and lint**

Run: `python -m pytest tests/test_yamlio.py -q && ruff check src tests`
Expected: all pass, `All checks passed!`

- [ ] **Step 5: Commit**

```bash
git add src/racpolicy/yamlio.py tests/test_yamlio.py
git commit -m "Add safe YAML reading with size caps and deterministic atomic writing"
```

---

### Task 3: Models for hand-written files

**Files:**
- Create: `src/racpolicy/models.py`, `tests/helpers.py`
- Test: `tests/test_models.py`

**Interfaces:**
- Consumes: nothing from earlier tasks (pydantic only).
- Produces, all in `racpolicy.models`:
  - `KEY_PATTERN: str = r"[a-z0-9][a-z0-9-]*"` and `Key` (an annotated `str` that enforces it).
  - `StrEnum`s: `Status(ACTIVE, INACTIVE)`, `Enforcement(MONITOR, BLOCK, ASK_FALLBACK_TO_MONITOR, ASK_FALLBACK_TO_BLOCK)`, `Severity(LOW, MEDIUM, HIGH, CRITICAL)`, `Surface(PROMPT, AGENT_RESPONSE, TOOL_CALL, TOOL_RESPONSE)`, `ScopeMode(ONLY, ALL_EXCEPT)`, `ExampleClass(SAFE, VIOLATES)`, `Source(BUILT_IN, CUSTOM)`. Values equal the names.
  - `Strict`: base model with `extra="forbid"`, `frozen=True`.
  - `ScopeTarget(mode: ScopeMode, names: tuple[str, ...])`, `Scope(agents: ScopeTarget | None, tools: ScopeTarget | None)`.
  - `Settings(status, enforcement, severity, monitored_surfaces, enforced_surfaces, scope)`.
  - `Example(classification, content)`, `Rule(instructions, definitions, safe, violates, examples)`, `Metadata(owner, tags)`.
  - `DesiredPolicy(Settings)` adding `kind: Literal["custom"]`, `name`, `description`, `categories`, `rule`, `metadata`.
  - `EnvironmentConfig(tenant, client_id_env, client_secret_env)`.
- `tests/helpers.py` produces `policy_data(**overrides) -> dict`, `write_policy(root, key, **overrides) -> Path`, `write_env(root, name="dev", tenant=...) -> Path`.

- [ ] **Step 1: Write the test helpers and the failing tests**

```python file=tests/helpers.py
"""Small builders shared by the tests."""

from pathlib import Path
from typing import Any

import yaml


def policy_data(**overrides: Any) -> dict[str, Any]:
    """A valid policy.yaml as a plain dict. Keyword arguments replace top-level fields."""
    data: dict[str, Any] = {
        "name": "No PII in prompts",
        "status": "INACTIVE",
        "enforcement": "MONITOR",
        "severity": "HIGH",
        "monitored_surfaces": ["PROMPT"],
        "enforced_surfaces": ["PROMPT"],
        "rule": {"instructions": "Flag prompts that contain personal data."},
    }
    data.update(overrides)
    return data


def write_policy(root: Path, key: str, **overrides: Any) -> Path:
    path = root / "policies" / key / "policy.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(policy_data(**overrides), sort_keys=False))
    return path


def write_env(root: Path, name: str = "dev", tenant: str = "example.my.rubrik.com") -> Path:
    path = root / "environments" / f"{name}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "tenant": tenant,
        "client_id_env": "RAC_DEV_CLIENT_ID",
        "client_secret_env": "RAC_DEV_CLIENT_SECRET",
    }
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return path
```

```python file=tests/test_models.py
import pytest
from pydantic import ValidationError

from racpolicy.models import (
    DesiredPolicy,
    Enforcement,
    EnvironmentConfig,
    ScopeMode,
    Status,
)
from tests.helpers import policy_data

SAFE_EXAMPLE = {"classification": "SAFE", "content": "a"}
ENV_DATA = {
    "tenant": "example.my.rubrik.com",
    "client_id_env": "A_ID",
    "client_secret_env": "A_SECRET",
}


def rule_with(**fields):
    return {"rule": {"instructions": "ok", **fields}}


def test_minimal_policy_gets_defaults():
    policy = DesiredPolicy.model_validate(policy_data())
    assert policy.kind == "custom"
    assert policy.status is Status.INACTIVE
    assert policy.enforcement is Enforcement.MONITOR
    assert policy.scope.agents is None and policy.scope.tools is None
    assert policy.categories == ()
    assert policy.metadata.owner is None


def test_a_full_policy_parses():
    policy = DesiredPolicy.model_validate(
        policy_data(
            description="Flags card numbers.",
            categories=["pci"],
            rule={
                "instructions": "Flag card numbers.",
                "definitions": "A card number is 13 to 19 digits.",
                "safe": "Last four digits only.",
                "violates": "A full number.",
                "examples": [{"classification": "VIOLATES", "content": "4111 1111 1111 1111"}],
            },
            scope={"agents": {"mode": "ONLY", "names": ["Finance Assistant"]}},
            metadata={"owner": "finance-security", "tags": ["pci"]},
        )
    )
    assert policy.scope.agents.mode is ScopeMode.ONLY
    assert policy.scope.agents.names == ("Finance Assistant",)
    assert policy.rule.examples[0].content == "4111 1111 1111 1111"


def test_a_typo_in_a_field_name_is_an_error():
    data = policy_data()
    data["enforcment"] = data.pop("enforcement")
    with pytest.raises(ValidationError) as error:
        DesiredPolicy.model_validate(data)
    assert "enforcment" in str(error.value)


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": ""},
        {"name": "x" * 256},
        {"description": "x" * 2001},
        {"kind": "built-in"},
        {"status": "yes"},
        {"monitored_surfaces": []},
        {"enforced_surfaces": ["PROMPT", "PROMPT"]},
        {"categories": ["pci", "pci"]},
        {"rule": {"instructions": ""}},
        {"rule": {"instructions": "   \n"}},
        {"rule": {"instructions": "x" * 16001}},
        rule_with(safe="x" * 16001),
        rule_with(examples=[SAFE_EXAMPLE] * 21),
        rule_with(examples=[{"classification": "MAYBE", "content": "a"}]),
        rule_with(examples=[{"classification": "SAFE", "content": "x" * 2001}]),
        {"scope": {"agents": {"mode": "ONLY", "names": []}}},
        {"scope": {"agents": {"mode": "ONLY", "names": ["a"] * 2}}},
        {"scope": {"agents": {"mode": "ONLY", "names": ["PII", "pii"]}}},
        {"scope": {"agents": {"mode": "ONLY", "names": ["  "]}}},
        {"scope": {"agents": {"mode": "SOME", "names": ["a"]}}},
        {"scope": {"tools": {"mode": "ONLY", "names": [f"t{i}" for i in range(501)]}}},
        {"scope": {"agents": {"mode": "ONLY", "ids": ["x"]}}},
    ],
)
def test_invalid_policies_are_rejected(overrides):
    with pytest.raises(ValidationError):
        DesiredPolicy.model_validate(policy_data(**overrides))


def test_scope_names_are_stripped():
    policy = DesiredPolicy.model_validate(
        policy_data(scope={"tools": {"mode": "ALL_EXCEPT", "names": ["  Search  "]}})
    )
    assert policy.scope.tools.names == ("Search",)


def test_models_are_immutable():
    policy = DesiredPolicy.model_validate(policy_data())
    with pytest.raises(ValidationError):
        policy.name = "other"


def test_environment_config_lowercases_the_tenant():
    config = EnvironmentConfig.model_validate({**ENV_DATA, "tenant": "Example.My.Rubrik.com"})
    assert config.tenant == "example.my.rubrik.com"


@pytest.mark.parametrize(
    "overrides",
    [
        {"tenant": "https://example.my.rubrik.com"},
        {"tenant": "example.my.rubrik.com/path"},
        {"tenant": "example.my.rubrik.com:8443"},
        {"tenant": "-bad.example.com"},
        {"tenant": ""},
        {"client_id_env": "has space"},
        {"client_secret_env": "1STARTS_WITH_DIGIT"},
        {"client_secret": "inline-secret"},
    ],
)
def test_invalid_environment_configs_are_rejected(overrides):
    with pytest.raises(ValidationError):
        EnvironmentConfig.model_validate({**ENV_DATA, **overrides})
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_models.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'racpolicy.models'`

- [ ] **Step 3: Write the implementation**

```python file=src/racpolicy/models.py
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


class EnvironmentConfig(Strict):
    """Which tenant to talk to and which variables hold the credentials. Never values."""

    tenant: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$")]
    client_id_env: Annotated[str, StringConstraints(pattern=_ENV_VAR)]
    client_secret_env: Annotated[str, StringConstraints(pattern=_ENV_VAR)]

    @field_validator("tenant")
    @classmethod
    def _lowercase(cls, value: str) -> str:
        return value.lower()
```

- [ ] **Step 4: Run the tests and lint**

Run: `python -m pytest tests/test_models.py -q && ruff check src tests`
Expected: all pass, `All checks passed!`

- [ ] **Step 5: Commit**

```bash
git add src/racpolicy/models.py tests/helpers.py tests/test_models.py
git commit -m "Add models for policy files and environment config"
```

---

### Task 4: `--env` validation and the file loader

**Files:**
- Create: `src/racpolicy/loader.py`
- Test: `tests/test_loader.py`

**Interfaces:**
- Consumes: `read_mapping`, `POLICY_MAX_BYTES`, `ENVIRONMENT_MAX_BYTES` (Task 2); `DesiredPolicy`, `EnvironmentConfig`, `KEY_PATTERN` (Task 3); `ConfigError` (Task 1).
- Produces, in `racpolicy.loader`:
  - `validate_env_name(env: str) -> str` (raises `ConfigError`).
  - `environment_path(root: Path, env: str) -> Path` and `snapshot_path(root: Path, env: str) -> Path`. Both validate the name first.
  - `load_environment(root: Path, env: str) -> EnvironmentConfig`.
  - `load_policies(root: Path) -> dict[str, DesiredPolicy]`, keyed by folder name. Raises one `ConfigError` carrying every problem found.
  - `validate(model: type[M], data: dict, label: str) -> M` and `format_problems(error: ValidationError, label: str) -> list[str]`, reused by the snapshot reader.

- [ ] **Step 1: Write the failing tests**

```python file=tests/test_loader.py
import pytest

from racpolicy.errors import ConfigError
from racpolicy.loader import (
    environment_path,
    load_environment,
    load_policies,
    snapshot_path,
    validate_env_name,
)
from tests.helpers import write_env, write_policy


@pytest.mark.parametrize("env", ["dev", "prod-2", "a", "0x"])
def test_valid_env_names(env):
    assert validate_env_name(env) == env


@pytest.mark.parametrize("env", ["", "Dev", "../x", "dev/x", "dev\n", "-dev", "a b", "dev.yaml"])
def test_invalid_env_names(env):
    with pytest.raises(ConfigError, match="invalid --env"):
        validate_env_name(env)


def test_paths_are_built_only_from_valid_names(tmp_path):
    assert environment_path(tmp_path, "dev") == tmp_path / "environments" / "dev.yaml"
    assert snapshot_path(tmp_path, "dev") == tmp_path / "state" / "dev.snapshot.yaml"
    with pytest.raises(ConfigError):
        snapshot_path(tmp_path, "../../etc")


def test_load_environment(tmp_path):
    write_env(tmp_path)
    config = load_environment(tmp_path, "dev")
    assert config.tenant == "example.my.rubrik.com"
    assert config.client_id_env == "RAC_DEV_CLIENT_ID"


def test_invalid_env_is_rejected_before_any_file_is_read(tmp_path):
    (tmp_path / "x.yaml").write_text("tenant: example.com\n")
    with pytest.raises(ConfigError, match="invalid --env"):
        load_environment(tmp_path, "../x")


def test_missing_environment_file(tmp_path):
    with pytest.raises(ConfigError, match="does not exist"):
        load_environment(tmp_path, "dev")


def test_environment_file_may_not_hold_a_secret(tmp_path):
    path = write_env(tmp_path)
    path.write_text(path.read_text() + "client_secret: hunter2\n")
    with pytest.raises(ConfigError, match="client_secret"):
        load_environment(tmp_path, "dev")


def test_load_policies_keys_by_folder_name(tmp_path):
    write_policy(tmp_path, "no-pii", name="No PII")
    write_policy(tmp_path, "no-cards", name="No cards")
    policies = load_policies(tmp_path)
    assert sorted(policies) == ["no-cards", "no-pii"]
    assert policies["no-pii"].name == "No PII"


def test_other_files_are_ignored(tmp_path):
    write_policy(tmp_path, "no-pii")
    (tmp_path / "policies" / "README.md").write_text("notes")
    (tmp_path / "policies" / "no-pii" / "notes.md").write_text("notes")
    (tmp_path / "policies" / "no-pii" / "tests").mkdir()
    (tmp_path / "policies" / "no-pii" / "tests" / "case.yaml").write_text("not: [valid")
    assert list(load_policies(tmp_path)) == ["no-pii"]


def test_an_empty_policies_directory_is_valid(tmp_path):
    (tmp_path / "policies").mkdir()
    assert load_policies(tmp_path) == {}


def test_a_missing_policies_directory_is_an_error(tmp_path):
    with pytest.raises(ConfigError, match="does not exist"):
        load_policies(tmp_path)


def test_every_problem_is_reported_at_once(tmp_path):
    write_policy(tmp_path, "good")
    write_policy(tmp_path, "typo", name="Typo")
    path = tmp_path / "policies" / "typo" / "policy.yaml"
    path.write_text(path.read_text().replace("enforcement", "enforcment"))
    (tmp_path / "policies" / "Bad_Key").mkdir()
    (tmp_path / "policies" / "empty-folder").mkdir()
    with pytest.raises(ConfigError) as error:
        load_policies(tmp_path)
    text = "\n".join(error.value.problems)
    assert "enforcment" in text
    assert "Bad_Key" in text
    assert "empty-folder" in text and "missing policy.yaml" in text
    assert len(error.value.problems) >= 4


def test_duplicate_names_are_rejected_ignoring_case(tmp_path):
    write_policy(tmp_path, "one", name="No PII")
    write_policy(tmp_path, "two", name="no pii")
    with pytest.raises(ConfigError) as error:
        load_policies(tmp_path)
    assert "one, two" in str(error.value)
    assert "unique" in str(error.value)


@pytest.mark.parametrize("bad", ["2026-01-01", "yes", "012"])
def test_unquoted_scalars_get_a_quote_hint(tmp_path, bad):
    path = write_policy(tmp_path, "a")
    path.write_text(path.read_text().replace("No PII in prompts", bad))
    with pytest.raises(ConfigError) as error:
        load_policies(tmp_path)
    message = str(error.value)
    assert str(path) in message
    assert "name" in message
    assert "wrap the value in quotes" in message


def test_empty_non_mapping_bom_and_crlf_files(tmp_path):
    write_policy(tmp_path, "empty")
    (tmp_path / "policies" / "empty" / "policy.yaml").write_text("")
    write_policy(tmp_path, "listy")
    (tmp_path / "policies" / "listy" / "policy.yaml").write_text("- a\n")
    with pytest.raises(ConfigError) as error:
        load_policies(tmp_path)
    assert "empty" in str(error.value)
    assert "mapping" in str(error.value)

    ok = write_policy(tmp_path, "windows", name="Windows")
    ok.write_bytes(b"\xef\xbb\xbf" + ok.read_bytes().replace(b"\n", b"\r\n"))
    (tmp_path / "policies" / "empty" / "policy.yaml").unlink()
    (tmp_path / "policies" / "empty").rmdir()
    (tmp_path / "policies" / "listy" / "policy.yaml").unlink()
    (tmp_path / "policies" / "listy").rmdir()
    assert load_policies(tmp_path)["windows"].name == "Windows"
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_loader.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'racpolicy.loader'`

- [ ] **Step 3: Write the implementation**

```python file=src/racpolicy/loader.py
"""Find and validate the hand-written files under a repo root."""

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
    return validate(EnvironmentConfig, read_mapping(path, ENVIRONMENT_MAX_BYTES), str(path))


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
```

- [ ] **Step 4: Run the tests and lint**

Run: `python -m pytest -q && ruff check src tests`
Expected: all tests pass, `All checks passed!`

- [ ] **Step 5: Commit**

```bash
git add src/racpolicy/loader.py tests/test_loader.py
git commit -m "Add --env validation and the policy and environment loader"
```

---
### Task 5: Secret-scrubbing output

**Files:**
- Create: `src/racpolicy/output.py`, `tests/conftest.py`
- Test: `tests/test_output.py`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces, in `racpolicy.output`:
  - `register_secret(value: str | None) -> None`: remember a secret (and its URL-encoded form). Blank values are ignored.
  - `clear_secrets() -> None`: forget all secrets (tests only).
  - `scrub(text: str) -> str`: replace every registered secret and every `Bearer <token>` with `***`.
  - `neutralize(text: str) -> str`: turn a leading `::` on any line into `: :` so rule text cannot inject GitHub Actions workflow commands into a CI log. Defensive; not tested against a real runner.
  - `emit(message: str = "", *, err: bool = False) -> None`: the only way the CLI prints. Everything goes through `scrub` and `neutralize`.
  - `announce_token(token: str) -> None`: register the token, and when `GITHUB_ACTIONS=true` print `::add-mask::<token>` so the runner masks it.
  - `pin_loggers() -> None`: set the `httpx` and `httpcore` loggers to WARNING.

- [ ] **Step 1: Write the failing tests**

```python file=tests/conftest.py
import pytest

from racpolicy.output import clear_secrets


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    """Keep the secret registry and the CI environment from leaking between tests."""
    clear_secrets()
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    yield
    clear_secrets()
```

```python file=tests/test_output.py
import logging

import pytest

from racpolicy.output import (
    announce_token,
    emit,
    neutralize,
    pin_loggers,
    register_secret,
    scrub,
)

SECRET = "s3cr3t-value-abcdef"
TOKEN = "tok.en-value_123456"


def test_scrub_replaces_registered_secrets():
    register_secret(SECRET)
    assert scrub(f"failed with {SECRET} in it") == "failed with *** in it"


def test_scrub_replaces_bearer_tokens_even_when_unregistered():
    assert scrub("Authorization: Bearer abcDEF123456.xyz") == "Authorization: Bearer ***"
    assert scrub("the bearer of bad news") == "the bearer of bad news"


def test_blank_secrets_are_ignored():
    register_secret("")
    register_secret("   ")
    register_secret(None)
    assert scrub("nothing to hide") == "nothing to hide"


def test_the_url_encoded_form_is_scrubbed_too():
    register_secret("a b/c|d")
    assert scrub("body: client_secret=a%20b%2Fc%7Cd") == "body: client_secret=***"


def test_the_longest_secret_is_replaced_first():
    register_secret("abcd1234")
    register_secret("abcd1234-extended")
    assert scrub("x abcd1234-extended y") == "x *** y"


def test_emit_scrubs_stdout_and_stderr(capsys):
    register_secret(SECRET)
    emit(f"out {SECRET}")
    emit(f"err {SECRET}", err=True)
    captured = capsys.readouterr()
    assert captured.out == "out ***\n"
    assert captured.err == "err ***\n"


def test_lines_that_look_like_workflow_commands_are_neutralized(capsys):
    emit("::error::injected\nfine\n  ::add-mask::hello\nmid ::stays")
    expected = ": :error::injected\nfine\n  : :add-mask::hello\nmid ::stays\n"
    assert capsys.readouterr().out == expected


def test_add_mask_is_printed_only_under_github_actions(monkeypatch, capsys):
    announce_token(TOKEN)
    assert capsys.readouterr().out == ""
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    announce_token(TOKEN)
    assert capsys.readouterr().out == f"::add-mask::{TOKEN}\n"


def test_announce_token_registers_it_for_scrubbing():
    announce_token(TOKEN)
    assert scrub(f"token={TOKEN}") == "token=***"


def test_pin_loggers_sets_warning():
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.DEBUG)
    pin_loggers()
    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING


@pytest.mark.parametrize("sep", ["\r", "\r\n", "\x0b", "\x0c", "\x85", "\u2028", "\u2029"])
def test_every_line_break_starts_a_new_line_for_neutralize(sep):
    assert neutralize("x" + sep + "::error::boom") == "x" + sep + ": :error::boom"


def test_neutralize_keeps_text_without_commands_unchanged():
    text = "plain line\nmid ::stays here\n  indented text\n"
    assert neutralize(text) == text


def test_a_padded_secret_is_scrubbed_in_its_stripped_form():
    register_secret("  s3cr3t-padded-value  \n")
    assert scrub("value s3cr3t-padded-value end") == "value *** end"
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_output.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'racpolicy.output'`

- [ ] **Step 3: Write the implementation**

```python file=src/racpolicy/output.py
"""Everything the CLI prints goes through here so secrets cannot leak."""

import logging
import os
import re
from urllib.parse import quote

import typer

_secrets: set[str] = set()
_BEARER = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}")
_COMMAND = re.compile(r"^(\s*)::")


def register_secret(value: str | None) -> None:
    """Remember a value that must never be printed."""
    if value and value.strip():
        _secrets.add(value)
        _secrets.add(quote(value, safe=""))
        stripped = value.strip()
        if stripped != value:
            _secrets.add(stripped)
            _secrets.add(quote(stripped, safe=""))


def clear_secrets() -> None:
    _secrets.clear()


def scrub(text: str) -> str:
    for secret in sorted(_secrets, key=len, reverse=True):
        text = text.replace(secret, "***")
    return _BEARER.sub(r"\1***", text)


def neutralize(text: str) -> str:
    """Break up lines that start with ::, which GitHub Actions runs as workflow commands.

    Policy rule text comes from pull request authors and is printed into CI logs.
    """
    return "".join(_COMMAND.sub(r"\1: :", line) for line in text.splitlines(keepends=True))


def emit(message: str = "", *, err: bool = False) -> None:
    typer.echo(neutralize(scrub(message)), err=err)


def announce_token(token: str) -> None:
    """Register the access token. GitHub masks stored secrets but cannot know a run-time token."""
    register_secret(token)
    if os.environ.get("GITHUB_ACTIONS") == "true":
        typer.echo(f"::add-mask::{token}")


def pin_loggers() -> None:
    """The HTTP libraries log at DEBUG, which can include headers. Keep them quiet."""
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
```

- [ ] **Step 4: Run the tests and lint**

Run: `python -m pytest -q && ruff check src tests`
Expected: all pass, `All checks passed!`

- [ ] **Step 5: Commit**

```bash
git add src/racpolicy/output.py tests/conftest.py tests/test_output.py
git commit -m "Add secret-scrubbing output and pin HTTP library loggers"
```

---

### Task 6: GraphQL client

**Files:**
- Create: `src/racpolicy/client.py`
- Test: `tests/test_client.py`

**Interfaces:**
- Consumes: `ApiError` (Task 1); `announce_token`, `register_secret`, `scrub` (Task 5).
- Produces, in `racpolicy.client`:
  - Constants `MAX_BATCH = 100`, `LOOKUP_CHUNK = 50`.
  - `ItemResult(index: int, policy_id: str | None, ok: bool, error_type: str | None, error_message: str | None)`, a frozen dataclass.
  - `GraphClient(tenant: str, client_id: str, client_secret: str, *, transport: httpx.BaseTransport | None = None, timeout: float = 30.0)`, a context manager, with:
    - `authenticate() -> None` (called lazily by `execute`).
    - `execute(query: str, variables: dict | None = None) -> dict` returns `data`.
    - `list_policies(*, names: Sequence[str] | None = None, sources: Sequence[str] | None = None) -> list[dict]`: API-shaped nodes, de-duplicated by `id`.
    - `find_agents_by_name(names)`, `find_agents_by_id(ids)`, `find_tools_by_name(names)`, `find_tools_by_id(ids) -> list[dict]`: nodes with `id` and `name`.
    - `list_categories() -> list[str]`.
    - `create_policies(items: Sequence[dict]) -> list[ItemResult]`, `update_policies(items) -> list[ItemResult]`, `delete_policies(policy_ids: Sequence[str]) -> list[ItemResult]`: 1 to 100 items, results ordered by `index`.
  - Every failure is an `ApiError` whose message is already scrubbed.

- [ ] **Step 1: Write the failing tests**

```python file=tests/test_client.py
import json
from urllib.parse import parse_qsl

import httpx
import pytest

from racpolicy.client import MAX_BATCH, GraphClient
from racpolicy.errors import ApiError
from racpolicy.output import register_secret

SECRET = "fake-client-secret-0123456789"
TOKEN = "fake.access-token_0123456789"


class Server:
    """A scripted tenant. GraphQL replies are consumed in order."""

    def __init__(self, *replies, token_status=200):
        self.token_status = token_status
        self.replies = list(replies)
        self.token_requests = []
        self.graphql = []

    def __call__(self, request):
        if request.url.path == "/api/client_token":
            self.token_requests.append(
                (request.headers["content-type"], dict(parse_qsl(request.content.decode())))
            )
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={"message": SECRET})
            return httpx.Response(200, json={"access_token": TOKEN, "expires_in": 43200})
        body = json.loads(request.content)
        self.graphql.append((body, request.headers["authorization"]))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, httpx.Response):
            return reply
        return httpx.Response(200, json=reply)


def make(server):
    return GraphClient(
        "t.example.com", "client|abc", SECRET, transport=httpx.MockTransport(server)
    )


def page(nodes, *, more=False, cursor=None):
    info = {"hasNextPage": more, "endCursor": cursor}
    return {"data": {"agentCloudPolicies": {"nodes": nodes, "pageInfo": info}}}


def lookup_page(field, nodes):
    info = {"hasNextPage": False, "endCursor": None}
    return {"data": {field: {"nodes": nodes, "pageInfo": info}}}


def test_the_token_request_is_form_encoded_with_three_fields():
    server = Server({"data": {"ok": 1}})
    make(server).execute("query { ok }")
    content_type, fields = server.token_requests[0]
    assert content_type == "application/x-www-form-urlencoded"
    assert fields == {
        "client_id": "client|abc",
        "client_secret": SECRET,
        "grant_type": "client_credentials",
    }


def test_the_token_is_fetched_once_and_sent_as_a_bearer_token():
    server = Server({"data": {"a": 1}}, {"data": {"b": 2}})
    client = make(server)
    assert client.execute("query { a }") == {"a": 1}
    assert client.execute("query { b }") == {"b": 2}
    assert len(server.token_requests) == 1
    assert [auth for _, auth in server.graphql] == [f"Bearer {TOKEN}"] * 2


@pytest.mark.parametrize("status", [400, 401, 403])
def test_a_refused_token_request_names_the_status_and_hides_the_secret(status):
    server = Server(token_status=status)
    with pytest.raises(ApiError) as error:
        make(server).execute("query { a }")
    assert f"HTTP {status}" in str(error.value)
    assert SECRET not in str(error.value)


def test_graphql_errors_fail_even_on_http_200():
    server = Server({"data": None, "errors": [{"message": "no permission"}, {"message": "bad"}]})
    with pytest.raises(ApiError, match="no permission; bad"):
        make(server).execute("query { a }")


def test_a_secret_echoed_by_the_server_is_scrubbed_from_the_exception():
    server = Server({"errors": [{"message": f"bad credentials {SECRET} / Bearer {TOKEN}"}]})
    with pytest.raises(ApiError) as error:
        make(server).execute("query { a }")
    assert SECRET not in str(error.value)
    assert TOKEN not in str(error.value)
    assert SECRET not in "".join(error.value.problems)


@pytest.mark.parametrize("status", [401, 403, 500])
def test_non_200_responses_fail_without_the_body(status):
    server = Server(httpx.Response(status, text=f"oops {SECRET}"))
    with pytest.raises(ApiError) as error:
        make(server).execute("query { a }")
    assert f"HTTP {status}" in str(error.value)
    assert SECRET not in str(error.value)


def test_a_timeout_is_an_api_error():
    server = Server(httpx.ConnectTimeout("timed out"))
    with pytest.raises(ApiError, match="request failed"):
        make(server).execute("query { a }")


def test_a_non_json_reply_is_an_api_error():
    server = Server(httpx.Response(200, text="<html>"))
    with pytest.raises(ApiError, match="not JSON"):
        make(server).execute("query { a }")


def test_a_reply_without_data_is_an_api_error():
    server = Server({"nothing": True})
    with pytest.raises(ApiError, match="no data"):
        make(server).execute("query { a }")


def test_list_policies_follows_cursors_and_dedupes_by_id():
    server = Server(
        page([{"id": "1"}, {"id": "2"}], more=True, cursor="c1"),
        page([{"id": "2"}, {"id": "3"}]),
    )
    nodes = make(server).list_policies()
    assert [n["id"] for n in nodes] == ["1", "2", "3"]
    first, second = (body["variables"] for body, _ in server.graphql)
    assert first["after"] is None
    assert second["after"] == "c1"
    assert first["first"] == 100


def test_a_cursor_that_does_not_advance_fails():
    server = Server(
        page([{"id": "1"}], more=True, cursor="c1"),
        page([{"id": "2"}], more=True, cursor="c1"),
    )
    with pytest.raises(ApiError, match="did not advance"):
        make(server).list_policies()


def test_list_policies_sends_exact_name_and_source_filters():
    server = Server(page([]))
    make(server).list_policies(names=["No PII"], sources=["CUSTOM"])
    variables = server.graphql[0][0]["variables"]
    assert variables["filter"] == {"names": ["No PII"], "sources": ["CUSTOM"]}


def test_list_policies_without_filters_sends_none():
    server = Server(page([]))
    make(server).list_policies()
    assert server.graphql[0][0]["variables"]["filter"] is None


def test_name_lookups_are_chunked():
    names = [f"name-{i:03d}" for i in range(120)]
    server = Server(page([]), page([]), page([]))
    make(server).list_policies(names=names)
    sizes = [len(body["variables"]["filter"]["names"]) for body, _ in server.graphql]
    assert sizes == [50, 50, 20]


def test_agent_and_tool_lookups_use_exact_names_never_name_search():
    server = Server(
        lookup_page("agentCloudAgents", [{"id": "a1", "name": "Finance Assistant"}]),
        lookup_page("agentCloudTools", [{"id": "t1", "name": "search"}]),
    )
    client = make(server)
    assert client.find_agents_by_name(["Finance Assistant"])[0]["id"] == "a1"
    assert client.find_tools_by_name(["search"])[0]["id"] == "t1"
    for body, _ in server.graphql:
        assert "nameSearch" not in body["query"]
        assert list(body["variables"]["filter"]) == ["names"]


def test_id_lookups_use_the_ids_filter():
    server = Server(
        lookup_page("agentCloudAgents", [{"id": "a1", "name": "A"}]),
        lookup_page("agentCloudTools", [{"id": "t1", "name": "T"}]),
    )
    client = make(server)
    client.find_agents_by_id(["a1"])
    client.find_tools_by_id(["t1"])
    assert [list(b["variables"]["filter"]) for b, _ in server.graphql] == [["ids"], ["ids"]]


def test_empty_lookups_make_no_request():
    server = Server()
    client = make(server)
    assert client.find_agents_by_name([]) == []
    assert client.find_tools_by_id([]) == []
    assert server.graphql == [] and server.token_requests == []


def test_list_categories_returns_names():
    server = Server(
        {"data": {"allAgentCloudPolicyCategories": [{"name": "pci"}, {"name": "pii"}]}}
    )
    assert make(server).list_categories() == ["pci", "pii"]


def mutation_reply(field, results):
    return {"data": {field: {"results": results}}}


def result(index, policy_id="p", ok=True, error_type=None, error_message=None):
    return {
        "index": index,
        "policyId": policy_id,
        "isSuccessful": ok,
        "errorType": error_type,
        "errorMessage": error_message,
    }


def test_create_sends_the_items_and_orders_results_by_index():
    reply = mutation_reply(
        "createAgentCloudPolicies",
        [result(1, "b", ok=False, error_type="INVALID", error_message="no"), result(0, "a")],
    )
    server = Server(reply)
    results = make(server).create_policies([{"name": "x"}, {"name": "y"}])
    sent = server.graphql[0][0]["variables"]
    assert sent == {"input": {"policies": [{"name": "x"}, {"name": "y"}]}}
    assert [r.index for r in results] == [0, 1]
    assert results[0].ok and results[0].policy_id == "a"
    assert not results[1].ok
    assert (results[1].error_type, results[1].error_message) == ("INVALID", "no")


def test_update_and_delete_send_their_inputs():
    server = Server(
        mutation_reply("updateAgentCloudPolicies", [result(0, "p1")]),
        mutation_reply("deleteAgentCloudPolicies", [result(0, "p1")]),
    )
    client = make(server)
    client.update_policies([{"policyId": "p1", "status": "ACTIVE"}])
    client.delete_policies(["p1"])
    update_vars, delete_vars = (body["variables"] for body, _ in server.graphql)
    assert update_vars == {"input": {"policies": [{"policyId": "p1", "status": "ACTIVE"}]}}
    assert delete_vars == {"input": {"policyIds": ["p1"]}}


def test_batches_are_limited_to_100():
    client = make(Server())
    with pytest.raises(ValueError, match="1 to 100"):
        client.create_policies([])
    with pytest.raises(ValueError, match="1 to 100"):
        client.update_policies([{"policyId": "x"}] * (MAX_BATCH + 1))
    with pytest.raises(ValueError, match="1 to 100"):
        client.delete_policies(["x"] * (MAX_BATCH + 1))


def test_a_result_count_mismatch_is_an_api_error():
    server = Server(mutation_reply("createAgentCloudPolicies", [result(0)]))
    with pytest.raises(ApiError, match="2 results expected, 1 returned"):
        make(server).create_policies([{"name": "x"}, {"name": "y"}])


def test_a_malformed_policy_page_is_an_api_error():
    server = Server({"data": {"agentCloudPolicies": {"nodes": [{"id": "1"}]}}})
    with pytest.raises(ApiError, match="unexpected response shape"):
        make(server).list_policies()


class TokenServer(Server):
    """A tenant whose token endpoint returns a scripted reply."""

    def __init__(self, token_reply, *replies):
        super().__init__(*replies)
        self.token_reply = token_reply

    def __call__(self, request):
        if request.url.path == "/api/client_token":
            if isinstance(self.token_reply, httpx.Response):
                return self.token_reply
            return httpx.Response(200, json={"access_token": self.token_reply})
        return super().__call__(request)


@pytest.mark.parametrize("token", [123, None, "", ["x"]])
def test_a_non_string_or_empty_access_token_is_an_api_error(token):
    with pytest.raises(ApiError, match="no access_token"):
        make(TokenServer(token)).execute("query { a }")


@pytest.mark.parametrize(
    ("errors", "text"),
    [("boom", "boom"), (["first", "second"], "first; second"), ({"message": "single"}, "single")],
)
def test_errors_of_any_shape_become_text(errors, text):
    server = Server({"errors": errors})
    with pytest.raises(ApiError) as error:
        make(server).execute("query { a }")
    assert text in str(error.value)


def test_a_nested_error_holding_a_secret_does_not_leak():
    secret = 'fake\\secret"value-0123456789'
    register_secret(secret)
    server = Server({"errors": [{"message": {"detail": secret}}, {"extensions": secret}]})
    with pytest.raises(ApiError) as error:
        make(server).execute("query { a }")
    assert secret not in str(error.value)
    assert "<non-text error>" in str(error.value)


def test_an_unhashable_cursor_does_not_advance():
    server = Server(page([], more=True, cursor=["x"]))
    with pytest.raises(ApiError, match="did not advance"):
        make(server).list_policies()


def test_an_agent_node_without_an_id_is_an_api_error():
    server = Server(lookup_page("agentCloudAgents", [{"name": "A"}]))
    with pytest.raises(ApiError, match="unexpected response shape"):
        make(server).find_agents_by_name(["A"])


def test_an_overflowing_index_is_an_api_error():
    body = (
        b'{"data":{"deleteAgentCloudPolicies":{"results":[{"index":1e400,"policyId":"p",'
        b'"isSuccessful":true,"errorType":null,"errorMessage":null}]}}}'
    )
    reply = httpx.Response(200, content=body, headers={"content-type": "application/json"})
    with pytest.raises(ApiError):
        make(Server(reply)).delete_policies(["p"])


DEEP = b"[" * 100000 + b"]" * 100000


def test_a_deeply_nested_graphql_reply_is_an_api_error():
    with pytest.raises(ApiError, match="not JSON"):
        make(Server(httpx.Response(200, content=DEEP))).execute("query { a }")


def test_a_deeply_nested_token_reply_is_an_api_error():
    with pytest.raises(ApiError):
        make(TokenServer(httpx.Response(200, content=DEEP))).execute("query { a }")


# M2: server fields that drive identity or recorded state are validated, not coerced.
@pytest.mark.parametrize("flag", ["false", "true", "yes", 1, 0, None, "", []], ids=repr)
def test_a_non_boolean_is_successful_is_an_api_error(flag):
    bad = {**result(0), "isSuccessful": flag}
    server = Server(mutation_reply("createAgentCloudPolicies", [bad]))
    with pytest.raises(ApiError, match="unexpected response shape for createAgentCloudPolicies"):
        make(server).create_policies([{"name": "x"}])


def test_a_missing_is_successful_is_an_api_error():
    bad = {k: v for k, v in result(0).items() if k != "isSuccessful"}
    server = Server(mutation_reply("deleteAgentCloudPolicies", [bad]))
    with pytest.raises(ApiError, match="unexpected response shape"):
        make(server).delete_policies(["p"])


@pytest.mark.parametrize(
    "token",
    ["   ", "\t", "abc\ndef", "abc\r\n::add-mask::x", "abc def", "abc\x00", "abc\x7f", "a b"],
    ids=repr,
)
def test_an_access_token_with_whitespace_or_control_characters_is_rejected(token, capsys):
    with pytest.raises(ApiError, match="no access_token") as error:
        make(TokenServer(token)).execute("query { a }")
    out = capsys.readouterr()
    assert "::add-mask::" not in out.out + out.err
    assert token not in str(error.value)


@pytest.mark.parametrize("bad_id", [None, 5, ""], ids=repr)
def test_list_policies_rejects_a_bad_id_instead_of_keying_it(bad_id):
    # Two policies with a null id must not collapse into one before validation.
    server = Server(page([{"id": bad_id}, {"id": bad_id}]))
    with pytest.raises(ApiError, match="unexpected response shape for agentCloudPolicies"):
        make(server).list_policies()


@pytest.mark.parametrize("bad_id", [None, 5, ""], ids=repr)
def test_a_lookup_rejects_a_bad_id(bad_id):
    server = Server(lookup_page("agentCloudAgents", [{"id": bad_id}]))
    with pytest.raises(ApiError, match="unexpected response shape for agentCloudAgents"):
        make(server).find_agents_by_name(["a"])
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_client.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'racpolicy.client'`

- [ ] **Step 3: Write the implementation**

```python file=src/racpolicy/client.py
"""GraphQL transport and the API operations. The only module that knows GraphQL."""

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any

import httpx

from racpolicy.errors import ApiError
from racpolicy.output import announce_token, register_secret, scrub

PAGE_SIZE = 100
MAX_PAGES = 1000
MAX_BATCH = 100
LOOKUP_CHUNK = 50
_TOKEN = re.compile(r"[\x21-\x7e]+")  # visible ASCII only: no whitespace or control characters

_POLICY_FIELDS = """
  id name description status enforcementType severity source
  enforcedSurfaces monitoredSurfaces
  categories { name }
  isAddedToAccount lastUpdatedAt
  enforcementTypeAvailability { enforcementType status }
  naturalLanguageRule { instructions definitions safe violates examples { classification content } }
  scope { agents { mode ids } tools { mode ids } }
"""
_PAGE_INFO = "pageInfo { hasNextPage endCursor }"
_RESULTS = "results { index policyId isSuccessful errorType errorMessage }"

LIST_POLICIES = f"""
query ListPolicies($first: Int, $after: String, $filter: AgentCloudPolicyFilter) {{
  agentCloudPolicies(first: $first, after: $after, filter: $filter) {{
    nodes {{ {_POLICY_FIELDS} }}
    {_PAGE_INFO}
  }}
}}"""

LIST_AGENTS = f"""
query ListAgents($first: Int, $after: String, $filter: AgentCloudAgentFilter) {{
  agentCloudAgents(first: $first, after: $after, filter: $filter) {{
    nodes {{ id name }}
    {_PAGE_INFO}
  }}
}}"""

LIST_TOOLS = f"""
query ListTools($first: Int, $after: String, $filter: AgentCloudToolFilter) {{
  agentCloudTools(first: $first, after: $after, filter: $filter) {{
    nodes {{ id name }}
    {_PAGE_INFO}
  }}
}}"""

LIST_CATEGORIES = "query Categories { allAgentCloudPolicyCategories { name } }"

CREATE_POLICIES = f"""
mutation CreatePolicies($input: CreateAgentCloudPoliciesInput!) {{
  createAgentCloudPolicies(input: $input) {{ {_RESULTS} }}
}}"""

UPDATE_POLICIES = f"""
mutation UpdatePolicies($input: UpdateAgentCloudPoliciesInput!) {{
  updateAgentCloudPolicies(input: $input) {{ {_RESULTS} }}
}}"""

DELETE_POLICIES = f"""
mutation DeletePolicies($input: DeleteAgentCloudPoliciesInput!) {{
  deleteAgentCloudPolicies(input: $input) {{ {_RESULTS} }}
}}"""

_TOKEN_HINTS = {
    400: "check that client_id is the full client|... value and the secret belongs to it",
    401: "the credentials were refused",
    403: "the service account signed in but its role cannot do this",
}


def _fail(message: str) -> ApiError:
    """Build an ApiError whose text can never contain a registered secret."""
    return ApiError(scrub(message))


def _error_text(error: Any) -> str:
    """Only text from the server reaches a message, never a repr of a structure."""
    if isinstance(error, dict) and isinstance(error.get("message"), str):
        return error["message"]
    if isinstance(error, str):
        return error
    return "<non-text error>"


def _node_id(node: Any) -> str:
    """The id a node is keyed by. A null or non-string id raises instead of becoming 'None'."""
    value = node["id"]
    if not isinstance(value, str) or not value.strip():
        raise TypeError("id")
    return value


def _success(value: Any) -> bool:
    """isSuccessful must be a JSON boolean. The string "false" is not a success."""
    if not isinstance(value, bool):
        raise TypeError("isSuccessful")
    return value


def _chunks(values: Sequence[Any], size: int) -> Iterator[Sequence[Any]]:
    for start in range(0, len(values), size):
        yield values[start : start + size]


@dataclass(frozen=True)
class ItemResult:
    """The outcome of one item in a create, update, or delete batch."""

    index: int
    policy_id: str | None
    ok: bool
    error_type: str | None
    error_message: str | None


class GraphClient:
    def __init__(
        self,
        tenant: str,
        client_id: str,
        client_secret: str,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 30.0,
    ) -> None:
        register_secret(client_secret)
        self._client_id = client_id
        self._client_secret = client_secret
        self._token: str | None = None
        self._http = httpx.Client(
            base_url=f"https://{tenant}", transport=transport, timeout=timeout
        )

    def __enter__(self) -> "GraphClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    def _post(self, path: str, **kwargs: Any) -> httpx.Response:
        try:
            return self._http.post(path, **kwargs)
        except httpx.HTTPError as error:
            raise _fail(f"request failed: {type(error).__name__}: {error}") from None

    def authenticate(self) -> None:
        response = self._post(
            "/api/client_token",
            data={
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "grant_type": "client_credentials",
            },
        )
        if response.status_code != 200:
            hint = _TOKEN_HINTS.get(response.status_code)
            suffix = f": {hint}" if hint else ""
            raise _fail(f"token request failed with HTTP {response.status_code}{suffix}")
        try:
            token = response.json()["access_token"]
        except (ValueError, RecursionError, KeyError, TypeError):
            raise _fail("token response had no access_token") from None
        if not isinstance(token, str) or not _TOKEN.fullmatch(token):
            # Whitespace or a control character would break the bearer header and, through
            # ::add-mask::, could inject a second workflow command.
            raise _fail("token response had no access_token")
        announce_token(token)
        self._token = token

    def execute(self, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        if self._token is None:
            self.authenticate()
        response = self._post(
            "/api/graphql",
            json={"query": query, "variables": variables or {}},
            headers={"Authorization": f"Bearer {self._token}"},
        )
        if response.status_code != 200:
            raise _fail(f"request refused with HTTP {response.status_code}")
        try:
            body = response.json()
        except (ValueError, RecursionError):
            raise _fail("response was not JSON") from None
        if not isinstance(body, dict):
            raise _fail("response was not a JSON object")
        if body.get("errors"):
            errors = body["errors"] if isinstance(body["errors"], list) else [body["errors"]]
            messages = "; ".join(_error_text(e) for e in errors)
            raise _fail(f"GraphQL errors: {messages}")
        data = body.get("data")
        if not isinstance(data, dict):
            raise _fail("response had no data")
        return data

    def _paged(self, query: str, field: str, variables: dict[str, Any]) -> list[dict[str, Any]]:
        nodes: list[dict[str, Any]] = []
        after: str | None = None
        seen: set[str] = set()
        for _ in range(MAX_PAGES):
            data = self.execute(query, {**variables, "first": PAGE_SIZE, "after": after})
            try:
                connection = data[field]
                nodes.extend(connection["nodes"])
                info = connection["pageInfo"]
                more, after = info["hasNextPage"], info["endCursor"]
            except (KeyError, TypeError):
                raise _fail(f"unexpected response shape for {field}") from None
            if not more:
                return nodes
            if not isinstance(after, str) or after in seen:
                raise _fail(f"pagination did not advance for {field}")
            seen.add(after)
        raise _fail(f"{field} returned more than {MAX_PAGES} pages")

    def _find(
        self, query: str, field: str, key: str, values: Sequence[str]
    ) -> list[dict[str, Any]]:
        found: dict[str, dict[str, Any]] = {}
        for chunk in _chunks(sorted(set(values)), LOOKUP_CHUNK):
            for node in self._paged(query, field, {"filter": {key: list(chunk)}}):
                try:
                    found[_node_id(node)] = node
                except (KeyError, TypeError):
                    raise _fail(f"unexpected response shape for {field}") from None
        return list(found.values())

    def list_policies(
        self, *, names: Sequence[str] | None = None, sources: Sequence[str] | None = None
    ) -> list[dict[str, Any]]:
        """Policies as the API returns them. Archived policies are never listed."""
        base: dict[str, Any] = {"sources": list(sources)} if sources else {}
        groups = list(_chunks(sorted(set(names)), LOOKUP_CHUNK)) if names else [None]
        found: dict[str, dict[str, Any]] = {}
        for group in groups:
            filter_ = {**base, **({"names": list(group)} if group else {})}
            nodes = self._paged(LIST_POLICIES, "agentCloudPolicies", {"filter": filter_ or None})
            try:
                found.update({_node_id(node): node for node in nodes})
            except (KeyError, TypeError):
                raise _fail("unexpected response shape for agentCloudPolicies") from None
        return list(found.values())

    def find_agents_by_name(self, names: Sequence[str]) -> list[dict[str, Any]]:
        return self._find(LIST_AGENTS, "agentCloudAgents", "names", names)

    def find_agents_by_id(self, ids: Sequence[str]) -> list[dict[str, Any]]:
        return self._find(LIST_AGENTS, "agentCloudAgents", "ids", ids)

    def find_tools_by_name(self, names: Sequence[str]) -> list[dict[str, Any]]:
        return self._find(LIST_TOOLS, "agentCloudTools", "names", names)

    def find_tools_by_id(self, ids: Sequence[str]) -> list[dict[str, Any]]:
        return self._find(LIST_TOOLS, "agentCloudTools", "ids", ids)

    def list_categories(self) -> list[str]:
        data = self.execute(LIST_CATEGORIES)
        try:
            return [str(item["name"]) for item in data["allAgentCloudPolicyCategories"]]
        except (KeyError, TypeError):
            raise _fail("unexpected response shape for allAgentCloudPolicyCategories") from None

    def _mutate(
        self, query: str, field: str, payload: dict[str, Any], count: int
    ) -> list[ItemResult]:
        if not 1 <= count <= MAX_BATCH:
            raise ValueError(f"a batch takes 1 to {MAX_BATCH} items, got {count}")
        data = self.execute(query, {"input": payload})
        try:
            results = [
                ItemResult(
                    index=int(item["index"]),
                    policy_id=item.get("policyId"),
                    ok=_success(item["isSuccessful"]),
                    error_type=item.get("errorType"),
                    error_message=item.get("errorMessage"),
                )
                for item in data[field]["results"]
            ]
        except (KeyError, TypeError, ValueError, OverflowError):
            raise _fail(f"unexpected response shape for {field}") from None
        if len(results) != count:
            raise _fail(f"{field}: {count} results expected, {len(results)} returned")
        return sorted(results, key=lambda item: item.index)

    def create_policies(self, items: Sequence[dict[str, Any]]) -> list[ItemResult]:
        return self._mutate(
            CREATE_POLICIES, "createAgentCloudPolicies", {"policies": list(items)}, len(items)
        )

    def update_policies(self, items: Sequence[dict[str, Any]]) -> list[ItemResult]:
        return self._mutate(
            UPDATE_POLICIES, "updateAgentCloudPolicies", {"policies": list(items)}, len(items)
        )

    def delete_policies(self, policy_ids: Sequence[str]) -> list[ItemResult]:
        return self._mutate(
            DELETE_POLICIES,
            "deleteAgentCloudPolicies",
            {"policyIds": list(policy_ids)},
            len(policy_ids),
        )
```

- [ ] **Step 4: Run the tests and lint**

Run: `python -m pytest -q && ruff check src tests`
Expected: all pass, `All checks passed!`

- [ ] **Step 5: Commit**

```bash
git add src/racpolicy/client.py tests/test_client.py
git commit -m "Add the GraphQL client with token handling, paging, and batch mutations"
```

---

### Task 7: Canonical policy form and API normalization

**Files:**
- Create: `src/racpolicy/canon.py`, `src/racpolicy/normalize.py`
- Modify: `tests/helpers.py` (append `api_node`)
- Test: `tests/test_normalize.py`

**Interfaces:**
- Consumes: models from Task 3, `ApiError` (Task 1), `scrub` (Task 5).
- Produces, in `racpolicy.canon` (all frozen, `extra="forbid"`):
  - `CanonTarget(mode: ScopeMode, ids: tuple[str, ...])`: ids sorted and unique.
  - `CanonScope(agents: CanonTarget | None, tools: CanonTarget | None)`: an `ALL_EXCEPT` target with no ids becomes `None`.
  - `CanonRule(instructions: str, definitions: str | None, safe: str | None, violates: str | None, examples: tuple[Example, ...])`: empty strings become `None`. Example order is kept.
  - `CanonPolicy(name, description, status, enforcement, severity, monitored_surfaces, enforced_surfaces, categories, rule: CanonRule | None, scope: CanonScope)`: surfaces and categories sorted and unique, empty description becomes `None`. `rule` is `None` for built-ins.
  - `LivePolicy(id: str, source: Source, is_added_to_account: bool, policy: CanonPolicy)`.
- Produces, in `racpolicy.normalize`:
  - `canon_from_api(node: dict) -> CanonPolicy`, `live_from_api(node: dict) -> LivePolicy`. Both raise `ApiError` on an unexpected shape.
  - `canon_from_desired(desired: DesiredPolicy, scope: CanonScope) -> CanonPolicy`.
  - `create_input(policy: CanonPolicy) -> dict`: API create shape (plain lists).
  - `update_input(policy_id: str, live: CanonPolicy, want: CanonPolicy) -> dict | None`: only changed fields, `{values: [...]}` wrappers, full rule, full scope. `None` when nothing differs.
- Produces for tests: `tests.helpers.api_node(**overrides) -> dict`, a realistic API policy node that matches `policy_data()`.

- [ ] **Step 1: Append the API node builder to the test helpers**

```python file=tests/helpers.py append


def api_node(**overrides: Any) -> dict[str, Any]:
    """A custom policy as the Graph API returns it. Matches policy_data() by default."""
    node: dict[str, Any] = {
        "id": "00000000-0000-4000-8000-000000000001",
        "name": "No PII in prompts",
        "description": None,
        "status": "INACTIVE",
        "enforcementType": "MONITOR",
        "severity": "HIGH",
        "source": "CUSTOM",
        "enforcedSurfaces": ["PROMPT"],
        "monitoredSurfaces": ["PROMPT"],
        "categories": [],
        "isAddedToAccount": True,
        "lastUpdatedAt": "2026-11-30T12:00:00Z",
        "enforcementTypeAvailability": [],
        "naturalLanguageRule": {
            "instructions": "Flag prompts that contain personal data.",
            "definitions": None,
            "safe": None,
            "violates": None,
            "examples": [],
        },
        "scope": {"agents": None, "tools": None},
    }
    node.update(overrides)
    return node
```

- [ ] **Step 2: Write the failing tests**

```python file=tests/test_normalize.py
import pytest

from racpolicy.canon import CanonRule, CanonScope, CanonTarget
from racpolicy.errors import ApiError
from racpolicy.models import DesiredPolicy, Enforcement, ScopeMode, Source, Status, Surface
from racpolicy.normalize import (
    canon_from_api,
    canon_from_desired,
    create_input,
    live_from_api,
    update_input,
)
from racpolicy.output import register_secret
from tests.helpers import api_node, policy_data

AGENT = "00000000-0000-4000-8000-0000000000a1"
AGENT_2 = "00000000-0000-4000-8000-0000000000a2"


def desired(**overrides):
    return DesiredPolicy.model_validate(policy_data(**overrides))


def want(**overrides):
    return canon_from_desired(desired(**overrides), CanonScope())


def test_a_file_and_the_api_agree_on_the_default_policy():
    assert canon_from_desired(desired(), CanonScope()) == canon_from_api(api_node())


def test_null_and_empty_values_normalize_the_same_way():
    node = api_node(
        description="",
        scope={"agents": None, "tools": {"mode": "ALL_EXCEPT", "ids": []}},
        monitoredSurfaces=["TOOL_CALL", "PROMPT"],
        categories=[{"name": "pii"}, {"name": "pci"}],
    )
    node["naturalLanguageRule"].update(definitions="", safe="", violates="")
    policy = canon_from_api(node)
    assert policy.description is None
    assert policy.scope == CanonScope()
    assert policy.monitored_surfaces == (Surface.PROMPT, Surface.TOOL_CALL)
    assert policy.categories == ("pci", "pii")
    assert policy.rule.definitions is None and policy.rule.safe is None


def test_scope_ids_are_sorted_and_unique():
    agents = {"mode": "ONLY", "ids": [AGENT_2, AGENT, AGENT]}
    node = api_node(scope={"agents": agents, "tools": None})
    assert canon_from_api(node).scope.agents == CanonTarget(
        mode=ScopeMode.ONLY, ids=(AGENT, AGENT_2)
    )


def test_a_built_in_policy_has_no_rule():
    live = live_from_api(api_node(source="BUILT_IN", naturalLanguageRule=None))
    assert live.source is Source.BUILT_IN
    assert live.policy.rule is None
    assert live.id == "00000000-0000-4000-8000-000000000001"
    assert live.is_added_to_account is True


def test_examples_keep_their_order():
    node = api_node()
    node["naturalLanguageRule"]["examples"] = [
        {"classification": "VIOLATES", "content": "b"},
        {"classification": "SAFE", "content": "a"},
    ]
    contents = [e.content for e in canon_from_api(node).rule.examples]
    assert contents == ["b", "a"]


@pytest.mark.parametrize(
    "node",
    [
        api_node(status="PAUSED"),
        {key: value for key, value in api_node().items() if key != "severity"},
        api_node(scope="everything"),
    ],
)
def test_an_unexpected_shape_is_an_api_error(node):
    with pytest.raises(ApiError, match="unexpected shape"):
        canon_from_api(node)


def test_create_input_for_a_full_policy():
    scope = CanonScope(agents=CanonTarget(mode=ScopeMode.ONLY, ids=(AGENT,)))
    policy = canon_from_desired(
        desired(
            description="Flags card numbers.",
            status="ACTIVE",
            categories=["pci"],
            rule={
                "instructions": "Flag card numbers.",
                "safe": "Last four only.",
                "examples": [{"classification": "VIOLATES", "content": "4111"}],
            },
        ),
        scope,
    )
    assert create_input(policy) == {
        "name": "No PII in prompts",
        "description": "Flags card numbers.",
        "status": "ACTIVE",
        "enforcementType": "MONITOR",
        "severity": "HIGH",
        "monitoredSurfaces": ["PROMPT"],
        "enforcedSurfaces": ["PROMPT"],
        "categories": ["pci"],
        "naturalLanguageRule": {
            "instructions": "Flag card numbers.",
            "safe": "Last four only.",
            "examples": [{"classification": "VIOLATES", "content": "4111"}],
        },
        "scope": {"agents": {"mode": "ONLY", "ids": [AGENT]}},
    }


def test_create_input_omits_empty_optional_fields():
    item = create_input(want())
    assert set(item) == {
        "name",
        "status",
        "enforcementType",
        "severity",
        "monitoredSurfaces",
        "enforcedSurfaces",
        "naturalLanguageRule",
    }


def test_create_input_needs_a_rule():
    built_in = canon_from_api(api_node(source="BUILT_IN", naturalLanguageRule=None))
    with pytest.raises(ValueError, match="needs a rule"):
        create_input(built_in)


def test_update_input_is_none_when_nothing_changed():
    assert update_input("p1", want(), want()) is None


def test_update_input_sends_only_changed_fields():
    live = want()
    new = want(status="ACTIVE", enforcement="BLOCK")
    assert update_input("p1", live, new) == {
        "policyId": "p1",
        "status": "ACTIVE",
        "enforcementType": Enforcement.BLOCK.value,
    }


def test_update_input_wraps_surfaces_and_categories():
    live = want()
    new = want(monitored_surfaces=["PROMPT", "TOOL_CALL"], categories=["pci"])
    item = update_input("p1", live, new)
    assert item["monitoredSurfaces"] == {"values": ["PROMPT", "TOOL_CALL"]}
    assert item["categories"] == {"values": ["pci"]}
    assert "enforcedSurfaces" not in item


def test_update_input_clears_with_explicit_empty_values():
    live = canon_from_desired(desired(description="old", categories=["pci"]), CanonScope())
    item = update_input("p1", live, want())
    assert item["description"] == ""
    assert item["categories"] == {"values": []}


def test_update_input_sends_the_full_rule():
    live = canon_from_desired(
        desired(rule={"instructions": "old", "safe": "keep me", "violates": "and me"}), CanonScope()
    )
    new = canon_from_desired(
        desired(rule={"instructions": "new", "safe": "keep me", "violates": "and me"}), CanonScope()
    )
    assert update_input("p1", live, new)["naturalLanguageRule"] == {
        "instructions": "new",
        "safe": "keep me",
        "violates": "and me",
    }


def test_update_input_sends_the_full_scope_and_an_empty_scope_to_clear():
    scoped = CanonScope(agents=CanonTarget(mode=ScopeMode.ONLY, ids=(AGENT,)))
    live = canon_from_desired(desired(), CanonScope())
    new = canon_from_desired(desired(), scoped)
    assert update_input("p1", live, new)["scope"] == {"agents": {"mode": "ONLY", "ids": [AGENT]}}
    assert update_input("p1", new, live)["scope"] == {}


def test_canonical_policies_compare_by_value():
    assert want() == want()
    assert want(status="ACTIVE") != want()
    assert CanonRule(instructions="x") == CanonRule(instructions="x", safe="")
    assert want().status is Status.INACTIVE


SECRET = 'fake\\secret"value-0123456789'


@pytest.fixture
def secret():
    register_secret(SECRET)
    return SECRET


def _assert_clean(error, field):
    text = str(error.value)
    assert SECRET not in text
    assert "value-0123456789" not in text
    assert field in text
    assert "unexpected shape" in text


def test_an_error_for_a_bad_status_does_not_echo_the_server_value(secret):
    with pytest.raises(ApiError) as error:
        canon_from_api(api_node(status=secret))
    _assert_clean(error, "status")


def test_an_error_for_a_bad_source_does_not_echo_the_server_value(secret):
    with pytest.raises(ApiError) as error:
        live_from_api(api_node(source=secret))
    _assert_clean(error, "source")


def test_an_error_for_a_bad_scope_mode_does_not_echo_the_server_value(secret):
    node = api_node(scope={"agents": {"mode": secret, "ids": []}, "tools": None})
    with pytest.raises(ApiError) as error:
        canon_from_api(node)
    _assert_clean(error, "scope.agents.mode")


# M2: identity fields from the server are validated, never coerced.
@pytest.mark.parametrize("bad", [None, 123, "", "   ", ["x"]], ids=repr)
def test_a_policy_id_that_is_not_a_non_empty_string_is_an_api_error(bad):
    with pytest.raises(ApiError, match="invalid fields: id") as error:
        live_from_api(api_node(id=bad))
    assert "None" not in str(error.value) and "123" not in str(error.value)


def test_a_missing_policy_id_is_an_api_error():
    node = {k: v for k, v in api_node().items() if k != "id"}
    with pytest.raises(ApiError, match="missing key 'id'"):
        live_from_api(node)


@pytest.mark.parametrize(
    "ids",
    ["abc", {"a": 1}, 7, [AGENT, 5], [AGENT, None]],
    ids=["string", "dict", "int", "int-member", "null-member"],
)
def test_scope_ids_must_be_a_list_of_strings(ids):
    node = api_node(scope={"agents": {"mode": "ONLY", "ids": ids}, "tools": None})
    with pytest.raises(ApiError, match="invalid fields: scope.agents.ids"):
        canon_from_api(node)


def test_a_bad_scope_ids_error_does_not_echo_the_server_value(secret):
    node = api_node(scope={"agents": None, "tools": {"mode": "ONLY", "ids": secret}})
    with pytest.raises(ApiError) as error:
        canon_from_api(node)
    _assert_clean(error, "scope.tools.ids")
```

- [ ] **Step 3: Run them and confirm they fail**

Run: `python -m pytest tests/test_normalize.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'racpolicy.canon'`

- [ ] **Step 4: Write the canonical models**

```python file=src/racpolicy/canon.py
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
```

- [ ] **Step 5: Write the normalization module**

```python file=src/racpolicy/normalize.py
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
```

- [ ] **Step 6: Run the tests and lint**

Run: `python -m pytest -q && ruff check src tests`
Expected: all pass, `All checks passed!`

- [ ] **Step 7: Commit**

```bash
git add src/racpolicy/canon.py src/racpolicy/normalize.py tests/helpers.py tests/test_normalize.py
git commit -m "Add the canonical policy form and API normalization"
```

---

### Task 8: Name resolution and the in-memory fake tenant

**Files:**
- Create: `src/racpolicy/resolve.py`, `tests/fake_tenant.py`
- Test: `tests/test_resolve.py`

**Interfaces:**
- Consumes: `DesiredPolicy` (Task 3); `CanonScope`, `CanonTarget` (Task 7); `ConfigError` (Task 1); a client with `find_agents_by_name`, `find_tools_by_name`, `list_categories`.
- Produces, in `racpolicy.resolve`:
  - `Resolved(scopes: dict[str, CanonScope], agent_names: dict[str, str], tool_names: dict[str, str])`, a frozen dataclass. `scopes` is keyed by policy key. The name maps are id to name.
  - `resolve(client, policies: Mapping[str, DesiredPolicy]) -> Resolved`. Resolves scope names with exact matching (case ignored) and validates categories. Raises one `ConfigError` listing every problem. Makes no API call for anything the policies do not use.
- Produces for tests, in `tests/fake_tenant.py`: `FakeTenant(agents=None, tools=None, categories=())`, a context manager that mirrors the client's read methods and records `calls`. Task 14 extends it with the mutation methods.

- [ ] **Step 1: Write the fake tenant (read side)**

```python file=tests/fake_tenant.py
"""An in-memory stand-in for GraphClient. It speaks the client's interface and stores
policies in the API's own node shape, so normalize.py is exercised for real."""

import copy
from typing import Any

from tests.helpers import api_node


class FakeTenant:
    def __init__(
        self,
        agents: dict[str, str] | None = None,
        tools: dict[str, str] | None = None,
        categories: tuple[str, ...] = (),
    ) -> None:
        self.agents = dict(agents or {})
        self.tools = dict(tools or {})
        self.categories = list(categories)
        self.policies: dict[str, dict[str, Any]] = {}
        self.calls: list[str] = []
        self._counter = 0

    def __enter__(self) -> "FakeTenant":
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None

    def new_id(self) -> str:
        self._counter += 1
        return f"00000000-0000-4000-8000-{self._counter:012d}"

    def add_policy(self, **overrides: Any) -> dict[str, Any]:
        """Seed a policy. Keyword arguments replace API node fields."""
        node = api_node(**{"id": self.new_id(), **overrides})
        self.policies[node["id"]] = node
        return node

    def list_policies(self, *, names=None, sources=None) -> list[dict[str, Any]]:
        self.calls.append("list_policies")
        wanted = {n.casefold() for n in names} if names else None
        return [
            copy.deepcopy(node)
            for node in self.policies.values()
            if (wanted is None or node["name"].casefold() in wanted)
            and (not sources or node["source"] in sources)
        ]

    @staticmethod
    def _by_name(table: dict[str, str], names) -> list[dict[str, str]]:
        wanted = {n.casefold() for n in names}
        return [{"id": i, "name": n} for i, n in table.items() if n.casefold() in wanted]

    @staticmethod
    def _by_id(table: dict[str, str], ids) -> list[dict[str, str]]:
        return [{"id": i, "name": table[i]} for i in ids if i in table]

    def find_agents_by_name(self, names) -> list[dict[str, str]]:
        self.calls.append("find_agents_by_name")
        return self._by_name(self.agents, names)

    def find_agents_by_id(self, ids) -> list[dict[str, str]]:
        self.calls.append("find_agents_by_id")
        return self._by_id(self.agents, ids)

    def find_tools_by_name(self, names) -> list[dict[str, str]]:
        self.calls.append("find_tools_by_name")
        return self._by_name(self.tools, names)

    def find_tools_by_id(self, ids) -> list[dict[str, str]]:
        self.calls.append("find_tools_by_id")
        return self._by_id(self.tools, ids)

    def list_categories(self) -> list[str]:
        self.calls.append("list_categories")
        return list(self.categories)
```

- [ ] **Step 2: Write the failing tests**

```python file=tests/test_resolve.py
import pytest

from racpolicy.canon import CanonScope, CanonTarget
from racpolicy.errors import ConfigError
from racpolicy.models import DesiredPolicy, ScopeMode
from racpolicy.resolve import resolve
from tests.fake_tenant import FakeTenant
from tests.helpers import policy_data

A1 = "00000000-0000-4000-8000-0000000000a1"
A2 = "00000000-0000-4000-8000-0000000000a2"
A3 = "00000000-0000-4000-8000-0000000000a3"


def policy(**overrides):
    return DesiredPolicy.model_validate(policy_data(**overrides))


def tenant(**kwargs):
    return FakeTenant(
        agents={A1: "Finance Assistant", A2: "Support Bot"},
        tools={"t-search": "web_search", "t-mail": "send_email"},
        categories=("pci", "pii"),
        **kwargs,
    )


def test_policies_without_scope_or_categories_make_no_api_calls():
    fake = tenant()
    resolved = resolve(fake, {"a": policy()})
    assert resolved.scopes == {"a": CanonScope()}
    assert fake.calls == []


def test_names_resolve_to_ids_ignoring_case():
    fake = tenant()
    policies = {
        "a": policy(scope={"agents": {"mode": "ONLY", "names": ["finance assistant"]}}),
        "b": policy(
            name="Other",
            scope={
                "agents": {"mode": "ALL_EXCEPT", "names": ["Support Bot", "Finance Assistant"]},
                "tools": {"mode": "ONLY", "names": ["WEB_SEARCH"]},
            },
        ),
    }
    resolved = resolve(fake, policies)
    assert resolved.scopes["a"].agents == CanonTarget(mode=ScopeMode.ONLY, ids=(A1,))
    assert resolved.scopes["b"].agents == CanonTarget(mode=ScopeMode.ALL_EXCEPT, ids=(A1, A2))
    assert resolved.scopes["b"].tools == CanonTarget(mode=ScopeMode.ONLY, ids=("t-search",))
    assert resolved.agent_names == {A1: "Finance Assistant", A2: "Support Bot"}
    assert resolved.tool_names == {"t-search": "web_search"}


def test_each_name_is_looked_up_once_across_policies():
    fake = tenant()
    scope = {"agents": {"mode": "ONLY", "names": ["Finance Assistant"]}}
    resolve(fake, {"a": policy(scope=scope), "b": policy(name="B", scope=scope)})
    assert fake.calls == ["find_agents_by_name"]


def test_an_unknown_name_fails_and_names_the_policies_that_use_it():
    scope = {"agents": {"mode": "ONLY", "names": ["Ghost"]}}
    with pytest.raises(ConfigError) as error:
        resolve(tenant(), {"a": policy(scope=scope), "b": policy(name="B", scope=scope)})
    assert "agent 'Ghost'" in str(error.value)
    assert "a, b" in str(error.value)
    assert "no discovered agent" in str(error.value)


def test_a_name_matching_two_agents_fails_and_lists_both_ids():
    fake = tenant()
    fake.agents[A3] = "finance assistant"
    scope = {"agents": {"mode": "ONLY", "names": ["Finance Assistant"]}}
    with pytest.raises(ConfigError) as error:
        resolve(fake, {"a": policy(scope=scope)})
    assert "matches 2 agents" in str(error.value)
    assert A1 in str(error.value) and A3 in str(error.value)


def test_every_problem_is_reported_at_once():
    policies = {
        "a": policy(
            categories=["nope"],
            scope={
                "agents": {"mode": "ONLY", "names": ["Ghost"]},
                "tools": {"mode": "ONLY", "names": ["ghost_tool"]},
            },
        )
    }
    with pytest.raises(ConfigError) as error:
        resolve(tenant(), policies)
    assert len(error.value.problems) == 3
    text = str(error.value)
    assert "agent 'Ghost'" in text and "tool 'ghost_tool'" in text and "category 'nope'" in text
    assert "valid categories: pci, pii" in text


def test_known_categories_pass():
    fake = tenant()
    resolve(fake, {"a": policy(categories=["pii", "pci"])})
    assert fake.calls == ["list_categories"]
```

- [ ] **Step 3: Run them and confirm they fail**

Run: `python -m pytest tests/test_resolve.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'racpolicy.resolve'`

- [ ] **Step 4: Write the implementation**

```python file=src/racpolicy/resolve.py
"""Turn scope names into IDs and check category names. Matching is exact, ignoring case."""

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from racpolicy.canon import CanonScope, CanonTarget
from racpolicy.errors import ConfigError
from racpolicy.models import DesiredPolicy, ScopeTarget


@dataclass(frozen=True)
class Resolved:
    scopes: dict[str, CanonScope]  # policy key -> scope as IDs
    agent_names: dict[str, str]  # id -> name
    tool_names: dict[str, str]


def _wanted(policies: Mapping[str, DesiredPolicy], dimension: str) -> dict[str, dict[str, Any]]:
    """casefolded name -> {"name": as written, "keys": [policy keys that use it]}."""
    wanted: dict[str, dict[str, Any]] = {}
    for key, policy in policies.items():
        target: ScopeTarget | None = getattr(policy.scope, dimension)
        for name in target.names if target else ():
            entry = wanted.setdefault(name.casefold(), {"name": name, "keys": []})
            entry["keys"].append(key)
    return wanted


def _match(
    kind: str,
    wanted: dict[str, dict[str, Any]],
    lookup: Callable[[Sequence[str]], list[dict[str, Any]]],
) -> tuple[dict[str, str], dict[str, str], list[str]]:
    """Returns (casefolded name -> id, id -> name, problems)."""
    if not wanted:
        return {}, {}, []
    found = lookup([entry["name"] for entry in wanted.values()])
    by_name: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for node in found:
        by_name[node["name"].casefold()].append(node)
    ids: dict[str, str] = {}
    names: dict[str, str] = {}
    problems: list[str] = []
    for folded, entry in wanted.items():
        matches = by_name.get(folded, [])
        users = ", ".join(sorted(set(entry["keys"])))
        label = f"{kind} {entry['name']!r} (used by {users})"
        if not matches:
            problems.append(f"{label} matches no discovered {kind}")
        elif len(matches) > 1:
            listed = ", ".join(sorted(str(m["id"]) for m in matches))
            problems.append(f"{label} matches {len(matches)} {kind}s: {listed}")
        else:
            ids[folded] = str(matches[0]["id"])
            names[str(matches[0]["id"])] = matches[0]["name"]
    return ids, names, problems


def _target(target: ScopeTarget | None, ids: dict[str, str]) -> CanonTarget | None:
    if target is None:
        return None
    return CanonTarget(mode=target.mode, ids=tuple(ids[n.casefold()] for n in target.names))


def resolve(client: Any, policies: Mapping[str, DesiredPolicy]) -> Resolved:
    agent_ids, agent_names, problems = _match(
        "agent", _wanted(policies, "agents"), client.find_agents_by_name
    )
    tool_ids, tool_names, tool_problems = _match(
        "tool", _wanted(policies, "tools"), client.find_tools_by_name
    )
    problems += tool_problems

    used = {category for policy in policies.values() for category in policy.categories}
    if used:
        valid = set(client.list_categories())
        listed = ", ".join(sorted(valid))
        for category in sorted(used - valid):
            problems.append(f"category {category!r} does not exist; valid categories: {listed}")
    if problems:
        raise ConfigError(*problems)

    scopes = {
        key: CanonScope(
            agents=_target(policy.scope.agents, agent_ids),
            tools=_target(policy.scope.tools, tool_ids),
        )
        for key, policy in policies.items()
    }
    return Resolved(scopes=scopes, agent_names=agent_names, tool_names=tool_names)
```

- [ ] **Step 5: Run the tests and lint**

Run: `python -m pytest -q && ruff check src tests`
Expected: all pass, `All checks passed!`

- [ ] **Step 6: Commit**

```bash
git add src/racpolicy/resolve.py tests/fake_tenant.py tests/test_resolve.py
git commit -m "Add exact-match name resolution and the in-memory fake tenant"
```

---
### Task 9: Snapshot and the `capture` command

**Files:**
- Create: `src/racpolicy/snapshot.py`, `src/racpolicy/cli.py`, `src/racpolicy/__main__.py`
- Test: `tests/test_snapshot.py`, `tests/test_cli_capture.py`

**Interfaces:**
- Consumes: `read_mapping`, `write_yaml`, `SNAPSHOT_MAX_BYTES` (Task 2); `validate`, `load_environment`, `snapshot_path`, `format_problems` (Task 4); `CanonPolicy`, `CanonScope`, `CanonTarget`, `LivePolicy` (Task 7); `live_from_api` (Task 7); `PipelineError`, `ConfigError` (Task 1); `emit`, `register_secret`, `pin_loggers` (Task 5); `GraphClient` (Task 6); models (Task 3).
- Produces, in `racpolicy.snapshot`:
  - `SnapshotPolicy(id, key | None, source, policy: CanonPolicy, scope_names: ScopeNames, baseline: CanonPolicy | None, baseline_scope_names: ScopeNames)`; `ScopeNames(agents: dict[str, str], tools: dict[str, str])` maps IDs to names for readability only.
  - `Snapshot(captured_at: str, tenant: str, policies: tuple[SnapshotPolicy, ...])` with `managed() -> dict[str, SnapshotPolicy]` (by key), `by_id() -> dict[str, SnapshotPolicy]`, and `with_policies(policies) -> Snapshot`.
  - `load_snapshot(path: Path, tenant: str) -> Snapshot | None` (None when the file does not exist; raises `ConfigError` on a wrong tenant, a duplicate key or ID, a managed record with no baseline, or an invalid file).
  - `save_snapshot(path: Path, snapshot: Snapshot) -> None`, deterministic, records sorted by key then ID.
  - `names_for(scope: CanonScope, agent_names: dict[str, str], tool_names: dict[str, str]) -> ScopeNames`.
  - `merge_capture(previous: Snapshot | None, live: Sequence[LivePolicy], names: Names, tenant: str, captured_at: str) -> Snapshot`: refreshes every record's `policy`, keeps `key` and `baseline` as they were, adds unmanaged records for new policies, and drops records whose policy is gone only if they were unmanaged. A managed record whose policy is gone is kept (apply decides what to do).
  - `capture_names(client, live: Sequence[LivePolicy]) -> Names` where `Names(agents: dict[str,str], tools: dict[str,str])`.
- Produces, in `racpolicy.cli`: `app` (a `typer.Typer`), the `guarded` decorator that turns `PipelineError` into exit 2, `open_client(config) -> GraphClient`, and the `capture` command. Later tasks add `plan`, `check`, `apply`.

- [ ] **Step 1: Write the failing snapshot tests**

```python file=tests/test_snapshot.py
import pytest
import yaml

from racpolicy.canon import CanonScope, CanonTarget
from racpolicy.errors import ConfigError
from racpolicy.models import ScopeMode
from racpolicy.normalize import canon_from_api, live_from_api
from racpolicy.snapshot import (
    Names,
    ScopeNames,
    Snapshot,
    SnapshotPolicy,
    capture_names,
    load_snapshot,
    merge_capture,
    names_for,
    save_snapshot,
)
from tests.fake_tenant import FakeTenant
from tests.helpers import api_node

TENANT = "example.my.rubrik.com"
NOW = "2026-12-01T10:00:00Z"
A1 = "00000000-0000-4000-8000-0000000000a1"


def record(node=None, **fields):
    node = node or api_node()
    base = {
        "id": node["id"],
        "source": node["source"],
        "policy": canon_from_api(node),
    }
    base.update(fields)
    return SnapshotPolicy(**base)


def managed(node=None, key="no-pii"):
    node = node or api_node()
    return record(node, key=key, baseline=canon_from_api(node))


def snapshot(*records):
    return Snapshot(captured_at=NOW, tenant=TENANT, policies=tuple(records))


def test_save_and_load_round_trip(tmp_path):
    scoped = api_node(
        id="00000000-0000-4000-8000-000000000002",
        name="Scoped",
        scope={"agents": {"mode": "ONLY", "ids": [A1]}, "tools": None},
    )
    node_scope = canon_from_api(scoped).scope
    names = names_for(node_scope, {A1: "Finance Assistant"}, {})
    original = snapshot(
        managed(),
        record(scoped, key="scoped", baseline=canon_from_api(scoped), scope_names=names),
        record(api_node(id="00000000-0000-4000-8000-000000000003", source="BUILT_IN")),
    )
    path = tmp_path / "state" / "dev.snapshot.yaml"
    save_snapshot(path, original)
    loaded = load_snapshot(path, TENANT)
    assert loaded == original
    assert "Finance Assistant" in path.read_text()


def test_save_is_deterministic_and_sorted(tmp_path):
    first = managed(api_node(id="00000000-0000-4000-8000-00000000000b"), key="zeta")
    second = managed(api_node(id="00000000-0000-4000-8000-00000000000a", name="A"), key="alpha")
    unmanaged = record(api_node(id="00000000-0000-4000-8000-000000000001", name="U"))
    path = tmp_path / "s.yaml"
    save_snapshot(path, snapshot(first, unmanaged, second))
    once = path.read_bytes()
    save_snapshot(path, snapshot(second, first, unmanaged))
    assert path.read_bytes() == once
    text = once.decode()
    unmanaged_id = "id: 00000000-0000-4000-8000-000000000001"
    assert text.index("key: alpha") < text.index("key: zeta") < text.index(unmanaged_id)
    assert text.startswith("# Generated")


def test_a_missing_snapshot_is_none(tmp_path):
    assert load_snapshot(tmp_path / "nope.yaml", TENANT) is None


def test_a_wrong_tenant_is_an_error(tmp_path):
    path = tmp_path / "s.yaml"
    save_snapshot(path, snapshot(managed()))
    with pytest.raises(ConfigError, match="tenant"):
        load_snapshot(path, "other.my.rubrik.com")


def test_duplicate_keys_are_errors(tmp_path):
    path = tmp_path / "s.yaml"
    other = api_node(id="00000000-0000-4000-8000-000000000002", name="Other")
    save_snapshot(path, snapshot(managed(), managed(other, key="no-pii")))
    with pytest.raises(ConfigError, match="duplicate key"):
        load_snapshot(path, TENANT)


def test_duplicate_ids_are_errors(tmp_path):
    path = tmp_path / "s.yaml"
    save_snapshot(path, snapshot(managed(), managed(key="other-key")))
    with pytest.raises(ConfigError, match="duplicate id"):
        load_snapshot(path, TENANT)


def edit_saved(tmp_path, record_, change):
    """Save a valid snapshot, then hand-edit the record the way a person could."""
    path = tmp_path / "s.yaml"
    save_snapshot(path, snapshot(record_))
    data = yaml.safe_load(path.read_text())
    change(data["policies"][0])
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return path


def test_a_managed_record_needs_a_baseline(tmp_path):
    path = edit_saved(tmp_path, managed(), lambda r: r.pop("baseline"))
    with pytest.raises(ConfigError, match="baseline"):
        load_snapshot(path, TENANT)


def test_a_managed_record_must_be_custom(tmp_path):
    path = edit_saved(tmp_path, managed(), lambda r: r.update(source="BUILT_IN"))
    with pytest.raises(ConfigError, match="CUSTOM"):
        load_snapshot(path, TENANT)


def test_an_unmanaged_record_may_not_carry_a_baseline(tmp_path):
    baseline = canon_from_api(api_node()).model_dump(mode="json", exclude_none=True)
    path = edit_saved(tmp_path, record(), lambda r: r.update(baseline=baseline))
    with pytest.raises(ConfigError, match="baseline"):
        load_snapshot(path, TENANT)


def test_a_hand_edited_bad_key_is_a_readable_error(tmp_path):
    path = tmp_path / "s.yaml"
    save_snapshot(path, snapshot(managed()))
    path.write_text(path.read_text().replace("key: no-pii", "key: No_Pii"))
    with pytest.raises(ConfigError) as error:
        load_snapshot(path, TENANT)
    assert str(path) in str(error.value)
    assert "key" in str(error.value)


def test_names_for_keeps_only_ids_in_the_scope():
    scope = CanonScope(
        agents=CanonTarget(mode=ScopeMode.ONLY, ids=(A1,)),
        tools=CanonTarget(mode=ScopeMode.ALL_EXCEPT, ids=("t1", "t-gone")),
    )
    names = names_for(scope, {A1: "Finance", "other": "x"}, {"t1": "search"})
    assert names == ScopeNames(agents={A1: "Finance"}, tools={"t1": "search"})


def test_capture_names_looks_up_only_ids_that_are_used():
    fake = FakeTenant(agents={A1: "Finance"}, tools={"t1": "search"})
    scoped = api_node(scope={"agents": {"mode": "ONLY", "ids": [A1]}, "tools": None})
    names = capture_names(fake, [live_from_api(scoped)])
    assert names == Names(agents={A1: "Finance"}, tools={})
    assert fake.calls == ["find_agents_by_id"]


def test_capture_names_makes_no_calls_when_nothing_is_scoped():
    fake = FakeTenant()
    assert capture_names(fake, [live_from_api(api_node())]) == Names(agents={}, tools={})
    assert fake.calls == []


def test_merge_capture_creates_unmanaged_records_on_first_run():
    live = [live_from_api(api_node())]
    merged = merge_capture(None, live, Names({}, {}), TENANT, NOW)
    assert [(r.key, r.baseline) for r in merged.policies] == [(None, None)]
    assert merged.tenant == TENANT and merged.captured_at == NOW


def test_merge_capture_refreshes_policy_but_never_the_baseline_or_key():
    old_node = api_node()
    previous = snapshot(managed(old_node))
    changed = api_node(status="ACTIVE")
    merged = merge_capture(previous, [live_from_api(changed)], Names({}, {}), TENANT, NOW)
    only = merged.policies[0]
    assert only.key == "no-pii"
    assert only.policy.status.value == "ACTIVE"
    assert only.baseline == canon_from_api(old_node)
    assert only.baseline.status.value == "INACTIVE"


def test_merge_capture_adds_new_and_drops_vanished_unmanaged_but_keeps_managed():
    kept = managed()
    vanished_unmanaged = record(api_node(id="00000000-0000-4000-8000-0000000000ff", name="Gone"))
    previous = snapshot(kept, vanished_unmanaged)
    new = api_node(id="00000000-0000-4000-8000-000000000009", name="New")
    merged = merge_capture(previous, [live_from_api(new)], Names({}, {}), TENANT, NOW)
    by_id = merged.by_id()
    assert set(by_id) == {kept.id, new["id"]}
    assert by_id[kept.id].key == "no-pii"
    assert by_id[new["id"]].key is None


def test_merge_capture_keeps_the_scope_names_of_the_baseline():
    scoped = api_node(scope={"agents": {"mode": "ONLY", "ids": [A1]}, "tools": None})
    scope = canon_from_api(scoped).scope
    names = names_for(scope, {A1: "Finance"}, {})
    previous = snapshot(
        record(scoped, key="s", baseline=canon_from_api(scoped), baseline_scope_names=names)
    )
    merged = merge_capture(
        previous, [live_from_api(scoped)], Names(agents={A1: "Renamed"}, tools={}), TENANT, NOW
    )
    only = merged.policies[0]
    assert only.scope_names.agents == {A1: "Renamed"}
    assert only.baseline_scope_names.agents == {A1: "Finance"}
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_snapshot.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'racpolicy.snapshot'`

- [ ] **Step 3: Write the snapshot module**

```python file=src/racpolicy/snapshot.py
"""The generated snapshot: one record per tenant policy, plus ownership and a baseline.

A record with a key is managed by the repo. A record without one is unmanaged. The
baseline is the policy as the pipeline last applied or confirmed it, so drift means
the live policy differs from its baseline. capture never changes a baseline.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Self

from pydantic import Field, model_validator

from racpolicy.canon import CanonPolicy, CanonScope, LivePolicy
from racpolicy.errors import ConfigError
from racpolicy.loader import validate
from racpolicy.models import Key, Source, Strict
from racpolicy.yamlio import SNAPSHOT_MAX_BYTES, read_mapping, write_yaml

HEADER = (
    "# Generated by racpolicy. Do not edit by hand.\n"
    "# It records which policies the repo manages and what they looked like when last applied.\n"
)


class ScopeNames(Strict):
    """ID to name maps for the IDs in a scope. For readability only; scope is compared by ID."""

    agents: dict[str, str] = Field(default_factory=dict)
    tools: dict[str, str] = Field(default_factory=dict)


@dataclass(frozen=True)
class Names:
    """Every agent and tool name captured, by ID."""

    agents: dict[str, str]
    tools: dict[str, str]


class SnapshotPolicy(Strict):
    id: str
    key: Key | None = None
    source: Source
    policy: CanonPolicy
    scope_names: ScopeNames = ScopeNames()
    baseline: CanonPolicy | None = None
    baseline_scope_names: ScopeNames = ScopeNames()

    @model_validator(mode="after")
    def _ownership_is_consistent(self) -> Self:
        if self.key is None:
            if self.baseline is not None:
                raise ValueError(f"{self.id}: an unmanaged record must not have a baseline")
            return self
        if self.source is not Source.CUSTOM:
            raise ValueError(f"{self.key}: a managed record must have source CUSTOM")
        if self.baseline is None:
            raise ValueError(f"{self.key}: a managed record needs a baseline")
        return self


class Snapshot(Strict):
    captured_at: str
    tenant: str
    policies: tuple[SnapshotPolicy, ...] = ()

    def managed(self) -> dict[str, SnapshotPolicy]:
        return {p.key: p for p in self.policies if p.key is not None}

    def by_id(self) -> dict[str, SnapshotPolicy]:
        return {p.id: p for p in self.policies}

    def with_policies(self, policies: Sequence[SnapshotPolicy]) -> "Snapshot":
        return self.model_copy(update={"policies": tuple(policies)})


def _sort_key(record: SnapshotPolicy) -> tuple[int, str, str]:
    return (0 if record.key else 1, record.key or "", record.id)


def load_snapshot(path: Path, tenant: str) -> Snapshot | None:
    if not path.exists():
        return None
    snapshot = validate(Snapshot, read_mapping(path, SNAPSHOT_MAX_BYTES), str(path))
    if snapshot.tenant != tenant:
        raise ConfigError(
            f"{path}: snapshot is for tenant {snapshot.tenant!r} but this environment uses "
            f"{tenant!r}; refusing to mix key-to-ID mappings between tenants"
        )
    problems = []
    for label, values in (
        ("key", [p.key for p in snapshot.policies if p.key]),
        ("id", [p.id for p in snapshot.policies]),
    ):
        problems += [
            f"{path}: duplicate {label} {value!r}"
            for value, count in Counter(values).items()
            if count > 1
        ]
    if problems:
        raise ConfigError(*problems)
    return snapshot


def save_snapshot(path: Path, snapshot: Snapshot) -> None:
    ordered = snapshot.with_policies(sorted(snapshot.policies, key=_sort_key))
    write_yaml(path, ordered.model_dump(mode="json", exclude_none=True), header=HEADER)


def names_for(
    scope: CanonScope, agent_names: dict[str, str], tool_names: dict[str, str]
) -> ScopeNames:
    """The names for just the IDs this scope mentions."""
    agent_ids = scope.agents.ids if scope.agents else ()
    tool_ids = scope.tools.ids if scope.tools else ()
    return ScopeNames(
        agents={i: agent_names[i] for i in agent_ids if i in agent_names},
        tools={i: tool_names[i] for i in tool_ids if i in tool_names},
    )


def capture_names(client: Any, live: Sequence[LivePolicy]) -> Names:
    """Look up names for every agent and tool ID the live policies mention."""
    agent_ids: set[str] = set()
    tool_ids: set[str] = set()
    for item in live:
        scope = item.policy.scope
        agent_ids.update(scope.agents.ids if scope.agents else ())
        tool_ids.update(scope.tools.ids if scope.tools else ())
    agents = client.find_agents_by_id(sorted(agent_ids)) if agent_ids else []
    tools = client.find_tools_by_id(sorted(tool_ids)) if tool_ids else []
    return Names(
        agents={node["id"]: node["name"] for node in agents},
        tools={node["id"]: node["name"] for node in tools},
    )


def merge_capture(
    previous: Snapshot | None,
    live: Sequence[LivePolicy],
    names: Names,
    tenant: str,
    captured_at: str,
) -> Snapshot:
    """Refresh what was observed. Keys and baselines are carried over untouched."""
    old = previous.by_id() if previous else {}
    live_ids = {item.id for item in live}
    records: list[SnapshotPolicy] = []
    for item in live:
        before = old.get(item.id)
        scope_names = names_for(item.policy.scope, names.agents, names.tools)
        if before is None:
            records.append(
                SnapshotPolicy(
                    id=item.id, source=item.source, policy=item.policy, scope_names=scope_names
                )
            )
        else:
            refreshed = {"source": item.source, "policy": item.policy, "scope_names": scope_names}
            records.append(before.model_copy(update=refreshed))
    # A managed record whose policy has vanished stays: plan decides what that means.
    records += [r for r in old.values() if r.id not in live_ids and r.key is not None]
    return Snapshot(captured_at=captured_at, tenant=tenant, policies=tuple(records))
```

- [ ] **Step 4: Run the snapshot tests**

Run: `python -m pytest tests/test_snapshot.py -q`
Expected: all pass.

- [ ] **Step 5: Write the failing capture CLI tests**

```python file=tests/test_cli_capture.py
import pytest
from typer.testing import CliRunner

from racpolicy import cli
from racpolicy.loader import snapshot_path
from racpolicy.snapshot import load_snapshot, save_snapshot
from tests.fake_tenant import FakeTenant
from tests.helpers import write_env

runner = CliRunner()
TENANT = "example.my.rubrik.com"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    write_env(tmp_path)
    monkeypatch.setenv("RAC_DEV_CLIENT_ID", "client|abc")
    monkeypatch.setenv("RAC_DEV_CLIENT_SECRET", "fake-secret-value-123456")
    return tmp_path


@pytest.fixture
def fake(monkeypatch):
    tenant = FakeTenant()
    monkeypatch.setattr(cli, "open_client", lambda config: tenant)
    return tenant


def run(repo, *args):
    return runner.invoke(cli.app, [*args, "--env", "dev", "--root", str(repo)])


def test_capture_writes_every_policy_and_marks_them_unmanaged(repo, fake):
    fake.add_policy(name="Custom one")
    fake.add_policy(name="Built-in one", source="BUILT_IN", naturalLanguageRule=None)
    result = run(repo, "capture")
    assert result.exit_code == 0, result.output
    saved = load_snapshot(snapshot_path(repo, "dev"), TENANT)
    assert sorted(r.policy.name for r in saved.policies) == ["Built-in one", "Custom one"]
    assert all(r.key is None for r in saved.policies)
    assert "2 policies" in result.output


def test_capture_twice_keeps_keys_and_baselines(repo, fake):
    node = fake.add_policy(name="Managed")
    assert run(repo, "capture").exit_code == 0
    path = snapshot_path(repo, "dev")
    saved = load_snapshot(path, TENANT)
    record = saved.policies[0].model_copy(
        update={"key": "managed", "baseline": saved.policies[0].policy}
    )
    save_snapshot(path, saved.with_policies([record]))
    fake.policies[node["id"]]["status"] = "ACTIVE"
    assert run(repo, "capture").exit_code == 0
    after = load_snapshot(path, TENANT).policies[0]
    assert after.key == "managed"
    assert after.policy.status.value == "ACTIVE"
    assert after.baseline.status.value == "INACTIVE"


def test_invalid_env_exits_2_without_reading_anything(repo, fake):
    result = runner.invoke(cli.app, ["capture", "--env", "../x", "--root", str(repo)])
    assert result.exit_code == 2
    assert "invalid --env" in result.output
    assert fake.calls == []


def test_a_missing_environment_file_exits_2(repo, fake):
    result = runner.invoke(cli.app, ["capture", "--env", "prod", "--root", str(repo)])
    assert result.exit_code == 2
    assert "does not exist" in result.output


def test_missing_credentials_exit_2_and_name_the_variables(tmp_path, monkeypatch):
    write_env(tmp_path)
    monkeypatch.delenv("RAC_DEV_CLIENT_ID", raising=False)
    monkeypatch.delenv("RAC_DEV_CLIENT_SECRET", raising=False)
    result = runner.invoke(cli.app, ["capture", "--env", "dev", "--root", str(tmp_path)])
    assert result.exit_code == 2
    assert "RAC_DEV_CLIENT_ID" in result.output and "RAC_DEV_CLIENT_SECRET" in result.output


def test_a_snapshot_for_another_tenant_exits_2(repo, fake):
    fake.add_policy()
    assert run(repo, "capture").exit_code == 0
    write_env(repo, tenant="other.my.rubrik.com")
    result = run(repo, "capture")
    assert result.exit_code == 2
    assert "tenant" in result.output


def test_an_unexpected_crash_is_scrubbed_and_exits_2(repo, monkeypatch):
    """The real open_client registers the secret from the environment. Only the
    client class is replaced, by one that crashes with the secret in its message."""
    secret = "fake-secret-value-123456"

    class Boom(FakeTenant):
        def __init__(self, tenant, client_id, client_secret):
            super().__init__()

        def list_policies(self, **kwargs):
            raise RuntimeError(f"boom with {secret}")

    monkeypatch.setattr(cli, "GraphClient", Boom)
    result = run(repo, "capture")
    assert result.exit_code == 2
    assert secret not in result.output
    assert "boom" in result.output


def test_bare_invocation_prints_usage():
    result = runner.invoke(cli.app, [])
    assert "capture" in result.output
```

- [ ] **Step 6: Run them and confirm they fail**

Run: `python -m pytest tests/test_cli_capture.py -q`
Expected: FAIL with `ImportError: cannot import name 'cli'`

- [ ] **Step 7: Write the CLI**

```python file=src/racpolicy/cli.py
"""Command-line entry points: capture, plan, apply, check."""

import functools
import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, ParamSpec, TypeVar

import typer

from racpolicy.client import GraphClient
from racpolicy.errors import ConfigError, PipelineError
from racpolicy.loader import load_environment, snapshot_path
from racpolicy.models import EnvironmentConfig
from racpolicy.normalize import live_from_api
from racpolicy.output import emit, pin_loggers, register_secret
from racpolicy.snapshot import capture_names, load_snapshot, merge_capture, save_snapshot

P = ParamSpec("P")
R = TypeVar("R")

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Manage Rubrik Agent Cloud policies as code.",
)

EnvOption = Annotated[str, typer.Option("--env", help="Environment name, e.g. dev.")]
RootOption = Annotated[Path, typer.Option("--root", help="Repo root.")]


@app.callback()
def main() -> None:
    """Manage Rubrik Agent Cloud custom policies as code."""


def guarded(command: Callable[P, R]) -> Callable[P, R]:
    """Turn every failure into exit 2 with a scrubbed message and no traceback."""

    @functools.wraps(command)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        pin_loggers()
        try:
            return command(*args, **kwargs)
        except (typer.Exit, typer.Abort):
            raise
        except PipelineError as error:
            for problem in error.problems:
                emit(f"error: {problem}", err=True)
        except Exception as error:  # noqa: BLE001 - last line of defence; the message is scrubbed
            emit(f"error: unexpected {type(error).__name__}: {error}", err=True)
        raise typer.Exit(2)

    return wrapper


def open_client(config: EnvironmentConfig) -> GraphClient:
    """Build a client from the credentials named in the environment file."""
    client_id = os.environ.get(config.client_id_env, "").strip()
    client_secret = os.environ.get(config.client_secret_env, "").strip()
    wanted = ((config.client_id_env, client_id), (config.client_secret_env, client_secret))
    missing = [name for name, value in wanted if not value]
    if missing:
        raise ConfigError(f"set the environment variable(s): {', '.join(missing)}")
    register_secret(client_secret)
    return GraphClient(config.tenant, client_id, client_secret)


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@app.command("capture")
@guarded
def capture_command(env: EnvOption, root: RootOption = Path(".")) -> None:
    """Snapshot every policy in the tenant. Run once to bootstrap, and any time to refresh."""
    config = load_environment(root, env)
    path = snapshot_path(root, env)
    previous = load_snapshot(path, config.tenant)
    with open_client(config) as client:
        live = [live_from_api(node) for node in client.list_policies()]
        names = capture_names(client, live)
    snapshot = merge_capture(previous, live, names, config.tenant, now())
    save_snapshot(path, snapshot)
    managed = len(snapshot.managed())
    emit(f"captured {len(snapshot.policies)} policies ({managed} managed) to {path}")
```

```python file=src/racpolicy/__main__.py
from racpolicy.cli import app

app(prog_name="racpolicy")
```

- [ ] **Step 8: Run the tests and lint**

Run: `python -m pytest -q && ruff check src tests`
Expected: all pass, `All checks passed!`

- [ ] **Step 9: Commit**

```bash
git add src/racpolicy/snapshot.py src/racpolicy/cli.py src/racpolicy/__main__.py tests/test_snapshot.py tests/test_cli_capture.py
git commit -m "Add the snapshot format and the capture command"
```

---

### Task 10: Dev-tenant checkpoint: capture a fixture and settle the open items

This task needs the real dev tenant and its credentials. It writes almost no product code. Its job is to turn the spec's open items (section 14) into facts before the planner is written against assumptions. **Stop here and report to the repo owner if any finding below contradicts the plan.**

**Files:**
- Create: `scripts/capture_fixture.py`, `tests/test_capture_fixture.py`, `tests/fixtures/README.md`
- Create (after running it): `tests/fixtures/policies.json`, `docs/api-findings.md`

**Interfaces:**
- Consumes: `GraphClient` (Task 6), `scrub` and `register_secret` (Task 5).
- Produces:
  - `scripts/capture_fixture.py` with `scrub_value(value: Any, replacements: dict[str, str]) -> Any` and `main(argv) -> int`. It writes raw API nodes to `.local/raw-capture.json` (git-ignored) and a scrubbed copy to `tests/fixtures/policies.json`.
  - `docs/api-findings.md`, the record of what the dev tenant answered.

- [ ] **Step 1: Write the failing test for the scrubber**

```python file=tests/test_capture_fixture.py
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "capture_fixture", Path(__file__).parent.parent / "scripts" / "capture_fixture.py"
)
capture_fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(capture_fixture)


def test_scrub_value_replaces_strings_everywhere_but_keeps_shape():
    replacements = {"Finance Assistant": "Agent One", "acme": "example"}
    data = {
        "name": "Finance Assistant checks",
        "scope": {"agents": {"mode": "ONLY", "ids": ["a-1"]}},
        "list": ["acme corp", 3, None, True],
    }
    assert capture_fixture.scrub_value(data, replacements) == {
        "name": "Agent One checks",
        "scope": {"agents": {"mode": "ONLY", "ids": ["a-1"]}},
        "list": ["example corp", 3, None, True],
    }


def test_replacements_apply_longest_first():
    out = capture_fixture.scrub_value("acme corp acme", {"acme": "x", "acme corp": "y"})
    assert out == "y x"


def test_uuids_are_replaced_with_stable_fakes():
    uuid = "3f2c9e1a-1111-4222-8333-444455556666"
    data = {"id": uuid, "again": uuid, "other": "9b1d7e42-1111-4222-8333-444455556666"}
    out = capture_fixture.scrub_value(data, {})
    assert out["id"] == out["again"] != uuid
    assert out["other"] != out["id"]
    assert len(out["id"]) == 36
```

- [ ] **Step 2: Run it and confirm it fails**

Run: `python -m pytest tests/test_capture_fixture.py -q`
Expected: FAIL (the script does not exist).

- [ ] **Step 3: Write the script**

```python file=scripts/capture_fixture.py
"""Capture raw policies from the dev tenant and write a scrubbed fixture.

The raw capture holds real tenant data and goes to .local/ (git-ignored). Only the
scrubbed copy is committed. Review the scrubbed file by hand before committing it:
the replacements you pass are the only names it knows about.

usage: python scripts/capture_fixture.py --env dev [--replace "Real Name=Fake Name" ...]
"""

import argparse
import json
import re
import sys
import uuid
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from racpolicy.cli import open_client  # noqa: E402
from racpolicy.loader import load_environment  # noqa: E402

UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def scrub_value(value: Any, replacements: dict[str, str]) -> Any:
    """Replace listed strings (longest first) and every UUID with a stable fake one."""
    ordered = sorted(replacements.items(), key=lambda item: len(item[0]), reverse=True)
    fakes: dict[str, str] = {}

    def fake_uuid(match: re.Match[str]) -> str:
        real = match.group(0).lower()
        if real not in fakes:
            fakes[real] = str(uuid.uuid5(uuid.NAMESPACE_URL, f"fixture/{len(fakes)}"))
        return fakes[real]

    def walk(item: Any) -> Any:
        if isinstance(item, str):
            for real, fake in ordered:
                item = item.replace(real, fake)
            return UUID_RE.sub(fake_uuid, item)
        if isinstance(item, list):
            return [walk(i) for i in item]
        if isinstance(item, dict):
            return {k: walk(v) for k, v in item.items()}
        return item

    return walk(value)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", required=True)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--replace", action="append", default=[], metavar="REAL=FAKE")
    args = parser.parse_args(argv)
    replacements = dict(pair.split("=", 1) for pair in args.replace)

    config = load_environment(args.root, args.env)
    replacements.setdefault(config.tenant, "example.my.rubrik.com")
    with open_client(config) as client:
        nodes = client.list_policies()
        agents = client.execute(
            "query { agentCloudAgents(first: 100) { nodes { id name status } } }"
        )["agentCloudAgents"]["nodes"]
        tools = client.execute(
            "query { agentCloudTools(first: 100) { nodes { id name status } } }"
        )["agentCloudTools"]["nodes"]
        categories = client.list_categories()
    raw = {"policies": nodes, "agents": agents, "tools": tools, "categories": categories}

    local = args.root / ".local"
    local.mkdir(exist_ok=True)
    (local / "raw-capture.json").write_text(json.dumps(raw, indent=2, sort_keys=True))
    fixtures = args.root / "tests" / "fixtures"
    fixtures.mkdir(parents=True, exist_ok=True)
    scrubbed = scrub_value(raw, replacements)
    (fixtures / "policies.json").write_text(json.dumps(scrubbed, indent=2, sort_keys=True) + "\n")
    print(f"raw capture: {local / 'raw-capture.json'} (not committed)")
    print(f"scrubbed fixture: {fixtures / 'policies.json'} (review it, then commit)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
```

```markdown file=tests/fixtures/README.md
# Fixtures

`policies.json` is a scrubbed capture from the dev tenant: policies, agents, tools, and
categories exactly as the Graph API returned them, with names and IDs replaced.

Regenerate it with `python scripts/capture_fixture.py --env dev --replace "Real Name=Fake Name"`.
Review the result by hand before committing: only the names you pass are replaced.
The raw capture goes to `.local/raw-capture.json`, which is git-ignored.
```

Also create `docs/api-findings.md` now, listing the Step 6 questions as open items with no answers, so that `docs/security-setup.md` (Task 17) and `docs/permissions.md` (Task 18) point at a file that exists. Step 6 fills it in. It must not contain the words TBD, TODO, FIXME or XXX, because Task 18's docs test scans for them.

```markdown file=docs/api-findings.md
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
```

- [ ] **Step 4: Run the test and lint, then commit the script**

Run: `python -m pytest tests/test_capture_fixture.py -q && ruff check scripts src tests`
Expected: pass, `All checks passed!`

```bash
git add scripts tests/test_capture_fixture.py tests/fixtures/README.md docs/api-findings.md
git commit -m "Add the fixture capture script with a scrubber"
```

- [ ] **Step 5: Run it against the dev tenant (needs credentials)**

```bash
export RAC_DEV_CLIENT_ID='client|...'      # a read-only or write service account for the dev tenant
export RAC_DEV_CLIENT_SECRET='...'
python scripts/capture_fixture.py --env dev --replace "<real agent name>=Agent One" --replace "<real tool name>=Tool One"
python -m racpolicy capture --env dev
```

Expected: `.local/raw-capture.json` and `tests/fixtures/policies.json` exist, and `state/dev.snapshot.yaml` was written. If either command fails, fix the cause before continuing. Likely causes: a wrong tenant hostname in `environments/dev.yaml` (create it from `tests/helpers.py::write_env`'s shape), a credential error, or a GraphQL field the tenant does not accept. A GraphQL field error means the query in `client.py` needs adjusting, so fix it there and add a test.

- [ ] **Step 6: Settle the open items and write them down**

Answer each question below from the raw capture and the dev tenant, then write the answers into `docs/api-findings.md`, one short paragraph each. If an answer differs from what the code assumes, fix the code in the task named in brackets and add a test.

1. **Unscoped policy** [Task 7]: what does `scope` look like in `raw-capture.json` for a policy with no scope: `{agents: null, tools: null}`, `{}`, or something else? The normalizer already treats null, `{}`, and an `ALL_EXCEPT` with no IDs as the same.
2. **Default surfaces** [Task 7]: for a policy created without surface lists, do `monitoredSurfaces` and `enforcedSurfaces` list all four surfaces?
3. **Tool scope shape** [Task 7]: is a tool's `id` a string in `scope.tools.ids`? Does `AgentCloudScopeMode` have values besides `ONLY` and `ALL_EXCEPT`? (Run `{ __type(name: "AgentCloudScopeMode") { enumValues { name } } }` against the tenant.)
4. **Introspection** [spec item 7]: does `{ __schema { queryType { name } } }` work? If yes, note it as an option for later.
5. **`enforcementTypeAvailability`** [spec item 6]: what values does `status` take, and does any policy show an enforcement type as not available? The client already fetches the field and nothing uses it. If any type can be unavailable, **stop and report to the repo owner**: the spec needs a rule for what the planner does about it, and guessing here would put a wrong rule into the safety path.
6. **Stable comparison** [Task 7, spec item 8]: run `capture` twice a few minutes apart with no changes and compare the `policy:` blocks. Any difference means a server-set field has leaked into the canonical form and must be dropped in `canon_from_api`.
7. **Duplicate names** [spec item 4]: create two custom policies with the same name through the API. Does it reject the second? Archive both afterwards. Note the answer. Adoption and re-key assume nothing either way.
8. **Permissions** [spec item 1]: create a service account with the narrowest role you can, and try `capture`, then a create, then an enforcement change. Record the exact error text for each denial and the role that works. These go into `docs/permissions.md` in Task 18.
9. **Read-only role** [spec item 5]: can the tenant issue a service account that can run `capture` but not create? If not, record that, because it decides whether plan jobs can run on pull requests safely (spec section 12).
10. **Partial create failure** [spec item 3]: if you can provoke one (101 policies where one is invalid), record how the saved IDs appear in the error. Apply handles this case by re-listing the tenant, so this is a nice-to-know.
11. **Token revocation** [threat model S7, deferred]: `DELETE /api/session` with the bearer token. Does it return 204 for a service account token?

- [ ] **Step 7: Review the scrubbed fixture by eye, then commit**

Open `tests/fixtures/policies.json` and check that no real hostname, agent name, tool name, person's name, email address, or ticket number is left in any rule text or description. Then:

```bash
git add tests/fixtures/policies.json docs/api-findings.md
git commit -m "Add a scrubbed dev-tenant fixture and record the open API findings"
```

Do not commit `.local/` or `state/dev.snapshot.yaml` yet. The snapshot holds the real tenant hostname and is committed by the apply workflow after the repo's review settings are in place (Task 17).

---

### Task 11: Plan flags: WEAKENING, RULE CHANGED, ESCALATION

**Files:**
- Create: `src/racpolicy/flags.py`
- Test: `tests/test_flags.py`

**Interfaces:**
- Consumes: `CanonPolicy`, `CanonScope`, `CanonTarget`, `CanonRule` (Task 7); enums (Task 3).
- Produces, in `racpolicy.flags`:
  - `FlagKind(StrEnum)`: `WEAKENING`, `RULE_CHANGED`, `ESCALATION`. The order of declaration is the print order.
  - `Flag(kind: FlagKind, field: str, detail: str)`, frozen dataclass.
  - `ENFORCEMENT_RANK: dict[Enforcement, int]`: MONITOR 0, ASK_FALLBACK_TO_MONITOR 1, ASK_FALLBACK_TO_BLOCK 2, BLOCK 3.
  - `flags_for_change(before: CanonPolicy, after: CanonPolicy) -> list[Flag]`: compares a live policy to the file. Sorted by kind, then field.
  - `flags_for_create(policy: CanonPolicy) -> list[Flag]`: a new policy has nothing to compare, so only ESCALATION (ACTIVE with a non-monitor enforcement) and RULE CHANGED (the full rule) apply.
  - `delete_flag() -> Flag`: a WEAKENING flag for a delete.

- [ ] **Step 1: Write the failing tests**

```python file=tests/test_flags.py
import pytest

from racpolicy.canon import CanonScope, CanonTarget
from racpolicy.flags import (
    ENFORCEMENT_RANK,
    FlagKind,
    delete_flag,
    flags_for_change,
    flags_for_create,
)
from racpolicy.models import DesiredPolicy, Enforcement, ScopeMode
from racpolicy.normalize import canon_from_desired
from tests.helpers import policy_data

A1, A2, A3 = (f"00000000-0000-4000-8000-0000000000a{i}" for i in (1, 2, 3))


def make(**overrides):
    scope = overrides.pop("scope", CanonScope())
    return canon_from_desired(DesiredPolicy.model_validate(policy_data(**overrides)), scope)


def only(*ids):
    return CanonScope(agents=CanonTarget(mode=ScopeMode.ONLY, ids=ids))


def all_except(*ids):
    return CanonScope(agents=CanonTarget(mode=ScopeMode.ALL_EXCEPT, ids=ids))


def kinds(before, after):
    return sorted({f.kind.value for f in flags_for_change(before, after)})


def fields(before, after, kind):
    return sorted(f.field for f in flags_for_change(before, after) if f.kind is kind)


def test_no_change_no_flags():
    assert flags_for_change(make(), make()) == []


def test_the_enforcement_rank_orders_the_four_types():
    ranks = [ENFORCEMENT_RANK[e] for e in (
        Enforcement.MONITOR,
        Enforcement.ASK_FALLBACK_TO_MONITOR,
        Enforcement.ASK_FALLBACK_TO_BLOCK,
        Enforcement.BLOCK,
    )]
    assert ranks == [0, 1, 2, 3]


def test_turning_a_policy_off_is_a_weakening():
    assert fields(make(status="ACTIVE"), make(status="INACTIVE"), FlagKind.WEAKENING) == ["status"]
    assert kinds(make(status="ACTIVE"), make(status="INACTIVE")) == ["WEAKENING"]


def test_turning_a_policy_on_is_an_escalation():
    assert kinds(make(status="INACTIVE"), make(status="ACTIVE")) == ["ESCALATION"]


ORDER = ["MONITOR", "ASK_FALLBACK_TO_MONITOR", "ASK_FALLBACK_TO_BLOCK", "BLOCK"]
PAIRS = [(b, a) for b in ORDER for a in ORDER if b != a]


def test_all_twelve_ordered_enforcement_pairs_are_covered():
    assert len(PAIRS) == 12


@pytest.mark.parametrize(("before", "after"), PAIRS, ids=lambda v: v)
def test_enforcement_moves_follow_the_rank(before, after):
    lowered = ORDER.index(after) < ORDER.index(before)
    expected = FlagKind.WEAKENING if lowered else FlagKind.ESCALATION
    flags = flags_for_change(make(enforcement=before), make(enforcement=after))
    assert [(f.kind, f.field) for f in flags] == [(expected, "enforcement")]
    word = "lowered" if expected is FlagKind.WEAKENING else "raised"
    assert flags[0].detail == f"enforcement {word}: {before} -> {after}"


def test_removing_a_surface_is_a_weakening_and_adding_one_is_not():
    both = make(monitored_surfaces=["PROMPT", "TOOL_CALL"])
    one = make(monitored_surfaces=["PROMPT"])
    assert fields(both, one, FlagKind.WEAKENING) == ["monitored_surfaces"]
    assert flags_for_change(one, both) == []
    enforced = make(enforced_surfaces=["PROMPT", "TOOL_CALL"])
    assert fields(enforced, make(), FlagKind.WEAKENING) == ["enforced_surfaces"]


def test_lowering_severity_is_a_weakening_and_raising_it_is_not():
    assert fields(make(severity="HIGH"), make(severity="LOW"), FlagKind.WEAKENING) == ["severity"]
    assert flags_for_change(make(severity="LOW"), make(severity="HIGH")) == []


def test_removing_a_category_is_a_weakening_and_adding_one_is_not():
    assert fields(make(categories=["pci"]), make(), FlagKind.WEAKENING) == ["categories"]
    assert flags_for_change(make(), make(categories=["pci"])) == []


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        (only(A1, A2), only(A1), "WEAKENING"),
        (only(A1), only(A1, A2), "ESCALATION"),
        (all_except(A1), all_except(A1, A2), "WEAKENING"),
        (all_except(A1, A2), all_except(A1), "ESCALATION"),
        (CanonScope(), only(A1), "WEAKENING"),
        (CanonScope(), all_except(A1), "WEAKENING"),
        (only(A1), CanonScope(), "ESCALATION"),
        (all_except(A1), CanonScope(), "ESCALATION"),
    ],
)
def test_scope_narrowing_and_widening(before, after, expected):
    assert kinds(make(scope=before), make(scope=after)) == [expected]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (only(A1), all_except(A1)),
        (all_except(A1), only(A1)),
        (only(A1, A2), only(A1, A3)),
        (all_except(A1, A2), all_except(A1, A3)),
    ],
)
def test_an_unclassifiable_scope_change_carries_both_flags(before, after):
    assert kinds(make(scope=before), make(scope=after)) == ["ESCALATION", "WEAKENING"]


def test_agents_and_tools_are_classified_independently():
    before = CanonScope(
        agents=CanonTarget(mode=ScopeMode.ONLY, ids=(A1,)),
        tools=CanonTarget(mode=ScopeMode.ONLY, ids=("t1",)),
    )
    after = CanonScope(
        agents=CanonTarget(mode=ScopeMode.ONLY, ids=(A1, A2)),
        tools=CanonTarget(mode=ScopeMode.ONLY, ids=()),
    )
    flags = flags_for_change(make(scope=before), make(scope=after))
    assert [(f.field, f.kind) for f in flags] == [
        ("scope.tools", FlagKind.WEAKENING),
        ("scope.agents", FlagKind.ESCALATION),
    ]


def tools(mode, *ids):
    return CanonScope(tools=CanonTarget(mode=mode, ids=ids))


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        (tools(ScopeMode.ONLY, "t1"), tools(ScopeMode.ONLY), [FlagKind.WEAKENING]),
        (tools(ScopeMode.ONLY, "t1", "t2"), tools(ScopeMode.ONLY, "t1"), [FlagKind.WEAKENING]),
        (tools(ScopeMode.ONLY, "t1"), tools(ScopeMode.ONLY, "t1", "t2"), [FlagKind.ESCALATION]),
        (tools(ScopeMode.ALL_EXCEPT, "t1"), tools(ScopeMode.ALL_EXCEPT, "t1", "t2"),
         [FlagKind.WEAKENING]),
        (tools(ScopeMode.ALL_EXCEPT, "t1", "t2"), tools(ScopeMode.ALL_EXCEPT, "t1"),
         [FlagKind.ESCALATION]),
        (CanonScope(), tools(ScopeMode.ONLY, "t1"), [FlagKind.WEAKENING]),
        (tools(ScopeMode.ONLY, "t1"), CanonScope(), [FlagKind.ESCALATION]),
        (tools(ScopeMode.ONLY, "t1"), tools(ScopeMode.ALL_EXCEPT, "t1"),
         [FlagKind.WEAKENING, FlagKind.ESCALATION]),
    ],
)
def test_tool_scope_changes_carry_the_exact_field_and_kind(before, after, expected):
    flags = flags_for_change(make(scope=before), make(scope=after))
    assert [(f.field, f.kind) for f in flags] == [("scope.tools", k) for k in expected]


def test_an_only_list_emptied_to_nothing_is_a_weakening_of_that_dimension():
    before, after = only(A1), CanonScope(agents=CanonTarget(mode=ScopeMode.ONLY, ids=()))
    flags = flags_for_change(make(scope=before), make(scope=after))
    assert [(f.field, f.kind) for f in flags] == [("scope.agents", FlagKind.WEAKENING)]


@pytest.mark.parametrize("field", ["monitored_surfaces", "enforced_surfaces"])
def test_a_surface_swap_is_a_weakening_of_that_field_only(field):
    flags = flags_for_change(make(**{field: ["PROMPT"]}), make(**{field: ["TOOL_CALL"]}))
    assert [(f.field, f.kind) for f in flags] == [(field, FlagKind.WEAKENING)]
    assert flags[0].detail == "surface removed: PROMPT"


def test_a_category_swap_is_a_weakening_naming_the_removed_category():
    flags = flags_for_change(make(categories=["pci"]), make(categories=["phi"]))
    assert [(f.field, f.kind) for f in flags] == [("categories", FlagKind.WEAKENING)]
    assert flags[0].detail == "category removed: pci"


@pytest.mark.parametrize("field", ["instructions", "definitions", "safe", "violates"])
def test_every_rule_text_field_triggers_rule_changed_on_that_field(field):
    base = "Flag prompts that contain personal data."
    before = make(rule={"instructions": base})
    after = make(rule={"instructions": "other"} if field == "instructions" else
                 {"instructions": base, field: "changed"})
    flags = flags_for_change(before, after)
    assert [(f.field, f.kind) for f in flags] == [(f"rule.{field}", FlagKind.RULE_CHANGED)]
    assert flags[0].after == ("other" if field == "instructions" else "changed")


def test_rule_changed_shows_the_full_before_and_after():
    before = make(rule={"instructions": "old text", "safe": "keep"})
    after = make(rule={"instructions": "new text", "safe": "keep"})
    flag = next(f for f in flags_for_change(before, after) if f.kind is FlagKind.RULE_CHANGED)
    assert flag.field == "rule.instructions"
    assert "old text" in flag.detail and "new text" in flag.detail


def test_changing_an_example_triggers_rule_changed():
    before = make(rule={"instructions": "x"})
    example = {"classification": "VIOLATES", "content": "4111"}
    after = make(rule={"instructions": "x", "examples": [example]})
    assert fields(before, after, FlagKind.RULE_CHANGED) == ["rule.examples"]


def test_a_gutted_rule_is_flagged_even_though_no_enum_changed():
    before = make(rule={"instructions": "Flag any card number in a response."})
    after = make(rule={"instructions": "Flag nothing."})
    assert kinds(before, after) == ["RULE_CHANGED"]


def test_flags_are_sorted_weakenings_first():
    before = make(status="INACTIVE", enforcement="BLOCK", rule={"instructions": "a"})
    after = make(status="ACTIVE", enforcement="MONITOR", rule={"instructions": "b"})
    order = [f.kind.value for f in flags_for_change(before, after)]
    assert order == sorted(order, key=["WEAKENING", "RULE_CHANGED", "ESCALATION"].index)
    assert order[0] == "WEAKENING" and order[-1] == "ESCALATION"


CREATE_CASES = [
    (status, enforcement, status == "ACTIVE" and enforcement != "MONITOR")
    for status in ("ACTIVE", "INACTIVE")
    for enforcement in ORDER
]


@pytest.mark.parametrize(("status", "enforcement", "escalates"), CREATE_CASES)
def test_creating_a_policy_escalates_only_when_active_and_interrupting(
    status, enforcement, escalates
):
    flags = flags_for_create(make(status=status, enforcement=enforcement))
    expected = [(FlagKind.RULE_CHANGED, "rule.instructions")]
    if escalates:
        expected.append((FlagKind.ESCALATION, "enforcement"))
    assert [(f.kind, f.field) for f in flags] == expected
    if escalates:
        assert flags[-1].detail == f"created ACTIVE with {enforcement}"


def test_a_new_policy_shows_its_full_rule_as_added_text():
    flags = flags_for_create(make())
    assert flags[0].before == ""
    assert flags[0].after == "Flag prompts that contain personal data."
    assert "Flag prompts that contain personal data." in flags[0].detail


def test_a_delete_is_a_weakening_that_explains_what_happens():
    flag = delete_flag()
    assert flag.kind is FlagKind.WEAKENING and flag.field == "delete"
    assert "archive" in flag.detail and "no restore" in flag.detail


def test_rule_flags_carry_before_and_after_as_separate_texts():
    old = "intro\nafter:\nsecret old tail"
    flags = flags_for_change(
        make(rule={"instructions": old}), make(rule={"instructions": "new"})
    )
    flag = next(f for f in flags if f.kind is FlagKind.RULE_CHANGED)
    assert flag.before == old
    assert flag.after == "new"


def test_a_non_rule_flag_has_no_before_or_after():
    flag = delete_flag()
    assert flag.before is None and flag.after is None
    status = flags_for_change(make(status="ACTIVE"), make(status="INACTIVE"))[0]
    assert status.before is None and status.after is None
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_flags.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'racpolicy.flags'`

- [ ] **Step 3: Write the implementation**

```python file=src/racpolicy/flags.py
"""Flags that make sure a person reads the changes that matter.

Flags are printed in the plan and never change an exit code. WEAKENING lowers
protection, which fails quietly. RULE CHANGED is any edit to rule text, which no
enum comparison can judge. ESCALATION can block or interrupt agents.
"""

from dataclasses import dataclass
from enum import StrEnum

from racpolicy.canon import CanonPolicy, CanonRule, CanonTarget
from racpolicy.models import Enforcement, ScopeMode, Severity, Status

ENFORCEMENT_RANK = {
    Enforcement.MONITOR: 0,
    Enforcement.ASK_FALLBACK_TO_MONITOR: 1,
    Enforcement.ASK_FALLBACK_TO_BLOCK: 2,
    Enforcement.BLOCK: 3,
}
_SEVERITY_RANK = {Severity.LOW: 0, Severity.MEDIUM: 1, Severity.HIGH: 2, Severity.CRITICAL: 3}
_KIND_ORDER = ["WEAKENING", "RULE_CHANGED", "ESCALATION"]


class FlagKind(StrEnum):
    WEAKENING = "WEAKENING"
    RULE_CHANGED = "RULE_CHANGED"
    ESCALATION = "ESCALATION"


@dataclass(frozen=True)
class Flag:
    kind: FlagKind
    field: str
    detail: str
    before: str | None = None
    after: str | None = None


def _sorted(flags: list[Flag]) -> list[Flag]:
    return sorted(flags, key=lambda f: (_KIND_ORDER.index(f.kind.value), f.field))


def _describe(target: CanonTarget | None) -> str:
    if target is None:
        return "all"
    return f"{target.mode.value} [{', '.join(target.ids)}]"


def _scope_flags(label: str, before: CanonTarget | None, after: CanonTarget | None) -> list[Flag]:
    """Classify a scope change for one dimension. Unclassifiable changes carry both flags.

    Comparing the sets of covered agents would mean listing every agent, so a switch
    between ONLY and ALL_EXCEPT, or a list that gains and loses IDs, is flagged both ways
    and a person decides.
    """
    if before == after:
        return []
    field = f"scope.{label}"
    moved = f"{_describe(before)} -> {_describe(after)}"

    def weaken(word: str = "narrowed") -> Flag:
        return Flag(FlagKind.WEAKENING, field, f"{label} scope {word}: {moved}")

    def widen(word: str = "widened") -> Flag:
        return Flag(FlagKind.ESCALATION, field, f"{label} scope {word}: {moved}")

    if before is None:
        return [weaken()]
    if after is None:
        return [widen()]
    if before.mode is not after.mode:
        return [weaken("changed"), widen("changed")]
    old, new = set(before.ids), set(after.ids)
    if new < old:
        return [widen()] if before.mode is ScopeMode.ALL_EXCEPT else [weaken()]
    if new > old:
        return [weaken()] if before.mode is ScopeMode.ALL_EXCEPT else [widen()]
    return [weaken("changed"), widen("changed")]


def _rule_text(rule: CanonRule | None) -> dict[str, str]:
    if rule is None:
        return {}
    text = {
        "rule.instructions": rule.instructions,
        "rule.definitions": rule.definitions or "",
        "rule.safe": rule.safe or "",
        "rule.violates": rule.violates or "",
    }
    text["rule.examples"] = "\n".join(
        f"[{example.classification.value}] {example.content}" for example in rule.examples
    )
    return text


def rule_flags(before: CanonRule | None, after: CanonRule | None) -> list[Flag]:
    """One flag per changed rule field, each with the full text before and after."""
    old, new = _rule_text(before), _rule_text(after)
    return [
        Flag(
            FlagKind.RULE_CHANGED,
            name,
            f"before:\n{old.get(name, '')}\nafter:\n{new[name]}",
            before=old.get(name, ""),
            after=new[name],
        )
        for name in new
        if old.get(name, "") != new[name]
    ]


def flags_for_change(before: CanonPolicy, after: CanonPolicy) -> list[Flag]:
    """Compare the live policy (before) to the file (after)."""
    flags: list[Flag] = []
    if before.status != after.status:
        if after.status is Status.INACTIVE:
            flags.append(Flag(FlagKind.WEAKENING, "status", "turned off: ACTIVE -> INACTIVE"))
        else:
            flags.append(Flag(FlagKind.ESCALATION, "status", "turned on: INACTIVE -> ACTIVE"))
    if before.enforcement != after.enforcement:
        moved = f"{before.enforcement.value} -> {after.enforcement.value}"
        if ENFORCEMENT_RANK[after.enforcement] < ENFORCEMENT_RANK[before.enforcement]:
            flags.append(Flag(FlagKind.WEAKENING, "enforcement", f"enforcement lowered: {moved}"))
        else:
            flags.append(Flag(FlagKind.ESCALATION, "enforcement", f"enforcement raised: {moved}"))
    for field in ("monitored_surfaces", "enforced_surfaces"):
        removed = set(getattr(before, field)) - set(getattr(after, field))
        if removed:
            names = ", ".join(sorted(s.value for s in removed))
            flags.append(Flag(FlagKind.WEAKENING, field, f"surface removed: {names}"))
    if _SEVERITY_RANK[after.severity] < _SEVERITY_RANK[before.severity]:
        moved = f"{before.severity.value} -> {after.severity.value}"
        flags.append(Flag(FlagKind.WEAKENING, "severity", f"severity lowered: {moved}"))
    removed_categories = sorted(set(before.categories) - set(after.categories))
    if removed_categories:
        detail = f"category removed: {', '.join(removed_categories)}"
        flags.append(Flag(FlagKind.WEAKENING, "categories", detail))
    flags += _scope_flags("agents", before.scope.agents, after.scope.agents)
    flags += _scope_flags("tools", before.scope.tools, after.scope.tools)
    flags += rule_flags(before.rule, after.rule)
    return _sorted(flags)


def flags_for_create(policy: CanonPolicy) -> list[Flag]:
    """A new policy has nothing to compare. Show its rule, and flag it if it can interrupt."""
    flags = rule_flags(None, policy.rule)
    if policy.status is Status.ACTIVE and policy.enforcement is not Enforcement.MONITOR:
        detail = f"created ACTIVE with {policy.enforcement.value}"
        flags.append(Flag(FlagKind.ESCALATION, "enforcement", detail))
    return _sorted(flags)


def flags_for_recreate(baseline: CanonPolicy, policy: CanonPolicy) -> list[Flag]:
    """A recreate has no live policy, so the baseline is compared to the file.

    The tenant has nothing right now, so the create-time ESCALATION for a new ACTIVE
    blocking or asking policy is kept too, unless the comparison already flags that field.
    """
    flags = flags_for_change(baseline, policy)
    seen = {(f.kind, f.field) for f in flags}
    flags += [
        f
        for f in flags_for_create(policy)
        if f.kind is FlagKind.ESCALATION and (f.kind, f.field) not in seen
    ]
    return _sorted(flags)


def delete_flag() -> Flag:
    detail = (
        "delete archives the policy and dismisses its open alerts; "
        "the API reference documents no restore"
    )
    return Flag(FlagKind.WEAKENING, "delete", detail)
```

- [ ] **Step 4: Run the tests and lint**

Run: `python -m pytest -q && ruff check src tests`
Expected: all pass, `All checks passed!`

- [ ] **Step 5: Commit**

```bash
git add src/racpolicy/flags.py tests/test_flags.py
git commit -m "Add WEAKENING, RULE CHANGED, and ESCALATION plan flags"
```

---
### Task 12: The planner

**Files:**
- Create: `src/racpolicy/plan.py`
- Test: `tests/test_plan.py`

**Interfaces:**
- Consumes: `CanonPolicy`, `LivePolicy` (Task 7); `Snapshot`, `SnapshotPolicy` (Task 9); `Flag`, `flags_for_change`, `flags_for_create`, `delete_flag` (Task 11); `Source`, `Status`, `Enforcement` (Task 3); `ConfigError` (Task 1).
- Produces, in `racpolicy.plan`:
  - `Action(StrEnum)`: `CREATE`, `RECREATE`, `ADOPT`, `REKEY`, `UPDATE`, `DELETE`, `REFRESH`.
  - `Origin(StrEnum)`: `REPO_CHANGE`, `TENANT_DRIFT`, `BOTH_CHANGED`.
  - `PlanItem(key: str, action: Action, policy_id: str | None, old_key: str | None, want: CanonPolicy | None, live: CanonPolicy | None, baseline: CanonPolicy | None, origin: Origin | None, needs_overwrite: bool, flags: tuple[Flag, ...])`, frozen dataclass.
  - `Unmanaged(id: str, name: str, source: Source)`.
  - `Plan(items: tuple[PlanItem, ...], unmanaged: tuple[Unmanaged, ...])` with `pending() -> list[PlanItem]` (everything except `REFRESH`), `of(action) -> list[PlanItem]`, `has_changes() -> bool`.
  - `build_plan(desired: Mapping[str, CanonPolicy], live: Sequence[LivePolicy], snapshot: Snapshot | None) -> Plan`. Pure: no I/O, no clock. Raises `ConfigError` for an ambiguous or built-in adoption match.

**Rules the planner implements** (spec section 9):

| Situation | Action |
|---|---|
| file has no snapshot key, no custom policy with that name | `CREATE` |
| file has no snapshot key, exactly one custom policy has that name | `ADOPT` (sets the baseline; if settings differ it needs `--overwrite-drift`) |
| a file's name matches a managed policy whose own file is gone, and the file has no key | `REKEY` (moves the key and baseline, changes nothing else) |
| key in snapshot, policy gone from the tenant | `RECREATE` (needs `--overwrite-drift`) |
| key in snapshot, file equals live, live differs from baseline | `REFRESH` (baseline only, no API call) |
| key in snapshot, file differs from live | `UPDATE`, labelled by origin (below) |
| key in snapshot, file gone | `DELETE` |
| tenant policy with no key and no file | listed as unmanaged, never touched |

Origin of an `UPDATE`: live equals baseline gives `REPO_CHANGE`; live differs from baseline and the file equals the baseline gives `TENANT_DRIFT`; live differs from baseline and the file differs from the baseline gives `BOTH_CHANGED`. The last two need `--overwrite-drift`.

- [ ] **Step 1: Write the failing tests**

```python file=tests/test_plan.py
import pytest

from racpolicy.canon import CanonScope, CanonTarget
from racpolicy.errors import ConfigError
from racpolicy.flags import FlagKind
from racpolicy.models import DesiredPolicy, ScopeMode, Source
from racpolicy.normalize import canon_from_api, canon_from_desired, live_from_api
from racpolicy.plan import Action, Origin, build_plan
from racpolicy.snapshot import Snapshot, SnapshotPolicy
from tests.helpers import api_node, policy_data

TENANT = "example.my.rubrik.com"
ID1 = "00000000-0000-4000-8000-000000000001"
ID2 = "00000000-0000-4000-8000-000000000002"
ID3 = "00000000-0000-4000-8000-000000000003"
AGENT = "00000000-0000-4000-8000-0000000000a1"


def want(**overrides):
    scope = overrides.pop("scope", CanonScope())
    return canon_from_desired(DesiredPolicy.model_validate(policy_data(**overrides)), scope)


def live(**overrides):
    return live_from_api(api_node(**overrides))


def managed(key="no-pii", node_id=ID1, baseline=None, **overrides):
    node = api_node(id=node_id, **overrides)
    return SnapshotPolicy(
        id=node_id,
        key=key,
        source=Source.CUSTOM,
        policy=canon_from_api(node),
        baseline=baseline or canon_from_api(node),
    )


def snap(*records):
    return Snapshot(captured_at="2026-12-01T00:00:00Z", tenant=TENANT, policies=tuple(records))


def only_item(plan):
    assert len(plan.items) == 1, plan.items
    return plan.items[0]


def test_a_new_file_with_no_match_is_a_create():
    item = only_item(build_plan({"no-pii": want()}, [], None))
    assert item.action is Action.CREATE
    assert item.policy_id is None and item.key == "no-pii"
    assert item.want == want()
    assert [f.kind for f in item.flags] == [FlagKind.RULE_CHANGED]
    assert not item.needs_overwrite


def test_a_file_whose_name_matches_one_custom_policy_is_adopted():
    item = only_item(build_plan({"no-pii": want()}, [live()], None))
    assert item.action is Action.ADOPT
    assert item.policy_id == ID1
    assert not item.needs_overwrite


def test_adoption_ignores_case_in_the_name():
    plan = build_plan({"k": want(name="NO PII IN PROMPTS")}, [live()], None)
    assert only_item(plan).action is Action.ADOPT


def test_an_adopt_that_changes_settings_needs_overwrite_and_carries_flags():
    plan = build_plan({"no-pii": want(enforcement="BLOCK", status="ACTIVE")}, [live()], None)
    item = only_item(plan)
    assert item.action is Action.ADOPT and item.needs_overwrite
    assert {f.kind for f in item.flags} == {FlagKind.ESCALATION}


def test_a_built_in_policy_with_the_same_name_is_an_error():
    built_in = live(source="BUILT_IN", naturalLanguageRule=None)
    with pytest.raises(ConfigError, match="built-in"):
        build_plan({"no-pii": want()}, [built_in], None)


def test_two_custom_policies_with_the_same_name_is_an_ambiguous_adoption():
    twins = [live(), live(id=ID2)]
    with pytest.raises(ConfigError, match="2 custom policies"):
        build_plan({"no-pii": want()}, twins, None)


def test_a_policy_already_managed_under_another_key_is_not_adopted_twice():
    plan = build_plan(
        {"no-pii": want(), "copy": want()},
        [live()],
        snap(managed(key="no-pii")),
    )
    copy = next(i for i in plan.items if i.key == "copy")
    assert copy.action is Action.CREATE


def test_a_managed_policy_that_matches_is_not_in_the_plan():
    plan = build_plan({"no-pii": want()}, [live()], snap(managed()))
    assert plan.items == () and not plan.has_changes()


def test_a_repo_change_is_an_update_labelled_repo_change():
    plan = build_plan({"no-pii": want(severity="LOW")}, [live()], snap(managed()))
    item = only_item(plan)
    assert item.action is Action.UPDATE and item.origin is Origin.REPO_CHANGE
    assert not item.needs_overwrite
    assert item.policy_id == ID1
    assert FlagKind.WEAKENING in {f.kind for f in item.flags}


def test_tenant_drift_when_the_file_still_equals_the_baseline():
    drifted = live(enforcementType="BLOCK")
    plan = build_plan({"no-pii": want()}, [drifted], snap(managed()))
    item = only_item(plan)
    assert item.action is Action.UPDATE and item.origin is Origin.TENANT_DRIFT
    assert item.needs_overwrite
    assert FlagKind.WEAKENING in {f.kind for f in item.flags}


def test_both_changed_when_the_file_and_the_tenant_each_moved():
    drifted = live(enforcementType="BLOCK")
    plan = build_plan({"no-pii": want(severity="LOW")}, [drifted], snap(managed()))
    item = only_item(plan)
    assert item.origin is Origin.BOTH_CHANGED and item.needs_overwrite


def test_when_the_tenant_moved_to_match_the_file_only_the_baseline_is_refreshed():
    moved = live(enforcementType="BLOCK")
    plan = build_plan({"no-pii": want(enforcement="BLOCK")}, [moved], snap(managed()))
    item = only_item(plan)
    assert item.action is Action.REFRESH
    assert item.want == want(enforcement="BLOCK")
    assert item not in plan.pending()
    assert not plan.has_changes()


def test_a_key_whose_policy_vanished_is_a_recreate_that_needs_overwrite():
    item = only_item(build_plan({"no-pii": want()}, [], snap(managed())))
    assert item.action is Action.RECREATE and item.needs_overwrite
    assert item.old_key is None and item.policy_id == ID1


def test_a_removed_file_is_a_delete():
    item = only_item(build_plan({}, [live()], snap(managed())))
    assert item.action is Action.DELETE
    assert item.policy_id == ID1 and not item.needs_overwrite
    assert [f.field for f in item.flags] == ["delete"]


def test_a_delete_of_a_drifted_policy_still_shows_what_changed_in_the_tenant():
    drifted = live(status="ACTIVE")
    item = only_item(build_plan({}, [drifted], snap(managed())))
    assert item.action is Action.DELETE
    assert item.live.status.value == "ACTIVE" and item.baseline.status.value == "INACTIVE"


def test_a_delete_whose_policy_is_already_gone_is_a_refresh_that_drops_the_record():
    plan = build_plan({}, [], snap(managed()))
    item = only_item(plan)
    assert item.action is Action.REFRESH and item.want is None
    assert not plan.has_changes()


def test_renaming_a_policy_folder_moves_the_key_and_changes_nothing_else():
    plan = build_plan({"renamed": want()}, [live()], snap(managed(key="no-pii")))
    item = only_item(plan)
    assert item.action is Action.REKEY
    assert (item.key, item.old_key, item.policy_id) == ("renamed", "no-pii", ID1)
    assert not item.needs_overwrite


def test_rekey_with_changed_settings_is_a_rekey_and_an_update():
    plan = build_plan({"renamed": want(severity="LOW")}, [live()], snap(managed(key="no-pii")))
    assert sorted(i.action.value for i in plan.items) == ["REKEY", "UPDATE"]
    assert {i.key for i in plan.items} == {"renamed"}


def test_unmanaged_policies_are_listed_and_never_planned():
    stranger = live(id=ID3, name="Created in the UI")
    built_in = live(id=ID2, name="Built-in", source="BUILT_IN", naturalLanguageRule=None)
    plan = build_plan({}, [stranger, built_in], None)
    assert plan.items == ()
    assert {u.name for u in plan.unmanaged} == {"Created in the UI", "Built-in"}
    assert not plan.has_changes()


def test_a_managed_policy_is_not_listed_as_unmanaged():
    plan = build_plan({"no-pii": want()}, [live()], snap(managed()))
    assert plan.unmanaged == ()


def test_scope_is_compared_by_id():
    scoped = CanonScope(agents=CanonTarget(mode=ScopeMode.ONLY, ids=(AGENT,)))
    node = {"agents": {"mode": "ONLY", "ids": [AGENT]}, "tools": None}
    record = managed(scope=node)
    plan = build_plan({"no-pii": want(scope=scoped)}, [live(scope=node)], snap(record))
    assert plan.items == ()


def test_items_are_ordered_deletes_last_and_by_key():
    plan = build_plan(
        {"b-new": want(name="B"), "a-new": want(name="A")},
        [live(id=ID2, name="Old")],
        snap(managed(key="old", node_id=ID2, name="Old")),
    )
    assert [(i.action.value, i.key) for i in plan.items] == [
        ("CREATE", "a-new"),
        ("CREATE", "b-new"),
        ("DELETE", "old"),
    ]


def test_of_filters_by_action():
    plan = build_plan({"a": want(name="A")}, [], snap(managed(key="gone", node_id=ID2)))
    assert [i.key for i in plan.of(Action.CREATE)] == ["a"]
    assert plan.of(Action.RECREATE) == []
    assert [i.key for i in plan.of(Action.REFRESH)] == ["gone"]


@pytest.mark.parametrize("keys", [["no-pii"], []], ids=["file-present", "file-gone"])
def test_a_managed_record_whose_live_policy_is_built_in_is_an_error(keys):
    # Built-ins are never planned. Without this guard a hand-edited or corrupt snapshot
    # that points a key at a built-in's ID planned an UPDATE or a DELETE of that built-in.
    desired = {key: want() for key in keys}
    built_in = live(source="BUILT_IN", naturalLanguageRule=None)
    with pytest.raises(ConfigError, match="built-in"):
        build_plan(desired, [built_in], snap(managed()))


def test_a_precomposed_file_name_does_not_adopt_a_decomposed_live_name():
    # Known gap, carried to the final review: names are matched with casefold() and no
    # Unicode normalization, so a precomposed e-acute (U+00E9) and an e followed by a
    # combining acute accent (U+0301) compare as different names. The file is planned
    # as a CREATE, not an ADOPT, which would create a duplicate policy. This test
    # documents current behavior; it is not the desired behavior. The escapes keep an
    # editor that normalizes text from silently making the two names identical.
    precomposed, decomposed = "Caf\u00e9", "Cafe\u0301"
    assert precomposed != decomposed
    plan = build_plan({"cafe": want(name=precomposed)}, [live(name=decomposed)], None)
    assert only_item(plan).action is Action.CREATE


def test_a_vanished_policy_adopts_a_same_named_custom_policy_with_equal_settings():
    # A previous recreate may have been saved without being recorded.
    saved = live(id=ID2)
    plan = build_plan({"no-pii": want()}, [saved], snap(managed()))
    adopt, refresh = plan.items
    assert adopt.action is Action.ADOPT
    assert adopt.policy_id == ID2 and not adopt.needs_overwrite
    assert refresh.action is Action.REFRESH and refresh.key == "no-pii"
    assert refresh.want is None and refresh.policy_id == ID1
    assert plan.pending() == [adopt] and plan.has_changes()


def test_a_vanished_policy_with_a_same_named_policy_that_differs_stays_a_recreate():
    other = live(id=ID2, severity="LOW")
    plan = build_plan({"no-pii": want()}, [other], snap(managed()))
    item = only_item(plan)
    assert item.action is Action.RECREATE and item.needs_overwrite
    assert [u.id for u in plan.unmanaged] == [ID2]


def test_a_vanished_policy_with_two_equal_same_named_policies_stays_a_recreate():
    twins = [live(id=ID2), live(id=ID3)]
    item = only_item(build_plan({"no-pii": want()}, twins, snap(managed())))
    assert item.action is Action.RECREATE and item.needs_overwrite


def test_a_vanished_policy_never_adopts_a_same_named_built_in():
    built_in = live(id=ID2, source="BUILT_IN", naturalLanguageRule=None)
    item = only_item(build_plan({"no-pii": want()}, [built_in], snap(managed())))
    assert item.action is Action.RECREATE and item.needs_overwrite


# I1: a recreate compares the baseline to the file (spec section 9), and keeps the
# create-time ESCALATION because the tenant currently has nothing.
STRONG = {"status": "ACTIVE", "enforcementType": "BLOCK", "severity": "CRITICAL"}


def _recreate(file_policy, **baseline):
    plan = build_plan({"no-pii": file_policy}, [], snap(managed(**baseline)))
    item = only_item(plan)
    assert item.action is Action.RECREATE and item.needs_overwrite
    assert plan.has_changes()
    return item


def test_a_recreate_that_weakens_the_baseline_carries_weakening_flags():
    item = _recreate(want(status="INACTIVE", enforcement="MONITOR", severity="LOW"), **STRONG)
    pairs = [(f.kind, f.field) for f in item.flags]
    assert pairs == [
        (FlagKind.WEAKENING, "enforcement"),
        (FlagKind.WEAKENING, "severity"),
        (FlagKind.WEAKENING, "status"),
    ]


def test_a_recreate_with_an_edited_rule_shows_the_baseline_text_as_before():
    item = _recreate(want(rule={"instructions": "Flag nothing."}))
    rule = [f for f in item.flags if f.kind is FlagKind.RULE_CHANGED]
    assert [f.field for f in rule] == ["rule.instructions"]
    assert rule[0].before == "Flag prompts that contain personal data."
    assert rule[0].after == "Flag nothing."


def test_a_recreate_with_an_unchanged_inactive_policy_carries_no_flags():
    assert _recreate(want()).flags == ()


@pytest.mark.parametrize(
    "enforcement", ["BLOCK", "ASK_FALLBACK_TO_BLOCK", "ASK_FALLBACK_TO_MONITOR"]
)
def test_recreating_an_unchanged_active_interrupting_policy_is_an_escalation(enforcement):
    item = _recreate(
        want(status="ACTIVE", enforcement=enforcement), status="ACTIVE", enforcementType=enforcement
    )
    assert [(f.kind, f.field) for f in item.flags] == [(FlagKind.ESCALATION, "enforcement")]


def test_recreating_an_active_monitor_policy_is_not_an_escalation():
    item = _recreate(want(status="ACTIVE"), status="ACTIVE")
    assert item.flags == ()


def test_a_recreate_that_raises_enforcement_carries_one_enforcement_escalation():
    item = _recreate(want(status="ACTIVE", enforcement="BLOCK"), status="ACTIVE")
    pairs = [(f.kind, f.field) for f in item.flags]
    assert pairs == [(FlagKind.ESCALATION, "enforcement")]
    assert "raised" in item.flags[0].detail


def test_a_recreate_that_turns_a_blocking_policy_on_flags_status_and_enforcement():
    item = _recreate(
        want(status="ACTIVE", enforcement="BLOCK"), status="INACTIVE", enforcementType="BLOCK"
    )
    pairs = [(f.kind, f.field) for f in item.flags]
    assert pairs == [(FlagKind.ESCALATION, "enforcement"), (FlagKind.ESCALATION, "status")]


# M3: a folder renamed in the repo and a display name renamed in the tenant.
def test_a_rename_on_both_sides_is_a_rekey_and_a_drifted_update_not_create_and_delete():
    renamed_in_tenant = live(name="Renamed in the UI")
    plan = build_plan({"renamed": want()}, [renamed_in_tenant], snap(managed(key="no-pii")))
    rekey, update = plan.items
    assert (rekey.action, rekey.key, rekey.old_key, rekey.policy_id) == (
        Action.REKEY, "renamed", "no-pii", ID1
    )
    assert update.action is Action.UPDATE and update.key == "renamed"
    assert update.policy_id == ID1
    assert update.origin is Origin.TENANT_DRIFT and update.needs_overwrite
    assert plan.unmanaged == ()
    assert plan.has_changes()


def test_a_file_matching_neither_the_live_nor_the_baseline_name_is_not_rekeyed():
    # The repo renamed both the folder and the display name. The new name matches neither
    # the live name nor the baseline name, so this stays a CREATE + DELETE.
    plan = build_plan({"renamed": want(name="Brand new")}, [live()], snap(managed(key="no-pii")))
    assert sorted(i.action.value for i in plan.items) == ["CREATE", "DELETE"]


def test_baseline_name_matching_never_takes_an_unmanaged_policy():
    stranger = live(id=ID2, name="Stranger")
    plan = build_plan({"renamed": want(name="Stranger")}, [stranger], None)
    item = only_item(plan)
    assert item.action is Action.ADOPT and item.policy_id == ID2


def test_a_baseline_name_match_that_an_unmanaged_policy_also_has_is_ambiguous():
    # The tenant renamed the managed policy and someone created an unrelated policy with
    # the old name. Neither guess is safe: re-keying would rename the managed policy onto
    # the stranger's name, and adopting would take a policy the repo never managed.
    renamed = live(name="Renamed in the UI")
    stranger = live(id=ID2)
    with pytest.raises(ConfigError, match="ambiguous"):
        build_plan({"renamed": want()}, [renamed, stranger], snap(managed(key="no-pii")))


def test_two_orphans_with_the_same_baseline_name_are_not_guessed():
    one = managed(key="old-a", node_id=ID1)
    two = managed(key="old-b", node_id=ID2)
    tenant = [live(id=ID1, name="X"), live(id=ID2, name="Y")]
    plan = build_plan({"renamed": want()}, tenant, snap(one, two))
    assert sorted(i.action.value for i in plan.items) == ["CREATE", "DELETE", "DELETE"]


def test_a_rekey_with_a_baseline_name_that_is_gone_from_the_tenant_is_a_recreate_path():
    # The orphan's policy is gone from the tenant: nothing to re-key to.
    plan = build_plan({"renamed": want()}, [], snap(managed(key="no-pii")))
    assert sorted(i.action.value for i in plan.items) == ["CREATE", "REFRESH"]


def test_a_live_name_match_in_another_file_wins_over_a_baseline_name_match():
    # "a" carries the orphan's old (baseline) name and sorts first; "z" carries its
    # current live name. The live-name re-key must go to "z", whatever the file order.
    tenant = [live(name="Renamed in the UI")]
    files = {"a": want(), "z": want(name="Renamed in the UI")}
    plan = build_plan(files, tenant, snap(managed(key="no-pii")))
    rekey = plan.of(Action.REKEY)
    assert [(i.key, i.policy_id) for i in rekey] == [("z", ID1)]
    assert [i.key for i in plan.of(Action.CREATE)] == ["a"]
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_plan.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'racpolicy.plan'`

- [ ] **Step 3: Write the implementation**

```python file=src/racpolicy/plan.py
"""The planner: a pure function over (desired, live, snapshot). No I/O, no clock.

For each managed policy it compares three states: the file, the live policy, and the
snapshot's baseline. Drift means live differs from baseline, which means the tenant
changed outside the pipeline.
"""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from racpolicy.canon import CanonPolicy, LivePolicy
from racpolicy.errors import ConfigError
from racpolicy.flags import (
    Flag,
    delete_flag,
    flags_for_change,
    flags_for_create,
    flags_for_recreate,
)
from racpolicy.models import Source
from racpolicy.snapshot import Snapshot, SnapshotPolicy


class Action(StrEnum):
    CREATE = "CREATE"
    RECREATE = "RECREATE"
    ADOPT = "ADOPT"
    REKEY = "REKEY"
    UPDATE = "UPDATE"
    DELETE = "DELETE"
    REFRESH = "REFRESH"  # snapshot bookkeeping only; no API call


class Origin(StrEnum):
    REPO_CHANGE = "repo change"
    TENANT_DRIFT = "tenant drift"
    BOTH_CHANGED = "both changed"


_ORDER = [Action.CREATE, Action.RECREATE, Action.ADOPT, Action.REKEY, Action.UPDATE]
_ORDER += [Action.REFRESH, Action.DELETE]


@dataclass(frozen=True)
class PlanItem:
    key: str
    action: Action
    policy_id: str | None = None
    old_key: str | None = None
    want: CanonPolicy | None = None
    live: CanonPolicy | None = None
    baseline: CanonPolicy | None = None
    origin: Origin | None = None
    needs_overwrite: bool = False
    flags: tuple[Flag, ...] = ()


@dataclass(frozen=True)
class Unmanaged:
    id: str
    name: str
    source: Source


@dataclass(frozen=True)
class Plan:
    items: tuple[PlanItem, ...]
    unmanaged: tuple[Unmanaged, ...]

    def pending(self) -> list[PlanItem]:
        """Everything that needs an API call or a snapshot change a person should see."""
        return [item for item in self.items if item.action is not Action.REFRESH]

    def of(self, action: Action) -> list[PlanItem]:
        return [item for item in self.items if item.action is action]

    def has_changes(self) -> bool:
        return bool(self.pending())


def _origin(want: CanonPolicy, live: CanonPolicy, baseline: CanonPolicy) -> Origin:
    if live == baseline:
        return Origin.REPO_CHANGE
    return Origin.TENANT_DRIFT if want == baseline else Origin.BOTH_CHANGED


def _adopt_candidate(
    key: str, want: CanonPolicy, matches: Sequence[LivePolicy]
) -> LivePolicy | None:
    """The one custom policy this file should adopt, or None. Raises when it is unsafe to guess."""
    if any(m.source is Source.BUILT_IN for m in matches):
        raise ConfigError(
            f"{key}: the name {want.name!r} belongs to a built-in policy; "
            "built-ins cannot be adopted or deployed, so choose another name"
        )
    custom = [m for m in matches if m.source is Source.CUSTOM]
    if len(custom) > 1:
        ids = ", ".join(sorted(m.id for m in custom))
        raise ConfigError(
            f"{key}: adoption is ambiguous, {len(custom)} custom policies "
            f"are named {want.name!r}: {ids}"
        )
    return custom[0] if custom else None


def _settings_item(
    key: str, want: CanonPolicy, current: LivePolicy, baseline: CanonPolicy | None
) -> PlanItem | None:
    """The UPDATE or REFRESH (or nothing) for a policy that exists in the tenant."""
    shared = {"policy_id": current.id, "want": want, "live": current.policy, "baseline": baseline}
    if want == current.policy:
        if baseline is not None and current.policy != baseline:
            return PlanItem(key, Action.REFRESH, **shared)
        return None
    if baseline is None:
        return None
    origin = _origin(want, current.policy, baseline)
    return PlanItem(
        key,
        Action.UPDATE,
        origin=origin,
        needs_overwrite=origin is not Origin.REPO_CHANGE,
        flags=tuple(flags_for_change(current.policy, want)),
        **shared,
    )


def _create_item(key: str, want: CanonPolicy) -> PlanItem:
    return PlanItem(key, Action.CREATE, want=want, flags=tuple(flags_for_create(want)))


def _recreate_item(key: str, want: CanonPolicy, record: SnapshotPolicy) -> PlanItem:
    assert record.baseline is not None  # the snapshot model requires it for a managed record
    return PlanItem(
        key,
        Action.RECREATE,
        policy_id=record.id,
        want=want,
        baseline=record.baseline,
        needs_overwrite=True,
        flags=tuple(flags_for_recreate(record.baseline, want)),
    )


def _adopt_item(key: str, want: CanonPolicy, match: LivePolicy) -> PlanItem:
    differs = want != match.policy
    return PlanItem(
        key,
        Action.ADOPT,
        policy_id=match.id,
        want=want,
        live=match.policy,
        needs_overwrite=differs,
        flags=tuple(flags_for_change(match.policy, want)) if differs else (),
    )


def _rekey_item(key: str, want: CanonPolicy, old: SnapshotPolicy, current: LivePolicy) -> PlanItem:
    return PlanItem(
        key,
        Action.REKEY,
        policy_id=old.id,
        old_key=old.key,
        want=want,
        live=current.policy,
        baseline=old.baseline,
    )


def _removed_item(key: str, record: SnapshotPolicy, current: LivePolicy | None) -> PlanItem:
    """A managed policy whose file is gone: a delete, or just a record to drop."""
    if current is None:
        return PlanItem(key, Action.REFRESH, policy_id=record.id, baseline=record.baseline)
    return PlanItem(
        key,
        Action.DELETE,
        policy_id=record.id,
        live=current.policy,
        baseline=record.baseline,
        flags=(delete_flag(),),
    )


def build_plan(
    desired: Mapping[str, CanonPolicy],
    live: Sequence[LivePolicy],
    snapshot: Snapshot | None,
) -> Plan:
    managed = snapshot.managed() if snapshot else {}
    managed_ids = {record.id for record in managed.values()}
    live_by_id = {item.id: item for item in live}
    for key, record in managed.items():
        found = live_by_id.get(record.id)
        if found is not None and found.source is Source.BUILT_IN:
            raise ConfigError(
                f"{key}: the snapshot manages {record.id}, but that policy is built-in "
                "in the tenant; built-ins are never planned, so check the snapshot"
            )
    unmanaged_by_name: dict[str, list[LivePolicy]] = defaultdict(list)
    for item in live:
        if item.id not in managed_ids:
            unmanaged_by_name[item.policy.name.casefold()].append(item)
    desired_names = {policy.name.casefold() for policy in desired.values()}
    items: list[PlanItem] = []
    claimed: set[str] = set()  # live IDs a file already accounts for

    def orphan_named(name: str) -> SnapshotPolicy | None:
        """A managed policy whose file is gone and whose live name matches: a renamed folder."""
        for record in managed.values():
            current = live_by_id.get(record.id)
            if (
                record.key not in desired
                and record.id not in claimed
                and current is not None
                and current.policy.name.casefold() == name.casefold()
            ):
                return record
        return None

    def orphan_by_baseline(name: str) -> SnapshotPolicy | None:
        """An orphan whose baseline name matches: renamed in both the repo and the tenant.

        Only an unambiguous match is used. If an unmanaged policy also carries the name,
        neither re-keying nor adopting is a safe guess, so the run stops.
        """
        found = [
            record
            for record in managed.values()
            if record.key not in desired
            and record.id not in claimed
            and record.id in live_by_id
            and record.baseline is not None
            and record.baseline.name.casefold() == name.casefold()
            # a file carrying the live name re-keys this record by live name instead
            and live_by_id[record.id].policy.name.casefold() not in desired_names
        ]
        if len(found) != 1:
            return None
        strangers = [m for m in unmanaged_by_name.get(name.casefold(), []) if m.id not in claimed]
        if strangers:
            ids = ", ".join(sorted(m.id for m in strangers))
            raise ConfigError(
                f"the name {name!r} is ambiguous: managed policy {found[0].id} was last "
                f"applied with it and was renamed in the tenant, and unmanaged {ids} "
                "also carries it; rename one of them"
            )
        return found[0]

    for key, want in desired.items():
        record = managed.get(key)
        if record is not None:
            current = live_by_id.get(record.id)
            if current is None:
                # A previous create may have been saved without being recorded.
                saved = [
                    m
                    for m in unmanaged_by_name.get(want.name.casefold(), [])
                    if m.source is Source.CUSTOM and m.id not in claimed
                ]
                if len(saved) == 1 and saved[0].policy == want:
                    claimed.add(saved[0].id)
                    items.append(_adopt_item(key, want, saved[0]))
                    # The old record's policy is gone; drop it so the key has one record.
                    items.append(_removed_item(key, record, None))
                    continue
                items.append(_recreate_item(key, want, record))
                continue
            claimed.add(current.id)
            if item := _settings_item(key, want, current, record.baseline):
                items.append(item)
            continue

        old = orphan_named(want.name) or orphan_by_baseline(want.name)
        if old is not None:
            claimed.add(old.id)
            current = live_by_id[old.id]
            items.append(_rekey_item(key, want, old, current))
            if item := _settings_item(key, want, current, old.baseline):
                items.append(item)
            continue

        match = _adopt_candidate(key, want, unmanaged_by_name.get(want.name.casefold(), []))
        if match is None:
            items.append(_create_item(key, want))
        else:
            claimed.add(match.id)
            items.append(_adopt_item(key, want, match))

    for key, record in managed.items():
        if key not in desired and record.id not in claimed:
            items.append(_removed_item(key, record, live_by_id.get(record.id)))

    unmanaged = tuple(
        Unmanaged(item.id, item.policy.name, item.source)
        for item in sorted(live, key=lambda i: (i.policy.name.casefold(), i.id))
        if item.id not in managed_ids and item.id not in claimed
    )
    ordered = sorted(items, key=lambda i: (_ORDER.index(i.action), i.key))
    return Plan(items=tuple(ordered), unmanaged=unmanaged)
```

- [ ] **Step 4: Run the tests and lint**

Run: `python -m pytest -q && ruff check src tests`
Expected: all pass. If `ruff` reports long lines in `plan.py`, wrap them; do not change behaviour.

- [ ] **Step 5: Commit**

```bash
git add src/racpolicy/plan.py tests/test_plan.py
git commit -m "Add the pure planner with drift, adopt, re-key, and recreate handling"
```

---

### Task 13: Plan rendering

**Files:**
- Create: `src/racpolicy/render.py`
- Test: `tests/test_render.py`

**Interfaces:**
- Consumes: `Plan`, `PlanItem`, `Action`, `Origin`, `Unmanaged` (Task 12); `Flag`, `FlagKind` (Task 11); `CanonPolicy` (Task 7).
- Produces, in `racpolicy.render`:
  - `render_plan(plan: Plan, agent_names: Mapping[str, str] | None = None, tool_names: Mapping[str, str] | None = None) -> str`.
  - `summary_line(plan: Plan) -> str`, for example `2 to create, 1 to update, 1 to delete, 3 unmanaged`.
  - `diff_lines(before: CanonPolicy | None, after: CanonPolicy | None) -> list[str]`.

The plan prints in this order: header summary; a `WEAKENING` block first (every weakening flag across all items), then `RULE CHANGED`, then `ESCALATION`, then the per-item list, then skipped-without-flag hints, then unmanaged. A flag is always printed with its policy key and field.

- [ ] **Step 1: Write the failing tests**

```python file=tests/test_render.py
from racpolicy.canon import CanonScope
from racpolicy.models import DesiredPolicy, Source
from racpolicy.normalize import canon_from_api, canon_from_desired, live_from_api
from racpolicy.plan import build_plan
from racpolicy.render import diff_lines, render_plan, summary_line
from racpolicy.snapshot import Snapshot, SnapshotPolicy
from tests.helpers import api_node, policy_data

ID1 = "00000000-0000-4000-8000-000000000001"


def want(**overrides):
    return canon_from_desired(DesiredPolicy.model_validate(policy_data(**overrides)), CanonScope())


def managed(**overrides):
    node = api_node(**overrides)
    policy = canon_from_api(node)
    record = SnapshotPolicy(
        id=ID1, key="no-pii", source=Source.CUSTOM, policy=policy, baseline=policy
    )
    return Snapshot(captured_at="t", tenant="x.example.com", policies=(record,))


def test_an_empty_plan_says_so():
    plan = build_plan({}, [], None)
    assert summary_line(plan) == "no changes"
    assert "No changes" in render_plan(plan)


def test_the_summary_counts_each_action():
    live = [live_from_api(api_node(id="00000000-0000-4000-8000-000000000009", name="Stranger"))]
    plan = build_plan({"a": want(name="A"), "b": want(name="B")}, live, None)
    assert summary_line(plan) == "2 to create, 1 unmanaged"


def test_weakenings_print_before_everything_else():
    snap = managed(status="ACTIVE", enforcementType="BLOCK")
    change = want(status="INACTIVE", enforcement="MONITOR", rule={"instructions": "new"})
    live = [live_from_api(api_node(status="ACTIVE", enforcementType="BLOCK"))]
    text = render_plan(build_plan({"no-pii": change}, live, snap))
    assert text.index("WEAKENING") < text.index("RULE CHANGED")
    assert text.index("WEAKENING") < text.index("UPDATE no-pii")
    assert "no-pii" in text.split("UPDATE no-pii")[0]


def test_every_flag_names_its_policy_and_field():
    live = [live_from_api(api_node(enforcementType="BLOCK"))]
    snap = managed(enforcementType="BLOCK")
    text = render_plan(build_plan({"no-pii": want()}, live, snap))
    assert "WEAKENING no-pii enforcement: enforcement lowered: BLOCK -> MONITOR" in text


def test_flags_are_not_printed_twice():
    live = [live_from_api(api_node(enforcementType="BLOCK"))]
    snap = managed(enforcementType="BLOCK")
    text = render_plan(build_plan({"no-pii": want()}, live, snap))
    assert text.count("enforcement lowered") == 1


def test_rule_changes_show_removed_and_added_text_in_full():
    snap = managed()
    live = [live_from_api(api_node())]
    change = want(rule={"instructions": "Flag nothing at all."})
    text = render_plan(build_plan({"no-pii": change}, live, snap))
    assert "no-pii rule.instructions" in text
    assert "      - Flag prompts that contain personal data." in text
    assert "      + Flag nothing at all." in text


def test_a_multi_line_rule_is_shown_line_by_line():
    snap = managed()
    live = [live_from_api(api_node())]
    change = want(rule={"instructions": "line one\nline two"})
    text = render_plan(build_plan({"no-pii": change}, live, snap))
    assert "      + line one\n      + line two" in text


def test_a_create_shows_only_the_added_rule_text():
    text = render_plan(build_plan({"no-pii": want()}, [], None))
    assert "CREATE no-pii" in text
    assert "      + Flag prompts that contain personal data." in text
    assert "      - " not in text


def test_tenant_drift_is_labelled_and_names_the_flag_that_clears_it():
    snap = managed()
    live = [live_from_api(api_node(enforcementType="BLOCK"))]
    text = render_plan(build_plan({"no-pii": want()}, live, snap))
    assert "tenant drift" in text
    assert "--overwrite-drift" in text


def test_a_delete_says_what_it_does_and_names_its_flag():
    snap = managed()
    live = [live_from_api(api_node())]
    text = render_plan(build_plan({}, live, snap))
    assert "DELETE no-pii" in text
    assert "archive" in text and "--allow-delete" in text


def test_a_delete_shows_tenant_side_changes_next_to_it():
    snap = managed()
    live = [live_from_api(api_node(status="ACTIVE"))]
    text = render_plan(build_plan({}, live, snap))
    assert "changed in the tenant" in text
    assert "    status: INACTIVE -> ACTIVE" in text


def test_unmanaged_policies_are_listed_with_a_note():
    live = [live_from_api(api_node(name="Created in the UI"))]
    text = render_plan(build_plan({}, live, None))
    assert "Unmanaged" in text and "Created in the UI" in text
    assert "never modified" in text


def test_scope_ids_are_shown_with_names_when_known():
    node = {"agents": {"mode": "ONLY", "ids": ["a-1"]}, "tools": None}
    before, after = canon_from_api(api_node()), canon_from_api(api_node(scope=node))
    named = "\n".join(diff_lines(before, after, {"a-1": "Finance Assistant"}, {}))
    assert "scope.agents: all -> ONLY [Finance Assistant (a-1)]" in named
    unnamed = "\n".join(diff_lines(before, after))
    assert "scope.agents: all -> ONLY [a-1]" in unnamed


def test_diff_lines_cover_changed_fields_only():
    lines = diff_lines(want(), want(severity="LOW", status="ACTIVE"))
    joined = "\n".join(lines)
    assert "severity: HIGH -> LOW" in joined
    assert "status: INACTIVE -> ACTIVE" in joined
    assert "name" not in joined
    assert diff_lines(want(), want()) == []


def test_diff_lines_for_a_create_list_the_settings():
    joined = "\n".join(diff_lines(None, want()))
    assert "status: INACTIVE" in joined and "enforcement: MONITOR" in joined


HEADER = "changed in the tenant since last applied:"


def _nl_rule(text):
    return {
        "instructions": text,
        "definitions": None,
        "safe": None,
        "violates": None,
        "examples": [],
    }


def _live_rule(text):
    return live_from_api(api_node(naturalLanguageRule=_nl_rule(text)))


def test_a_delete_shows_tenant_side_rule_edits_under_the_header():
    snap = managed()
    plan = build_plan({}, [_live_rule("Flag nothing.")], snap)
    text = render_plan(plan)
    block = text.split("DELETE no-pii")[1].split("\n\n")[0]
    assert HEADER in block
    assert not block.rstrip().endswith(HEADER)
    assert text.index(HEADER) < text.index("- Flag prompts that contain personal data.")
    assert text.index(HEADER) < text.index("+ Flag nothing.")


def test_a_drifted_update_shows_tenant_side_rule_edits_under_the_header():
    snap = managed()
    plan = build_plan({"no-pii": want(severity="LOW")}, [_live_rule("Flag nothing.")], snap)
    text = render_plan(plan)
    assert "[both changed]" in text
    assert text.index(HEADER) < text.index("- Flag prompts that contain personal data.")
    assert text.index(HEADER) < text.index("+ Flag nothing.")


def test_rule_text_with_an_after_line_is_not_split_in_the_wrong_place():
    snap = managed(naturalLanguageRule=_nl_rule("intro\nafter:\nsecret old tail"))
    live = [_live_rule("intro\nafter:\nsecret old tail")]
    text = render_plan(build_plan({"no-pii": want(rule={"instructions": "new"})}, live, snap))
    for line in ("      - intro", "      - after:", "      - secret old tail", "      + new"):
        assert line in text
    assert "      + secret old tail" not in text


def test_a_tenant_header_is_always_followed_by_a_deeper_line():
    snap = managed()
    plans = [
        build_plan({}, [_live_rule("Flag nothing.")], snap),
        build_plan({}, [live_from_api(api_node(status="ACTIVE"))], snap),
        build_plan({"no-pii": want(severity="LOW")}, [_live_rule("Flag nothing.")], snap),
        build_plan({"no-pii": want()}, [live_from_api(api_node(enforcementType="BLOCK"))], snap),
    ]
    for plan in plans:
        lines = render_plan(plan).split("\n")
        for i, line in enumerate(lines):
            if line.strip() == HEADER:
                indent = len(line) - len(line.lstrip())
                nxt = lines[i + 1]
                assert len(nxt) - len(nxt.lstrip()) > indent


def test_a_recreate_that_weakens_the_baseline_prints_its_weakenings_first():
    snap = managed(status="ACTIVE", enforcementType="BLOCK", severity="CRITICAL")
    change = want(
        status="INACTIVE", enforcement="MONITOR", severity="LOW", rule={"instructions": "x"}
    )
    text = render_plan(build_plan({"no-pii": change}, [], snap))
    assert "WEAKENING no-pii status: turned off: ACTIVE -> INACTIVE" in text
    assert "WEAKENING no-pii enforcement: enforcement lowered: BLOCK -> MONITOR" in text
    assert "WEAKENING no-pii severity: severity lowered: CRITICAL -> LOW" in text
    assert "      - Flag prompts that contain personal data." in text
    assert "      + x" in text
    assert text.index("WEAKENING") < text.index("RULE CHANGED") < text.index("RECREATE no-pii")
    assert "needs --overwrite-drift" in text


def test_a_recreate_of_an_active_blocking_policy_prints_an_escalation():
    snap = managed(status="ACTIVE", enforcementType="ASK_FALLBACK_TO_MONITOR")
    change = want(status="ACTIVE", enforcement="ASK_FALLBACK_TO_MONITOR")
    text = render_plan(build_plan({"no-pii": change}, [], snap))
    assert "ESCALATION no-pii enforcement: created ACTIVE with ASK_FALLBACK_TO_MONITOR" in text
    assert "RECREATE no-pii" in text and "needs --overwrite-drift" in text
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_render.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'racpolicy.render'`

- [ ] **Step 3: Write the implementation**

```python file=src/racpolicy/render.py
"""Turn a plan into text a reviewer can read. Weakenings come first."""

from collections import Counter
from collections.abc import Mapping

from racpolicy.canon import CanonPolicy, CanonScope, CanonTarget
from racpolicy.flags import FlagKind, rule_flags
from racpolicy.plan import Action, Origin, Plan, PlanItem

_NOUN = {
    Action.CREATE: "to create",
    Action.RECREATE: "to recreate",
    Action.ADOPT: "to adopt",
    Action.REKEY: "to re-key",
    Action.UPDATE: "to update",
    Action.DELETE: "to delete",
    Action.REFRESH: "baselines to refresh",
}
_FLAG_TITLES = {
    FlagKind.WEAKENING: "WEAKENING: applying this would lower protection in the tenant",
    FlagKind.RULE_CHANGED: "RULE CHANGED: read the rule text (- removed, + added)",
    FlagKind.ESCALATION: "ESCALATION: applying this could block or interrupt agents",
}
_RULE_FIELDS = ("definitions", "safe", "violates")


def summary_line(plan: Plan) -> str:
    counts = Counter(item.action for item in plan.items)
    parts = [f"{counts[action]} {_NOUN[action]}" for action in Action if counts[action]]
    if plan.unmanaged:
        parts.append(f"{len(plan.unmanaged)} unmanaged")
    return ", ".join(parts) or "no changes"


def _scope_text(
    target: CanonTarget | None,
    names: Mapping[str, str],
) -> str:
    if target is None:
        return "all"
    labelled = [f"{names[i]} ({i})" if i in names else i for i in target.ids]
    return f"{target.mode.value} [{', '.join(labelled)}]"


def _scope_lines(
    before: CanonScope | None,
    after: CanonScope | None,
    agent_names: Mapping[str, str],
    tool_names: Mapping[str, str],
) -> list[str]:
    lines = []
    for label, names in (("agents", agent_names), ("tools", tool_names)):
        old = getattr(before, label) if before else None
        new = getattr(after, label) if after else None
        if before is not None and old == new:
            continue
        if before is None:
            lines.append(f"scope.{label}: {_scope_text(new, names)}")
        else:
            lines.append(f"scope.{label}: {_scope_text(old, names)} -> {_scope_text(new, names)}")
    return lines


def diff_lines(
    before: CanonPolicy | None,
    after: CanonPolicy | None,
    agent_names: Mapping[str, str] | None = None,
    tool_names: Mapping[str, str] | None = None,
) -> list[str]:
    """The settings that differ. Rule text is shown by its flag, never summarised here."""
    if after is None:
        return []
    agents, tools = agent_names or {}, tool_names or {}
    fields = ("status", "enforcement", "severity", "name", "description")
    lines = []
    for field in fields:
        new = getattr(after, field)
        if before is None:
            if field in ("status", "enforcement", "severity"):
                lines.append(f"{field}: {getattr(new, 'value', new)}")
            continue
        old = getattr(before, field)
        if old != new:
            lines.append(f"{field}: {getattr(old, 'value', old)} -> {getattr(new, 'value', new)}")
    for field in ("monitored_surfaces", "enforced_surfaces", "categories"):
        new = tuple(getattr(v, "value", v) for v in getattr(after, field))
        old = tuple(getattr(v, "value", v) for v in getattr(before, field)) if before else None
        if old is None or old != new:
            before_text = f"[{', '.join(old)}] -> " if old is not None else ""
            lines.append(f"{field}: {before_text}[{', '.join(new)}]")
    lines += _scope_lines(before.scope if before else None, after.scope, agents, tools)
    return lines


def _flag_lines(items: list[PlanItem]) -> list[str]:
    """One line per flag, grouped with weakenings first. Rule text is shown in full below it."""
    lines: list[str] = []
    for kind in FlagKind:
        flagged = [(item.key, flag) for item in items for flag in item.flags if flag.kind is kind]
        if not flagged:
            continue
        lines.append(_FLAG_TITLES[kind])
        for key, flag in flagged:
            if kind is FlagKind.RULE_CHANGED:
                lines.append(f"  {key} {flag.field}")
                lines += _rule_block(flag.before or "", flag.after or "")
            else:
                lines.append(f"  {kind.value} {key} {flag.field}: {flag.detail}")
        lines.append("")
    return lines


def _rule_block(before: str, after: str) -> list[str]:
    """Show a rule change as removed and added text, never cut off."""
    lines = [f"      - {line}" for line in before.split("\n")] if before else []
    lines += [f"      + {line}" for line in after.split("\n")] if after else []
    return lines


def _tenant_changes(item: PlanItem) -> list[str]:
    if item.live is None or item.baseline is None or item.live == item.baseline:
        return []
    body = [f"    {line}" for line in diff_lines(item.baseline, item.live)]
    for flag in rule_flags(item.baseline.rule, item.live.rule):
        body.append(f"    {flag.field}")
        body += [f"    {line}" for line in _rule_block(flag.before or "", flag.after or "")]
    if not body:
        return []
    return ["changed in the tenant since last applied:"] + body


def _item_lines(item: PlanItem, agents: Mapping[str, str], tools: Mapping[str, str]) -> list[str]:
    title = f"{item.action.value} {item.key}"
    if item.action is Action.REKEY:
        title += f"  (was {item.old_key})"
    if item.origin is not None:
        title += f"  [{item.origin.value}]"
    lines = [title]
    if item.action is Action.DELETE:
        lines.append("  archives the policy and dismisses its open alerts;")
        lines.append("  the API reference documents no restore")
        lines.append("  needs --allow-delete")
        lines += [f"  {line}" for line in _tenant_changes(item)]
        return lines
    if item.action in (Action.UPDATE, Action.ADOPT):
        lines += [f"  {line}" for line in diff_lines(item.live, item.want, agents, tools)]
    elif item.action in (Action.CREATE, Action.RECREATE):
        lines += [f"  {line}" for line in diff_lines(None, item.want, agents, tools)]
    if item.origin in (Origin.TENANT_DRIFT, Origin.BOTH_CHANGED):
        lines += [f"  {line}" for line in _tenant_changes(item)]
    if item.action is Action.RECREATE:
        lines.append("  the policy was removed from the tenant;")
        lines.append("  applying creates it again with a new ID")
    if item.needs_overwrite:
        lines.append("  needs --overwrite-drift")
    return lines


def render_plan(
    plan: Plan,
    agent_names: Mapping[str, str] | None = None,
    tool_names: Mapping[str, str] | None = None,
) -> str:
    agents, tools = agent_names or {}, tool_names or {}
    if not plan.items and not plan.unmanaged:
        return "No changes.\n"
    out = [f"Plan: {summary_line(plan)}", ""]
    out += _flag_lines(list(plan.items))
    pending = plan.pending()
    if pending:
        for item in pending:
            out += _item_lines(item, agents, tools)
            out.append("")
    elif plan.items:
        out += ["No changes to apply. The snapshot baselines will be refreshed.", ""]
    else:
        out += ["No changes.", ""]
    if plan.unmanaged:
        out.append("Unmanaged policies (never modified or deleted by this repo):")
        out += [f"  {u.name}  [{u.source.value}]  {u.id}" for u in plan.unmanaged]
        out.append("")
    return "\n".join(out)
```

- [ ] **Step 4: Run the tests and lint**

Run: `python -m pytest -q && ruff check src tests`
Expected: all pass. If `ruff` reports long lines, wrap them without changing behaviour.

- [ ] **Step 5: Commit**

```bash
git add src/racpolicy/render.py tests/test_render.py
git commit -m "Add plan rendering with weakenings printed first"
```

---
### Task 14: Apply

**Files:**
- Create: `src/racpolicy/apply.py`
- Modify: `tests/fake_tenant.py` (add the write side)
- Test: `tests/test_apply.py`

**Interfaces:**
- Consumes: `Plan`, `PlanItem`, `Action` (Task 12); `create_input`, `update_input`, `live_from_api` (Task 7); `Snapshot`, `SnapshotPolicy`, `Names`, `names_for` (Task 9); `ItemResult`, `MAX_BATCH` (Task 6); `ApiError` (Task 1); `CanonPolicy`, `LivePolicy` (Task 7); `Source` (Task 3).
- Produces, in `racpolicy.apply`:
  - `Outcome(key: str, action: Action, ok: bool, message: str)`, `Skipped(item: PlanItem, reason: str)`.
  - `ApplyResult(snapshot: Snapshot, outcomes: tuple[Outcome, ...], skipped: tuple[Skipped, ...], refreshed: int)` with `.failed -> list[Outcome]` and `.exit_code -> int` (1 when anything failed or was skipped, else 0).
  - `apply_plan(client, plan: Plan, snapshot: Snapshot, on_disk: Snapshot | None, names: Names, *, allow_delete: bool, overwrite_drift: bool, save: Callable[[Snapshot], None], now: Callable[[], str]) -> ApplyResult`.
- Behaviour (spec section 10): items that need `--allow-delete` or `--overwrite-drift` are skipped without the flag and listed. Order is bookkeeping, then creates and recreates, then updates (including adopts that change settings), then deletes, each in batches of up to 100. The snapshot is saved after the bookkeeping step and after every batch, and only when it differs from what is on disk. A failed item or a failed batch never stops the rest. A create call that fails part-way is recovered by re-listing the tenant by exact name. A successful write sets the record's baseline to the state just written.
- Produces for tests: `FakeTenant` gains `create_policies`, `update_policies`, `delete_policies`, and the knobs `fail_create_after: dict[int, int]` (call number to how many items are saved before the call raises), `reject_names: dict[str, str]`, `deny_enforcement: bool`, plus `create_batches`, `update_batches`, `delete_batches` records.

- [ ] **Step 1: Extend the fake tenant with the write side**

```python file=tests/fake_tenant.py edit-old
from tests.helpers import api_node
```

```python file=tests/fake_tenant.py edit-new
from racpolicy.client import ItemResult
from racpolicy.errors import ApiError
from tests.helpers import api_node
```

```python file=tests/fake_tenant.py edit-old
        self.policies: dict[str, dict[str, Any]] = {}
        self.calls: list[str] = []
        self._counter = 0
```

```python file=tests/fake_tenant.py edit-new
        self.policies: dict[str, dict[str, Any]] = {}
        self.calls: list[str] = []
        self._counter = 0
        self.create_batches: list[int] = []
        self.update_batches: list[list[dict[str, Any]]] = []
        self.delete_batches: list[list[str]] = []
        self.fail_create_after: dict[int, int] = {}
        self.reject_names: dict[str, str] = {}
        self.deny_enforcement = False
```

```python file=tests/fake_tenant.py edit-old
    def list_categories(self) -> list[str]:
        self.calls.append("list_categories")
        return list(self.categories)
```

```python file=tests/fake_tenant.py edit-new
    def list_categories(self) -> list[str]:
        self.calls.append("list_categories")
        return list(self.categories)

    @staticmethod
    def _rule_node(rule: dict[str, Any]) -> dict[str, Any]:
        return {
            "instructions": rule["instructions"],
            "definitions": rule.get("definitions"),
            "safe": rule.get("safe"),
            "violates": rule.get("violates"),
            "examples": list(rule.get("examples", [])),
        }

    @staticmethod
    def _scope_node(scope: dict[str, Any] | None) -> dict[str, Any]:
        scope = scope or {}
        return {"agents": scope.get("agents"), "tools": scope.get("tools")}

    def _node_from_create(self, item: dict[str, Any]) -> dict[str, Any]:
        return api_node(
            id=self.new_id(),
            name=item["name"],
            description=item.get("description"),
            status=item["status"],
            enforcementType=item["enforcementType"],
            severity=item["severity"],
            monitoredSurfaces=list(item["monitoredSurfaces"]),
            enforcedSurfaces=list(item["enforcedSurfaces"]),
            categories=[{"name": name} for name in item.get("categories", [])],
            naturalLanguageRule=self._rule_node(item["naturalLanguageRule"]),
            scope=self._scope_node(item.get("scope")),
        )

    def create_policies(self, items) -> list[ItemResult]:
        self.calls.append("create_policies")
        self.create_batches.append(len(items))
        saved_before_failure = self.fail_create_after.get(len(self.create_batches))
        results = []
        for index, item in enumerate(items):
            if saved_before_failure is not None and index >= saved_before_failure:
                raise ApiError("create failed after saving some policies")
            rejection = self.reject_names.get(item["name"])
            if rejection:
                results.append(ItemResult(index, None, False, "INVALID_INPUT", rejection))
                continue
            node = self._node_from_create(item)
            self.policies[node["id"]] = node
            results.append(ItemResult(index, node["id"], True, None, None))
        return results

    def _apply_update(self, node: dict[str, Any], item: dict[str, Any]) -> None:
        """Mirror the API: fields that are left out keep their value."""
        for field in ("name", "status", "enforcementType", "severity"):
            if field in item:
                node[field] = item[field]
        if "description" in item:
            node["description"] = item["description"] or None
        for field in ("monitoredSurfaces", "enforcedSurfaces"):
            if field in item:
                node[field] = list(item[field]["values"])
        if "categories" in item:
            node["categories"] = [{"name": name} for name in item["categories"]["values"]]
        if "naturalLanguageRule" in item:
            node["naturalLanguageRule"] = self._rule_node(item["naturalLanguageRule"])
        if "scope" in item:
            node["scope"] = self._scope_node(item["scope"])

    def update_policies(self, items) -> list[ItemResult]:
        self.calls.append("update_policies")
        self.update_batches.append(copy.deepcopy(list(items)))
        results = []
        for index, item in enumerate(items):
            policy_id = item["policyId"]
            node = self.policies.get(policy_id)
            if node is None:
                results.append(ItemResult(index, policy_id, False, "NOT_FOUND", "no such policy"))
            elif "enforcementType" in item and self.deny_enforcement:
                message = "changing enforcement needs the enforcement permission"
                results.append(ItemResult(index, policy_id, False, "PERMISSION_DENIED", message))
            else:
                self._apply_update(node, item)
                results.append(ItemResult(index, policy_id, True, None, None))
        return results

    def delete_policies(self, policy_ids) -> list[ItemResult]:
        self.calls.append("delete_policies")
        self.delete_batches.append(list(policy_ids))
        results = []
        for index, policy_id in enumerate(policy_ids):
            node = self.policies.get(policy_id)
            if node is None:
                results.append(ItemResult(index, policy_id, False, "NOT_FOUND", "no such policy"))
            elif node["source"] == "BUILT_IN":
                message = "built-in policies cannot be deleted"
                results.append(ItemResult(index, policy_id, False, "NOT_ALLOWED", message))
            else:
                del self.policies[policy_id]
                results.append(ItemResult(index, policy_id, True, None, None))
        return results
```

- [ ] **Step 2: Write the failing apply tests**

```python file=tests/test_apply.py
import pytest

from racpolicy.apply import apply_plan
from racpolicy.canon import CanonScope, CanonTarget
from racpolicy.models import DesiredPolicy, ScopeMode
from racpolicy.normalize import canon_from_desired, live_from_api
from racpolicy.plan import Action, build_plan
from racpolicy.snapshot import Names, Snapshot, merge_capture
from tests.fake_tenant import FakeTenant
from tests.helpers import policy_data

TENANT = "example.my.rubrik.com"
NOW = "2026-12-01T00:00:00Z"
A1 = "00000000-0000-4000-8000-0000000000a1"
NO_NAMES = Names(agents={}, tools={})


def canon_map(files):
    return {
        key: canon_from_desired(
            DesiredPolicy.model_validate(policy_data(**overrides)), CanonScope()
        )
        for key, overrides in files.items()
    }


def run(fake, files, on_disk=None, *, allow_delete=False, overwrite_drift=False):
    """What the CLI does: observe the tenant, plan, apply. Returns (result, saved snapshots)."""
    live = [live_from_api(node) for node in fake.list_policies()]
    snapshot = merge_capture(on_disk, live, NO_NAMES, TENANT, NOW)
    plan = build_plan(canon_map(files), live, snapshot)
    saved = []
    result = apply_plan(
        fake,
        plan,
        snapshot,
        on_disk,
        NO_NAMES,
        allow_delete=allow_delete,
        overwrite_drift=overwrite_drift,
        save=saved.append,
        now=lambda: NOW,
    )
    return result, saved


def many(count):
    return {f"p-{i:03d}": {"name": f"Policy {i:03d}"} for i in range(count)}


def test_a_new_policy_is_created_and_recorded_as_managed():
    fake = FakeTenant()
    result, saved = run(fake, {"no-pii": {}})
    assert result.exit_code == 0
    assert [(o.key, o.action, o.ok) for o in result.outcomes] == [
        ("no-pii", Action.CREATE, True)
    ]
    (record,) = result.snapshot.policies
    assert record.key == "no-pii" and record.id in fake.policies
    assert record.baseline == record.policy == canon_map({"no-pii": {}})["no-pii"]
    assert len(saved) == 1


def test_101_creates_run_as_two_batches_and_the_snapshot_is_saved_after_each():
    fake = FakeTenant()
    result, saved = run(fake, many(101))
    assert fake.create_batches == [100, 1]
    assert len(saved) == 2
    assert len(saved[0].managed()) == 100
    assert len(saved[1].managed()) == 101
    assert result.exit_code == 0


def test_a_crash_between_batches_leaves_the_first_batch_recorded_on_disk():
    """The save callback is the only thing that reaches disk. If the process dies on the
    second batch, what was saved after the first batch is all a rerun has to go on."""

    class Crash(BaseException):
        """Not an Exception, so nothing in apply can swallow it, like a killed process."""

    fake = FakeTenant()
    real_create = fake.create_policies

    def crash_on_second_call(items):
        if len(fake.create_batches) == 1:
            raise Crash
        return real_create(items)

    fake.create_policies = crash_on_second_call
    live = []
    snapshot = merge_capture(None, live, NO_NAMES, TENANT, NOW)
    plan = build_plan(canon_map(many(101)), live, snapshot)
    on_disk = []
    with pytest.raises(Crash):
        apply_plan(
            fake,
            plan,
            snapshot,
            None,
            NO_NAMES,
            allow_delete=False,
            overwrite_drift=False,
            save=on_disk.append,
            now=lambda: NOW,
        )
    assert len(on_disk) == 1
    assert len(on_disk[0].managed()) == 100
    assert len(fake.policies) == 100


def test_a_failed_second_batch_keeps_the_first_hundred_and_a_rerun_finishes():
    fake = FakeTenant()
    fake.fail_create_after = {2: 0}
    first, _ = run(fake, many(101))
    assert first.exit_code == 1
    assert len(first.snapshot.managed()) == 100
    assert [o.ok for o in first.outcomes].count(False) == 1

    fake.fail_create_after = {}
    second, _ = run(fake, many(101), on_disk=first.snapshot)
    assert second.exit_code == 0
    assert fake.create_batches == [100, 1, 1]
    assert len(fake.policies) == 101
    assert len(second.snapshot.managed()) == 101


def test_a_create_call_that_fails_after_saving_some_is_recovered_by_name():
    fake = FakeTenant()
    fake.fail_create_after = {1: 2}
    result, _ = run(fake, many(4))
    assert result.exit_code == 1
    assert len(fake.policies) == 2
    assert sorted(result.snapshot.managed()) == ["p-000", "p-001"]
    done = [o for o in result.outcomes if o.ok]
    lost = [o for o in result.outcomes if not o.ok]
    assert len(done) == 2 and all("recovered" in o.message for o in done)
    assert len(lost) == 2 and all("create failed" in o.message for o in lost)


def test_one_rejected_item_does_not_stop_the_others():
    fake = FakeTenant()
    fake.reject_names = {"Bad": "name is not allowed"}
    files = {"a": {"name": "Good"}, "b": {"name": "Bad"}, "c": {"name": "Fine"}}
    result, _ = run(fake, files)
    assert result.exit_code == 1
    assert sorted(result.snapshot.managed()) == ["a", "c"]
    (bad,) = result.failed
    assert bad.key == "b"
    assert "INVALID_INPUT" in bad.message and "name is not allowed" in bad.message


def test_an_update_sends_only_the_changed_fields_and_moves_the_baseline():
    fake = FakeTenant()
    first, _ = run(fake, {"no-pii": {}})
    (policy_id,) = fake.policies
    second, _ = run(fake, {"no-pii": {"severity": "LOW"}}, on_disk=first.snapshot)
    assert fake.update_batches == [[{"policyId": policy_id, "severity": "LOW"}]]
    assert second.exit_code == 0
    assert second.snapshot.managed()["no-pii"].baseline.severity.value == "LOW"


def test_a_run_with_nothing_to_do_makes_no_writes_and_saves_nothing():
    fake = FakeTenant()
    first, _ = run(fake, {"no-pii": {}})
    second, saved = run(fake, {"no-pii": {}}, on_disk=first.snapshot)
    assert second.exit_code == 0 and second.outcomes == ()
    assert saved == []
    assert fake.create_batches == [1] and fake.update_batches == []


def test_tenant_drift_is_skipped_until_overwrite_drift_is_passed():
    fake = FakeTenant()
    first, _ = run(fake, {"no-pii": {}})
    (policy_id,) = fake.policies
    fake.policies[policy_id]["enforcementType"] = "BLOCK"  # someone changed it in the UI

    skipped, _ = run(fake, {"no-pii": {}}, on_disk=first.snapshot)
    assert skipped.exit_code == 1
    assert [s.reason for s in skipped.skipped] == ["needs --overwrite-drift"]
    assert fake.update_batches == []
    assert fake.policies[policy_id]["enforcementType"] == "BLOCK"

    forced, _ = run(
        fake, {"no-pii": {}}, on_disk=skipped.snapshot, overwrite_drift=True
    )
    assert forced.exit_code == 0 and forced.skipped == ()
    assert fake.policies[policy_id]["enforcementType"] == "MONITOR"


def test_a_policy_removed_from_the_tenant_is_recreated_only_with_overwrite_drift():
    fake = FakeTenant()
    first, _ = run(fake, {"no-pii": {}})
    (old_id,) = fake.policies
    del fake.policies[old_id]

    skipped, _ = run(fake, {"no-pii": {}}, on_disk=first.snapshot)
    assert skipped.exit_code == 1 and fake.policies == {}

    forced, _ = run(
        fake, {"no-pii": {}}, on_disk=skipped.snapshot, overwrite_drift=True
    )
    (new_id,) = fake.policies
    assert new_id != old_id
    assert {r.id for r in forced.snapshot.policies} == {new_id}
    assert forced.snapshot.managed()["no-pii"].id == new_id


def test_adopting_a_matching_policy_writes_nothing_and_records_the_key():
    fake = FakeTenant()
    node = fake.add_policy()
    result, _ = run(fake, {"no-pii": {}})
    assert result.exit_code == 0
    assert fake.create_batches == [] and fake.update_batches == []
    record = result.snapshot.managed()["no-pii"]
    assert record.id == node["id"] and record.baseline == record.policy


def test_adopting_a_policy_with_different_settings_needs_overwrite_drift():
    fake = FakeTenant()
    node = fake.add_policy(enforcementType="BLOCK")
    skipped, _ = run(fake, {"no-pii": {}})
    assert skipped.exit_code == 1 and skipped.snapshot.managed() == {}
    assert fake.update_batches == []

    forced, _ = run(fake, {"no-pii": {}}, overwrite_drift=True)
    assert forced.exit_code == 0
    assert fake.update_batches == [
        [{"policyId": node["id"], "enforcementType": "MONITOR"}]
    ]
    assert forced.snapshot.managed()["no-pii"].id == node["id"]


def test_renaming_a_folder_moves_the_key_and_makes_no_api_write():
    fake = FakeTenant()
    first, _ = run(fake, {"old-key": {}})
    second, _ = run(fake, {"new-key": {}}, on_disk=first.snapshot)
    assert second.exit_code == 0
    assert list(second.snapshot.managed()) == ["new-key"]
    assert second.snapshot.managed()["new-key"].id == first.snapshot.managed()["old-key"].id
    assert fake.create_batches == [1]
    assert fake.update_batches == [] and fake.delete_batches == []


def test_a_tenant_change_that_matches_the_file_only_refreshes_the_baseline():
    fake = FakeTenant()
    first, _ = run(fake, {"no-pii": {}})
    (policy_id,) = fake.policies
    fake.policies[policy_id]["status"] = "ACTIVE"
    second, saved = run(
        fake, {"no-pii": {"status": "ACTIVE"}}, on_disk=first.snapshot
    )
    assert second.exit_code == 0 and second.refreshed == 1
    assert second.snapshot.managed()["no-pii"].baseline.status.value == "ACTIVE"
    assert fake.update_batches == []
    assert len(saved) == 1


def test_a_delete_needs_allow_delete_and_drift_does_not_matter():
    fake = FakeTenant()
    first, _ = run(fake, {"no-pii": {}})
    (policy_id,) = fake.policies
    fake.policies[policy_id]["status"] = "ACTIVE"  # drifted, and the file is now gone

    skipped, _ = run(fake, {}, on_disk=first.snapshot)
    assert skipped.exit_code == 1
    assert [s.reason for s in skipped.skipped] == ["needs --allow-delete"]
    assert policy_id in fake.policies

    done, _ = run(fake, {}, on_disk=skipped.snapshot, allow_delete=True)
    assert done.exit_code == 0
    assert fake.delete_batches == [[policy_id]]
    assert fake.policies == {} and done.snapshot.managed() == {}


def test_unmanaged_and_built_in_policies_are_never_touched():
    fake = FakeTenant()
    stranger = fake.add_policy(name="Created in the UI")
    built_in = fake.add_policy(name="Built-in", source="BUILT_IN", naturalLanguageRule=None)
    result, _ = run(
        fake, {"no-pii": {}}, allow_delete=True, overwrite_drift=True
    )
    assert result.exit_code == 0
    assert stranger["id"] in fake.policies and built_in["id"] in fake.policies
    assert fake.delete_batches == [] and fake.update_batches == []
    by_id = result.snapshot.by_id()
    assert by_id[stranger["id"]].key is None
    assert by_id[built_in["id"]].key is None


def test_a_denied_enforcement_change_fails_only_that_item():
    fake = FakeTenant()
    files = {"a": {"name": "A"}, "b": {"name": "B"}}
    first, _ = run(fake, files)
    fake.deny_enforcement = True
    changed = {"a": {"name": "A", "enforcement": "BLOCK"}, "b": {"name": "B", "severity": "LOW"}}
    second, _ = run(fake, changed, on_disk=first.snapshot)
    assert second.exit_code == 1
    (bad,) = second.failed
    assert bad.key == "a" and "PERMISSION_DENIED" in bad.message
    managed = second.snapshot.managed()
    assert managed["b"].baseline.severity.value == "LOW"
    assert managed["a"].baseline.enforcement.value == "MONITOR"


def test_scope_names_are_recorded_for_readability():
    fake = FakeTenant(agents={A1: "Finance Assistant"})
    scope = CanonScope(agents=CanonTarget(mode=ScopeMode.ONLY, ids=(A1,)))
    want = canon_from_desired(DesiredPolicy.model_validate(policy_data()), scope)
    plan = build_plan({"no-pii": want}, [], None)
    result = apply_plan(
        fake,
        plan,
        Snapshot(captured_at=NOW, tenant=TENANT),
        None,
        Names(agents={A1: "Finance Assistant"}, tools={}),
        allow_delete=False,
        overwrite_drift=False,
        save=lambda snapshot: None,
        now=lambda: NOW,
    )
    record = result.snapshot.managed()["no-pii"]
    assert record.scope_names.agents == {A1: "Finance Assistant"}
    assert record.baseline_scope_names.agents == {A1: "Finance Assistant"}
    assert fake.policies[record.id]["scope"]["agents"] == {"mode": "ONLY", "ids": [A1]}


def test_recovery_does_not_claim_one_saved_policy_for_two_items_with_the_same_name():
    fake = FakeTenant()
    fake.fail_create_after = {1: 1}
    result, _ = run(fake, {"a": {"name": "Same"}, "b": {"name": "Same"}})
    assert result.exit_code == 1
    assert len(fake.policies) == 1
    assert result.snapshot.managed() == {}
    assert [o.ok for o in result.outcomes] == [False, False]


def assert_no_duplicate_keys(saved):
    for snapshot in saved:
        Snapshot.model_validate(snapshot.model_dump())
        keys = [r.key for r in snapshot.policies if r.key]
        assert len(keys) == len(set(keys)), keys


def assert_adopted_after_a_lost_recreate(fake, second, old_id):
    creates_before = list(fake.create_batches)
    third, saved = run(fake, {"no-pii": {}}, on_disk=second.snapshot, overwrite_drift=True)
    assert third.exit_code == 0
    assert fake.create_batches == creates_before
    assert_no_duplicate_keys(saved)
    (new_id,) = fake.policies
    assert [n["name"] for n in fake.policies.values()] == ["No PII in prompts"]
    keyed = [r for r in third.snapshot.policies if r.key == "no-pii"]
    assert [r.id for r in keyed] == [new_id]
    assert old_id not in {r.id for r in third.snapshot.policies}


def test_a_recreate_that_was_saved_but_not_recorded_is_adopted_not_duplicated():
    from racpolicy.client import ItemResult

    fake = FakeTenant()
    first, _ = run(fake, {"no-pii": {}})
    (old_id,) = fake.policies
    del fake.policies[old_id]

    real_create = fake.create_policies

    def saved_but_no_id(items):
        # The server saves the policy, but the response carries no id to record.
        return [ItemResult(r.index, None, True, None, None) for r in real_create(items)]

    fake.create_policies = saved_but_no_id
    second, _ = run(fake, {"no-pii": {}}, on_disk=first.snapshot, overwrite_drift=True)
    assert second.exit_code == 1 and len(fake.policies) == 1

    fake.create_policies = real_create
    assert_adopted_after_a_lost_recreate(fake, second, old_id)


def test_a_recreate_saved_before_an_error_with_failed_recovery_is_adopted_not_duplicated():
    from racpolicy.errors import ApiError

    fake = FakeTenant()
    first, _ = run(fake, {"no-pii": {}})
    (old_id,) = fake.policies
    del fake.policies[old_id]

    real_create = fake.create_policies
    real_list = fake.list_policies

    def saved_then_error(items):
        real_create(items)
        raise ApiError("create failed after saving")

    def failing_recovery(*, names=None, sources=None):
        if names:
            raise ApiError("recovery listing failed")
        return real_list(names=names, sources=sources)

    fake.create_policies = saved_then_error
    fake.list_policies = failing_recovery
    second, _ = run(fake, {"no-pii": {}}, on_disk=first.snapshot, overwrite_drift=True)
    assert second.exit_code == 1 and len(fake.policies) == 1
    assert second.snapshot.managed()["no-pii"].id == old_id

    fake.create_policies = real_create
    fake.list_policies = real_list
    assert_adopted_after_a_lost_recreate(fake, second, old_id)


def test_an_update_with_an_empty_payload_never_advances_the_baseline(monkeypatch):
    # The planner says the file differs from live, so an empty payload means update_input
    # and the planner disagree. Recording baseline=want would hide a change never written.
    import racpolicy.apply as apply_module
    from racpolicy.errors import PipelineError

    fake = FakeTenant()
    first, _ = run(fake, {"no-pii": {}})
    monkeypatch.setattr(apply_module, "update_input", lambda *args: None)
    saved = []
    with pytest.raises(PipelineError, match="no-pii: the plan says it differs"):
        live = [live_from_api(node) for node in fake.list_policies()]
        snapshot = merge_capture(first.snapshot, live, NO_NAMES, TENANT, NOW)
        plan = build_plan(canon_map({"no-pii": {"severity": "LOW"}}), live, snapshot)
        apply_plan(
            fake, plan, snapshot, first.snapshot, NO_NAMES,
            allow_delete=False, overwrite_drift=False, save=saved.append, now=lambda: NOW,
        )
    assert fake.update_batches == []
    for written in saved:
        assert written.managed()["no-pii"].baseline.severity.value == "HIGH"
```

- [ ] **Step 3: Run them and confirm they fail**

Run: `python -m pytest tests/test_apply.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'racpolicy.apply'`

- [ ] **Step 4: Write the implementation**

```python file=src/racpolicy/apply.py
"""Execute a plan. The snapshot is rewritten after every batch, so a run that stops
part-way leaves a snapshot that already knows about everything it finished."""

from collections import defaultdict
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from racpolicy.canon import CanonPolicy, LivePolicy
from racpolicy.client import MAX_BATCH, ItemResult
from racpolicy.errors import ApiError, PipelineError
from racpolicy.models import Source
from racpolicy.normalize import create_input, live_from_api, update_input
from racpolicy.plan import Action, Plan, PlanItem
from racpolicy.snapshot import Names, Snapshot, SnapshotPolicy, names_for


@dataclass(frozen=True)
class Outcome:
    key: str
    action: Action
    ok: bool
    message: str


@dataclass(frozen=True)
class Skipped:
    item: PlanItem
    reason: str


@dataclass(frozen=True)
class ApplyResult:
    snapshot: Snapshot
    outcomes: tuple[Outcome, ...]
    skipped: tuple[Skipped, ...]
    refreshed: int

    @property
    def failed(self) -> list[Outcome]:
        return [outcome for outcome in self.outcomes if not outcome.ok]

    @property
    def exit_code(self) -> int:
        return 1 if self.failed or self.skipped else 0


def _skip_reason(item: PlanItem, allow_delete: bool, overwrite_drift: bool) -> str | None:
    if item.action is Action.DELETE and not allow_delete:
        return "needs --allow-delete"
    if item.needs_overwrite and not overwrite_drift:
        return "needs --overwrite-drift"
    return None


def _batches(items: Sequence[PlanItem]) -> Iterator[list[PlanItem]]:
    for start in range(0, len(items), MAX_BATCH):
        yield list(items[start : start + MAX_BATCH])


def _failure(result: ItemResult) -> str:
    return f"{result.error_type or 'ERROR'}: {result.error_message or 'no message'}"


class _State:
    """The working snapshot. flush() saves it, but only when it differs from what is on disk."""

    def __init__(
        self,
        snapshot: Snapshot,
        on_disk: Snapshot | None,
        names: Names,
        save: Callable[[Snapshot], None],
        now: Callable[[], str],
    ) -> None:
        self.snapshot = snapshot
        self._records = {record.id: record for record in snapshot.policies}
        self._saved = {record.id: record for record in on_disk.policies} if on_disk else {}
        self._names = names
        self._save = save
        self._now = now

    def get(self, policy_id: str | None) -> SnapshotPolicy | None:
        return self._records.get(policy_id) if policy_id else None

    def knows(self, policy_id: str) -> bool:
        return policy_id in self._records

    def put(self, record: SnapshotPolicy) -> None:
        self._records[record.id] = record

    def drop(self, policy_id: str | None) -> None:
        if policy_id:
            self._records.pop(policy_id, None)

    def managed_record(self, key: str, policy_id: str, want: CanonPolicy) -> SnapshotPolicy:
        """A managed record whose policy and baseline are both the state just written."""
        scope_names = names_for(want.scope, self._names.agents, self._names.tools)
        return SnapshotPolicy(
            id=policy_id,
            key=key,
            source=Source.CUSTOM,
            policy=want,
            scope_names=scope_names,
            baseline=want,
            baseline_scope_names=scope_names,
        )

    def flush(self) -> None:
        if self._records == self._saved:
            return
        self.snapshot = self.snapshot.model_copy(
            update={"captured_at": self._now(), "policies": tuple(self._records.values())}
        )
        self._save(self.snapshot)
        self._saved = dict(self._records)


def _bookkeep(state: _State, items: Sequence[PlanItem], outcomes: list[Outcome]) -> int:
    """Changes that need no API call. Returns how many baselines were refreshed."""
    refreshed = 0
    for item in items:
        if item.action is Action.REKEY:
            record = state.get(item.policy_id)
            if record is not None:
                state.put(record.model_copy(update={"key": item.key}))
            message = f"key moved from {item.old_key}"
            outcomes.append(Outcome(item.key, item.action, True, message))
        elif item.action is Action.REFRESH:
            if item.want is None:
                state.drop(item.policy_id)
            else:
                assert item.policy_id is not None
                state.put(state.managed_record(item.key, item.policy_id, item.want))
            refreshed += 1
        elif item.action is Action.ADOPT and not item.needs_overwrite:
            assert item.policy_id is not None and item.want is not None
            state.put(state.managed_record(item.key, item.policy_id, item.want))
            outcomes.append(Outcome(item.key, item.action, True, "adopted"))
    return refreshed


def _record_created(
    state: _State, item: PlanItem, policy_id: str, outcomes: list[Outcome], message: str
) -> None:
    assert item.want is not None
    if item.action is Action.RECREATE:
        state.drop(item.policy_id)
    state.put(state.managed_record(item.key, policy_id, item.want))
    outcomes.append(Outcome(item.key, item.action, True, message))


def _recover_creates(
    client: Any, state: _State, batch: list[PlanItem], error: ApiError, outcomes: list[Outcome]
) -> None:
    """The call failed, but items before the failure may have been saved. Find them by name."""
    found: dict[str, list[LivePolicy]] = defaultdict(list)
    try:
        names = [item.want.name for item in batch if item.want is not None]
        for node in client.list_policies(names=names, sources=["CUSTOM"]):
            live = live_from_api(node)
            if not state.knows(live.id):
                found[live.policy.name.casefold()].append(live)
    except ApiError:
        found.clear()
    wanted = [item.want.name.casefold() for item in batch if item.want is not None]
    for item in batch:
        assert item.want is not None
        folded = item.want.name.casefold()
        matches = found.get(folded, [])
        # Two items sharing a name cannot be told apart, so neither is claimed.
        if wanted.count(folded) == 1 and len(matches) == 1 and matches[0].policy == item.want:
            message = "created (recovered after an error)"
            _record_created(state, item, matches[0].id, outcomes, message)
        else:
            outcomes.append(Outcome(item.key, item.action, False, str(error)))


def _create_batch(
    client: Any, state: _State, batch: list[PlanItem], outcomes: list[Outcome]
) -> None:
    inputs = [create_input(item.want) for item in batch if item.want is not None]
    try:
        results = client.create_policies(inputs)
    except ApiError as error:
        _recover_creates(client, state, batch, error, outcomes)
    else:
        for item, result in zip(batch, results, strict=True):
            if result.ok and result.policy_id:
                _record_created(state, item, result.policy_id, outcomes, "created")
            else:
                outcomes.append(Outcome(item.key, item.action, False, _failure(result)))
    state.flush()


def _update_batch(
    client: Any, state: _State, batch: list[PlanItem], outcomes: list[Outcome]
) -> None:
    payloads: list[dict[str, Any]] = []
    sending: list[PlanItem] = []
    for item in batch:
        assert item.policy_id is not None and item.live is not None and item.want is not None
        payload = update_input(item.policy_id, item.live, item.want)
        if payload is None:
            # The planner only sends items whose file differs from live, so an empty
            # payload is a bug. Recording baseline=want here would hide a change that
            # was never written; stop before this batch sends anything.
            raise PipelineError(
                f"{item.key}: the plan says it differs from the tenant, but no update "
                "fields were found; nothing was sent and its baseline was not changed"
            )
        payloads.append(payload)
        sending.append(item)
    if sending:
        try:
            results = client.update_policies(payloads)
        except ApiError as error:
            outcomes.extend(Outcome(i.key, i.action, False, str(error)) for i in sending)
        else:
            for item, result in zip(sending, results, strict=True):
                if result.ok:
                    assert item.policy_id is not None and item.want is not None
                    state.put(state.managed_record(item.key, item.policy_id, item.want))
                    verb = "updated" if item.action is Action.UPDATE else "adopted and updated"
                    outcomes.append(Outcome(item.key, item.action, True, verb))
                else:
                    outcomes.append(Outcome(item.key, item.action, False, _failure(result)))
    state.flush()


def _delete_batch(
    client: Any, state: _State, batch: list[PlanItem], outcomes: list[Outcome]
) -> None:
    ids = [item.policy_id for item in batch if item.policy_id is not None]
    try:
        results = client.delete_policies(ids)
    except ApiError as error:
        outcomes.extend(Outcome(i.key, i.action, False, str(error)) for i in batch)
    else:
        for item, result in zip(batch, results, strict=True):
            if result.ok:
                state.drop(item.policy_id)
                outcomes.append(Outcome(item.key, item.action, True, "deleted (archived)"))
            else:
                outcomes.append(Outcome(item.key, item.action, False, _failure(result)))
    state.flush()


def apply_plan(
    client: Any,
    plan: Plan,
    snapshot: Snapshot,
    on_disk: Snapshot | None,
    names: Names,
    *,
    allow_delete: bool,
    overwrite_drift: bool,
    save: Callable[[Snapshot], None],
    now: Callable[[], str],
) -> ApplyResult:
    state = _State(snapshot, on_disk, names, save, now)
    outcomes: list[Outcome] = []
    skipped: list[Skipped] = []
    todo: list[PlanItem] = []
    for item in plan.items:
        reason = _skip_reason(item, allow_delete, overwrite_drift)
        if reason:
            skipped.append(Skipped(item, reason))
        else:
            todo.append(item)

    refreshed = _bookkeep(state, todo, outcomes)
    state.flush()

    creates = [i for i in todo if i.action in (Action.CREATE, Action.RECREATE)]
    updates = [
        i
        for i in todo
        if i.action is Action.UPDATE or (i.action is Action.ADOPT and i.needs_overwrite)
    ]
    deletes = [i for i in todo if i.action is Action.DELETE]
    for batch in _batches(creates):
        _create_batch(client, state, batch, outcomes)
    for batch in _batches(updates):
        _update_batch(client, state, batch, outcomes)
    for batch in _batches(deletes):
        _delete_batch(client, state, batch, outcomes)
    state.flush()
    return ApplyResult(state.snapshot, tuple(outcomes), tuple(skipped), refreshed)
```

- [ ] **Step 5: Run the tests and lint**

Run: `python -m pytest -q && ruff check src tests`
Expected: all pass, `All checks passed!`

- [ ] **Step 6: Commit**

```bash
git add src/racpolicy/apply.py tests/fake_tenant.py tests/test_apply.py
git commit -m "Add apply with the drift gate, batching, recovery, and per-batch snapshot saves"
```

---

### Task 15: The `plan`, `check`, and `apply` commands

**Files:**
- Create: `src/racpolicy/report.py`
- Modify: `src/racpolicy/cli.py` (the full file is given below and replaces the Task 9 version)
- Test: `tests/test_report.py`, `tests/test_cli_commands.py`

**Interfaces:**
- Consumes: everything from Tasks 1 to 14.
- Produces:
  - `racpolicy.report.render_result(result: ApplyResult) -> str`.
  - In `racpolicy.cli`: `Prepared(on_disk, snapshot, names, plan)`, `prepare(client, config, desired, on_disk) -> Prepared`, and the commands `plan`, `check`, `apply` next to `capture`.
- Command rules (spec section 8): every command takes `--env` and `--root`. Files are loaded and validated, and the snapshot is read, before any network call. `plan` never writes. `check` is `plan` that exits 1 when anything is pending. `apply` prints the plan, asks for confirmation unless `--yes` (and only when something is pending), then applies. `apply` exits with the result's exit code. Declining the prompt exits 1.

- [ ] **Step 1: Write the failing report tests**

```python file=tests/test_report.py
from racpolicy.apply import ApplyResult, Outcome, Skipped
from racpolicy.plan import Action, PlanItem
from racpolicy.report import render_result
from racpolicy.snapshot import Snapshot

EMPTY = Snapshot(captured_at="t", tenant="x.example.com")


def result(outcomes=(), skipped=(), refreshed=0):
    return ApplyResult(EMPTY, tuple(outcomes), tuple(skipped), refreshed)


def test_nothing_applied():
    assert render_result(result()) == "Nothing was applied.\n"


def test_counts_what_was_done():
    outcomes = [
        Outcome("a", Action.CREATE, True, "created"),
        Outcome("b", Action.CREATE, True, "created"),
        Outcome("c", Action.UPDATE, True, "updated"),
    ]
    assert render_result(result(outcomes)).startswith("Applied: 2 created, 1 updated\n")


def test_failures_are_listed_with_their_message():
    outcomes = [Outcome("a", Action.UPDATE, False, "PERMISSION_DENIED: no")]
    text = render_result(result(outcomes))
    assert "FAILED a (UPDATE): PERMISSION_DENIED: no" in text
    assert "Applied" not in text


def test_skipped_items_name_the_flag_and_how_to_resolve():
    item = PlanItem("a", Action.DELETE, "p1")
    text = render_result(result(skipped=[Skipped(item, "needs --allow-delete")]))
    assert "SKIPPED a (DELETE): needs --allow-delete" in text
    assert "keep this run red" in text


def test_refreshed_baselines_are_mentioned():
    assert "Refreshed 2 snapshot baseline(s)" in render_result(result(refreshed=2))
```

- [ ] **Step 2: Write the report module**

```python file=src/racpolicy/report.py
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
```

- [ ] **Step 3: Run the report tests**

Run: `python -m pytest tests/test_report.py -q`
Expected: all pass.

- [ ] **Step 4: Write the failing command tests**

```python file=tests/test_cli_commands.py
import shutil

import pytest
from typer.testing import CliRunner

from racpolicy import cli
from racpolicy.loader import snapshot_path
from racpolicy.snapshot import load_snapshot
from tests.fake_tenant import FakeTenant
from tests.helpers import write_env, write_policy

runner = CliRunner()
TENANT = "example.my.rubrik.com"
A1 = "00000000-0000-4000-8000-0000000000a1"
SCOPE = {
    "agents": {"mode": "ONLY", "names": ["finance assistant"]},
    "tools": {"mode": "ALL_EXCEPT", "names": ["WEB_SEARCH"]},
}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    write_env(tmp_path)
    monkeypatch.setenv("RAC_DEV_CLIENT_ID", "client|abc")
    monkeypatch.setenv("RAC_DEV_CLIENT_SECRET", "fake-secret-value-123456")
    return tmp_path


@pytest.fixture
def fake(monkeypatch):
    tenant = FakeTenant(
        agents={A1: "Finance Assistant"}, tools={"t1": "web_search"}, categories=("pci",)
    )
    monkeypatch.setattr(cli, "open_client", lambda config: tenant)
    return tenant


def run(repo, *args, input=None):
    return runner.invoke(
        cli.app, [*args, "--env", "dev", "--root", str(repo)], input=input
    )


def snapshot(repo):
    return load_snapshot(snapshot_path(repo, "dev"), TENANT)


def test_help_lists_every_command():
    result = runner.invoke(cli.app, ["--help"])
    for command in ("capture", "plan", "check", "apply"):
        assert command in result.output


def test_plan_shows_the_plan_and_changes_nothing(repo, fake):
    write_policy(repo, "no-pii")
    result = run(repo, "plan")
    assert result.exit_code == 0
    assert "CREATE no-pii" in result.output
    assert "Flag prompts that contain personal data." in result.output
    assert fake.policies == {}
    assert not snapshot_path(repo, "dev").exists()


def test_apply_creates_then_a_second_run_and_check_agree(repo, fake):
    write_policy(repo, "no-pii")
    first = run(repo, "apply", "--yes")
    assert first.exit_code == 0, first.output
    assert "1 created" in first.output
    assert len(fake.policies) == 1
    assert snapshot(repo).managed()["no-pii"].baseline is not None

    again = run(repo, "apply", "--yes")
    assert again.exit_code == 0 and "Nothing was applied" in again.output
    checked = run(repo, "check")
    assert checked.exit_code == 0 and "check passed" in checked.output
    assert "No changes" in run(repo, "plan").output


def test_check_fails_when_the_repo_and_tenant_disagree(repo, fake):
    write_policy(repo, "no-pii")
    result = run(repo, "check")
    assert result.exit_code == 1
    assert "check failed" in result.output


def test_declining_the_prompt_changes_nothing(repo, fake):
    write_policy(repo, "no-pii")
    result = run(repo, "apply", input="n\n")
    assert result.exit_code == 1
    assert "Aborted" in result.output
    assert fake.policies == {}


def test_accepting_the_prompt_applies(repo, fake):
    write_policy(repo, "no-pii")
    result = run(repo, "apply", input="y\n")
    assert result.exit_code == 0
    assert len(fake.policies) == 1


def test_nothing_pending_means_no_prompt(repo, fake):
    write_policy(repo, "no-pii")
    run(repo, "apply", "--yes")
    result = run(repo, "apply")
    assert result.exit_code == 0
    assert "Confirm" not in result.output and "Apply these changes" not in result.output


def test_tenant_drift_is_skipped_until_overwrite_drift(repo, fake):
    write_policy(repo, "no-pii")
    run(repo, "apply", "--yes")
    (policy_id,) = fake.policies
    fake.policies[policy_id]["enforcementType"] = "BLOCK"

    checked = run(repo, "check")
    assert checked.exit_code == 1 and "tenant drift" in checked.output

    skipped = run(repo, "apply", "--yes")
    assert skipped.exit_code == 1
    assert "SKIPPED no-pii" in skipped.output and "--overwrite-drift" in skipped.output
    assert fake.policies[policy_id]["enforcementType"] == "BLOCK"

    forced = run(repo, "apply", "--yes", "--overwrite-drift")
    assert forced.exit_code == 0
    assert fake.policies[policy_id]["enforcementType"] == "MONITOR"
    assert run(repo, "check").exit_code == 0


def test_a_removed_file_needs_allow_delete(repo, fake):
    write_policy(repo, "no-pii")
    run(repo, "apply", "--yes")
    shutil.rmtree(repo / "policies" / "no-pii")

    skipped = run(repo, "apply", "--yes")
    assert skipped.exit_code == 1
    assert "--allow-delete" in skipped.output
    assert len(fake.policies) == 1

    done = run(repo, "apply", "--yes", "--allow-delete")
    assert done.exit_code == 0 and "1 deleted" in done.output
    assert fake.policies == {}
    assert snapshot(repo).managed() == {}


def test_unmanaged_policies_survive_every_flag(repo, fake):
    stranger = fake.add_policy(name="Created in the UI")
    write_policy(repo, "no-pii")
    result = run(repo, "apply", "--yes", "--allow-delete", "--overwrite-drift")
    assert result.exit_code == 0
    assert stranger["id"] in fake.policies
    assert snapshot(repo).by_id()[stranger["id"]].key is None


def test_scope_names_resolve_to_ids(repo, fake):
    write_policy(repo, "finance", name="Finance", scope=SCOPE)
    assert run(repo, "apply", "--yes").exit_code == 0
    (node,) = fake.policies.values()
    assert node["scope"]["agents"] == {"mode": "ONLY", "ids": [A1]}
    assert node["scope"]["tools"] == {"mode": "ALL_EXCEPT", "ids": ["t1"]}
    record = snapshot(repo).managed()["finance"]
    assert record.scope_names.agents == {A1: "Finance Assistant"}
    assert run(repo, "check").exit_code == 0


def test_an_unknown_agent_exits_2_and_writes_nothing(repo, fake):
    write_policy(repo, "ghost", scope={"agents": {"mode": "ONLY", "names": ["Ghost"]}})
    result = run(repo, "apply", "--yes")
    assert result.exit_code == 2
    assert "agent 'Ghost'" in result.output
    assert fake.policies == {} and not snapshot_path(repo, "dev").exists()


def test_an_invalid_policy_exits_2_before_any_api_call(repo, fake):
    path = write_policy(repo, "typo")
    path.write_text(path.read_text().replace("enforcement", "enforcment"))
    result = run(repo, "plan")
    assert result.exit_code == 2
    assert "enforcment" in result.output
    assert fake.calls == []


def test_ambiguous_adoption_exits_2(repo, fake):
    fake.add_policy()
    fake.add_policy()
    write_policy(repo, "no-pii")
    result = run(repo, "apply", "--yes")
    assert result.exit_code == 2
    assert "ambiguous" in result.output
    assert len(fake.policies) == 2


def test_an_existing_policy_is_adopted_by_name(repo, fake):
    fake.add_policy()
    write_policy(repo, "no-pii")
    result = run(repo, "apply", "--yes")
    assert result.exit_code == 0 and "1 adopted" in result.output
    assert len(fake.policies) == 1


def test_a_snapshot_for_another_tenant_exits_2_before_any_api_call(repo, fake):
    write_policy(repo, "no-pii")
    run(repo, "apply", "--yes")
    write_env(repo, tenant="other.my.rubrik.com")
    fake.calls.clear()
    result = run(repo, "plan")
    assert result.exit_code == 2
    assert "tenant" in result.output
    assert fake.calls == []


def test_a_hand_edited_snapshot_is_a_readable_error(repo, fake):
    write_policy(repo, "no-pii")
    run(repo, "apply", "--yes")
    path = snapshot_path(repo, "dev")
    path.write_text(path.read_text().replace("key: no-pii", "key: No_Pii"))
    result = run(repo, "plan")
    assert result.exit_code == 2
    assert "Traceback" not in result.output
    assert "key" in result.output
```

- [ ] **Step 5: Run them and confirm they fail**

Run: `python -m pytest tests/test_cli_commands.py -q`
Expected: FAIL (the `plan`, `check`, and `apply` commands do not exist yet).

- [ ] **Step 6: Replace the CLI with the full version**

```python file=src/racpolicy/cli.py
"""Command-line entry points: capture, plan, apply, check."""

import functools
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, ParamSpec, TypeVar

import typer

from racpolicy.apply import apply_plan
from racpolicy.client import GraphClient
from racpolicy.errors import ConfigError, PipelineError
from racpolicy.loader import load_environment, load_policies, snapshot_path
from racpolicy.models import DesiredPolicy, EnvironmentConfig
from racpolicy.normalize import canon_from_desired, live_from_api
from racpolicy.output import emit, pin_loggers, register_secret
from racpolicy.plan import Plan, build_plan
from racpolicy.render import render_plan
from racpolicy.report import render_result
from racpolicy.resolve import resolve
from racpolicy.snapshot import (
    Names,
    Snapshot,
    capture_names,
    load_snapshot,
    merge_capture,
    save_snapshot,
)

P = ParamSpec("P")
R = TypeVar("R")

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Manage Rubrik Agent Cloud policies as code.",
)

EnvOption = Annotated[str, typer.Option("--env", help="Environment name, e.g. dev.")]
RootOption = Annotated[Path, typer.Option("--root", help="Repo root.")]


@app.callback()
def main() -> None:
    """Manage Rubrik Agent Cloud custom policies as code."""


def guarded(command: Callable[P, R]) -> Callable[P, R]:
    """Turn every failure into exit 2 with a scrubbed message and no traceback."""

    @functools.wraps(command)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        pin_loggers()
        try:
            return command(*args, **kwargs)
        except (typer.Exit, typer.Abort):
            raise
        except PipelineError as error:
            for problem in error.problems:
                emit(f"error: {problem}", err=True)
        except Exception as error:  # noqa: BLE001 - last line of defence; the message is scrubbed
            emit(f"error: unexpected {type(error).__name__}: {error}", err=True)
        raise typer.Exit(2)

    return wrapper


def open_client(config: EnvironmentConfig) -> GraphClient:
    """Build a client from the credentials named in the environment file."""
    client_id = os.environ.get(config.client_id_env, "").strip()
    client_secret = os.environ.get(config.client_secret_env, "").strip()
    wanted = ((config.client_id_env, client_id), (config.client_secret_env, client_secret))
    missing = [name for name, value in wanted if not value]
    if missing:
        raise ConfigError(f"set the environment variable(s): {', '.join(missing)}")
    register_secret(client_secret)
    return GraphClient(config.tenant, client_id, client_secret)


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class Prepared:
    on_disk: Snapshot | None
    snapshot: Snapshot
    names: Names
    plan: Plan


def load_inputs(
    root: Path, env: str
) -> tuple[EnvironmentConfig, dict[str, DesiredPolicy], Path, Snapshot | None]:
    """Everything that can be checked without the network. Any problem exits 2 here."""
    config = load_environment(root, env)
    desired = load_policies(root)
    path = snapshot_path(root, env)
    return config, desired, path, load_snapshot(path, config.tenant)


def prepare(
    client: Any,
    config: EnvironmentConfig,
    desired: dict[str, DesiredPolicy],
    on_disk: Snapshot | None,
) -> Prepared:
    """Observe the tenant and build the plan."""
    live = [live_from_api(node) for node in client.list_policies()]
    resolved = resolve(client, desired)
    canon = {
        key: canon_from_desired(policy, resolved.scopes[key]) for key, policy in desired.items()
    }
    captured = capture_names(client, live)
    names = Names(
        agents={**captured.agents, **resolved.agent_names},
        tools={**captured.tools, **resolved.tool_names},
    )
    snapshot = merge_capture(on_disk, live, captured, config.tenant, now())
    return Prepared(on_disk, snapshot, names, build_plan(canon, live, snapshot))


@app.command("capture")
@guarded
def capture_command(env: EnvOption, root: RootOption = Path(".")) -> None:
    """Snapshot every policy in the tenant. Run once to bootstrap, and any time to refresh."""
    config = load_environment(root, env)
    path = snapshot_path(root, env)
    previous = load_snapshot(path, config.tenant)
    with open_client(config) as client:
        live = [live_from_api(node) for node in client.list_policies()]
        names = capture_names(client, live)
    snapshot = merge_capture(previous, live, names, config.tenant, now())
    save_snapshot(path, snapshot)
    managed = len(snapshot.managed())
    emit(f"captured {len(snapshot.policies)} policies ({managed} managed) to {path}")


@app.command("plan")
@guarded
def plan_command(env: EnvOption, root: RootOption = Path(".")) -> None:
    """Show what apply would do. Never writes anything."""
    config, desired, _, on_disk = load_inputs(root, env)
    with open_client(config) as client:
        prepared = prepare(client, config, desired, on_disk)
    emit(render_plan(prepared.plan, prepared.names.agents, prepared.names.tools))


@app.command("check")
@guarded
def check_command(env: EnvOption, root: RootOption = Path(".")) -> None:
    """Like plan, but exits 1 when the repo and the tenant disagree."""
    config, desired, _, on_disk = load_inputs(root, env)
    with open_client(config) as client:
        prepared = prepare(client, config, desired, on_disk)
    emit(render_plan(prepared.plan, prepared.names.agents, prepared.names.tools))
    if prepared.plan.has_changes():
        emit("check failed: the repo and the tenant disagree", err=True)
        raise typer.Exit(1)
    emit("check passed: the repo and the tenant agree")


@app.command("apply")
@guarded
def apply_command(
    env: EnvOption,
    root: RootOption = Path("."),
    yes: Annotated[bool, typer.Option("--yes", help="Do not ask for confirmation.")] = False,
    allow_delete: Annotated[
        bool,
        typer.Option("--allow-delete", help="Delete (archive) policies whose files were removed."),
    ] = False,
    overwrite_drift: Annotated[
        bool,
        typer.Option("--overwrite-drift", help="Overwrite changes made directly in the tenant."),
    ] = False,
) -> None:
    """Make the tenant match the repo. Skipped items keep the exit code at 1."""
    config, desired, path, on_disk = load_inputs(root, env)
    with open_client(config) as client:
        prepared = prepare(client, config, desired, on_disk)
        emit(render_plan(prepared.plan, prepared.names.agents, prepared.names.tools))
        if prepared.plan.pending() and not yes:
            typer.confirm("Apply these changes?", abort=True)
        result = apply_plan(
            client,
            prepared.plan,
            prepared.snapshot,
            prepared.on_disk,
            prepared.names,
            allow_delete=allow_delete,
            overwrite_drift=overwrite_drift,
            save=lambda snapshot: save_snapshot(path, snapshot),
            now=now,
        )
    emit(render_result(result))
    raise typer.Exit(result.exit_code)
```

- [ ] **Step 7: Run the tests and lint**

Run: `python -m pytest -q && ruff check src tests`
Expected: all pass, `All checks passed!`. Task 9's capture tests must still pass against the new `cli.py`.

- [ ] **Step 8: Commit**

```bash
git add src/racpolicy/report.py src/racpolicy/cli.py tests/test_report.py tests/test_cli_commands.py
git commit -m "Add the plan, check, and apply commands"
```

---

### Task 16: Opt-in integration test

**Files:**
- Create: `tests/test_integration.py`

**Interfaces:**
- Consumes: the CLI (Task 15), `open_client`, `load_environment`, `load_snapshot`, `snapshot_path`.
- Produces: one end-to-end test against the real dev tenant, skipped unless `RAC_INTEGRATION=1`, `RAC_DEV_TENANT`, `RAC_DEV_CLIENT_ID`, and `RAC_DEV_CLIENT_SECRET` are set. It creates a uniquely named INACTIVE, MONITOR policy, then removes it, so it never touches an existing policy. Delete archives with no documented restore, so every run uses a fresh name.

- [ ] **Step 1: Write the test**

```python file=tests/test_integration.py
import os
import shutil
import uuid

import pytest
import yaml
from typer.testing import CliRunner

from racpolicy.cli import app, open_client
from racpolicy.loader import load_environment, snapshot_path
from racpolicy.snapshot import load_snapshot
from tests.helpers import write_policy
from tests.integration_gate import enabled

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not enabled(os.environ),
        reason=(
            "set RAC_INTEGRATION=1 (exactly) and "
            "RAC_DEV_TENANT, RAC_DEV_CLIENT_ID, RAC_DEV_CLIENT_SECRET"
        ),
    ),
]


def test_create_drift_restore_delete(tmp_path):
    runner = CliRunner()
    name = f"racpolicy-it-{uuid.uuid4().hex[:8]}"
    environment = tmp_path / "environments" / "dev.yaml"
    environment.parent.mkdir(parents=True)
    environment.write_text(
        yaml.safe_dump(
            {
                "tenant": os.environ["RAC_DEV_TENANT"],
                "client_id_env": "RAC_DEV_CLIENT_ID",
                "client_secret_env": "RAC_DEV_CLIENT_SECRET",
            }
        )
    )
    write_policy(tmp_path, "it-policy", name=name)

    def cli(*args):
        return runner.invoke(app, [*args, "--env", "dev", "--root", str(tmp_path)])

    config = load_environment(tmp_path, "dev")
    with open_client(config) as client:
        if client.list_policies(names=[name]):
            pytest.fail(f"a policy named {name!r} already exists in the tenant; refusing to run")

    try:
        created = cli("apply", "--yes")
        assert created.exit_code == 0, created.output
        clean = cli("check")
        assert clean.exit_code == 0, clean.output

        config = load_environment(tmp_path, "dev")
        record = load_snapshot(snapshot_path(tmp_path, "dev"), config.tenant).managed()["it-policy"]
        with open_client(config) as client:
            client.update_policies([{"policyId": record.id, "severity": "LOW"}])

        drifted = cli("check")
        assert drifted.exit_code == 1, drifted.output
        assert "tenant drift" in drifted.output

        skipped = cli("apply", "--yes")
        assert skipped.exit_code == 1, skipped.output
        assert "--overwrite-drift" in skipped.output

        restored = cli("apply", "--yes", "--overwrite-drift")
        assert restored.exit_code == 0, restored.output
        settled = cli("check")
        assert settled.exit_code == 0, settled.output
    finally:
        shutil.rmtree(tmp_path / "policies" / "it-policy", ignore_errors=True)
        cleanup = cli("apply", "--yes", "--allow-delete")
        problems = []
        if cleanup.exit_code != 0:
            problems.append(f"cleanup apply exited {cleanup.exit_code}")
        try:
            with open_client(config) as client:
                leftovers = client.list_policies(names=[name], sources=["CUSTOM"])
            if leftovers:
                problems.append(f"{len(leftovers)} policy still listed after cleanup")
        except Exception as error:
            problems.append(f"the leftover lookup itself failed with {type(error).__name__}")
        if problems:
            pytest.fail(
                f"the throwaway policy {name!r} may still be live: {'; '.join(problems)}; "
                f"archive it by hand in the Rubrik UI.\ncleanup output:\n{cleanup.output}"
            )
```

The live-tenant test only runs when all four variables are deliberately set. The gate that decides that lives in its own small module, with a unit test that is not skipped, so the rule is pinned even when no tenant is available. Create both files:

```python file=tests/integration_gate.py
"""The one place that decides whether the live-tenant test may run."""

from collections.abc import Mapping

REQUIRED = ("RAC_DEV_TENANT", "RAC_DEV_CLIENT_ID", "RAC_DEV_CLIENT_SECRET")


def enabled(env: Mapping[str, str]) -> bool:
    """True only when RAC_INTEGRATION is exactly 1 and all three tenant variables hold a value."""
    if env.get("RAC_INTEGRATION") != "1":
        return False
    return all((env.get(name) or "").strip() for name in REQUIRED)
```

```python file=tests/test_integration_gate.py
from collections import UserDict

import pytest

from tests.integration_gate import REQUIRED, enabled


def full_env(**overrides):
    env = {
        "RAC_INTEGRATION": "1",
        "RAC_DEV_TENANT": "dev.example.invalid",
        "RAC_DEV_CLIENT_ID": "client-id",
        "RAC_DEV_CLIENT_SECRET": "client-secret",
    }
    env.update(overrides)
    return {key: value for key, value in env.items() if value is not None}


def test_valid_env_is_enabled():
    assert enabled(full_env()) is True


@pytest.mark.parametrize("value", [None, "", "0", "true", "yes", "01", " 1"])
def test_integration_flag_must_be_exactly_one(value):
    assert enabled(full_env(RAC_INTEGRATION=value)) is False


@pytest.mark.parametrize("name", REQUIRED)
@pytest.mark.parametrize("value", [None, "", "   "])
def test_each_required_variable_must_hold_a_value(name, value):
    assert enabled(full_env(**{name: value})) is False


def test_unrelated_variables_do_not_matter():
    assert enabled(full_env(PATH="/usr/bin", HOME="/home/x")) is True


def test_any_mapping_works():
    assert enabled(UserDict(full_env())) is True
    assert enabled({}) is False
```

- [ ] **Step 2: Confirm it is collected and skipped without credentials**

Run: `python -m pytest tests/test_integration.py -q -rs`
Expected: `1 skipped`, with the reason listing the four variables.

- [ ] **Step 3: Run it against the dev tenant (needs credentials)**

```bash
export RAC_INTEGRATION=1 RAC_DEV_TENANT=<dev tenant host>
export RAC_DEV_CLIENT_ID='client|...' RAC_DEV_CLIENT_SECRET='...'
python -m pytest tests/test_integration.py -q -s
```

Expected: `1 passed`. If it fails, the failure is real information: the fake tenant disagrees with the real API about a shape. Record what differed in `docs/api-findings.md`, fix `normalize.py` or `client.py` with a unit test that reproduces it, and rerun. A policy left behind by a failed run is named `racpolicy-it-...`; archive it by hand in the UI.

- [ ] **Step 4: Run lint and the whole suite, then commit**

Run: `python -m pytest -q && ruff check src tests scripts`
Expected: all pass (one skipped), `All checks passed!`

```bash
git add tests/test_integration.py tests/integration_gate.py tests/test_integration_gate.py
git commit -m "Add the opt-in integration test against the dev tenant"
```

---
### Task 17: GitHub Actions workflows and repo security files

**Files:**
- Create: `.github/workflows/plan.yml`, `.github/workflows/apply.yml`, `.github/workflows/apply-force.yml`, `.github/workflows/check.yml`
- Create: `.github/CODEOWNERS`, `.github/dependabot.yml`, `docs/security-setup.md`
- Test: `tests/test_workflows.py`

**Interfaces:**
- Consumes: the CLI (Task 15) and the lock file (Task 1).
- Produces: four workflows and the repo files the spec's section 12 requires. The test file is the executable form of the spec's workflow rules, so a later edit to a workflow that breaks one fails in CI.

**Design (spec section 12), as built here:**

| Workflow | Trigger | Environment | Credentials | Writes |
|---|---|---|---|---|
| `plan.yml` | `pull_request` | `dev-read` | read-only | no |
| `apply.yml` | `push` to `main` | `dev-apply` | write | yes, then commits the snapshot |
| `apply-force.yml` | `workflow_dispatch` (two boolean inputs) | `dev-force` | write | yes, then commits the snapshot |
| `check.yml` | `schedule` (nightly) and `workflow_dispatch` | `dev-read` | read-only | no |

The credential variable names are fixed by `environments/dev.yaml` (`RAC_DEV_CLIENT_ID`, `RAC_DEV_CLIENT_SECRET`). Each GitHub environment holds its own secrets under those names, so the read-only environment and the write environments differ only in which service account they hold.

**Pinned Action versions** (verified against the Actions repositories on 2026-12-01; tags are lightweight, so these are commit SHAs):

| Action | Version | Commit SHA |
|---|---|---|
| `actions/checkout` | v7.0.1 | `3d3c42e5aac5ba805825da76410c181273ba90b1` |
| `actions/setup-python` | v7.1.0 | `6d4fd22b20465ccc0f7354476588e8df7c9ca0e0` |

- [ ] **Step 1: Write the failing workflow tests**

`````python file=tests/test_workflows.py
"""Executable form of the spec's workflow rules (section 12). If a workflow edit breaks
one of these, the change weakens the pipeline's security and should be a deliberate act."""

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
NAMES = {path.name for path in WORKFLOWS}
USES = re.compile(r"^\s*-?\s*uses:\s*(\S+)", re.M)
PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")
WRITE_ENVIRONMENTS = {"dev-apply", "dev-force"}


def load(path):
    data = yaml.safe_load(path.read_text())
    data["triggers"] = data.pop(True, data.pop("on", None))  # YAML reads a bare `on` as True
    return data


def workflow(name):
    return load(ROOT / ".github" / "workflows" / name)


def jobs(path):
    return load(path)["jobs"].items()


def steps(path):
    return [step for _, job in jobs(path) for step in job["steps"]]


def commands(name):
    """Every shell command a workflow runs, with comments and YAML structure left out."""
    return "\n".join(step.get("run", "") for step in steps(ROOT / ".github" / "workflows" / name))


def test_the_four_workflows_exist():
    assert {"plan.yml", "apply.yml", "apply-force.yml", "check.yml"} == NAMES


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_every_action_is_pinned_to_a_full_commit_sha(path):
    refs = USES.findall(path.read_text())
    assert refs, "a workflow with no actions is suspicious"
    for ref in refs:
        assert PINNED.match(ref), f"{path.name}: {ref} is not pinned to a commit SHA"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_no_script_interpolates_event_data(path):
    for step in steps(path):
        script = step.get("run", "")
        assert "${{" not in script, f"{path.name}: expression inside a run step: {script!r}"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_permissions_default_to_read_only_and_never_widen_beyond_contents(path):
    data = load(path)
    assert data["permissions"] == {"contents": "read"}, "top-level permissions must be read-only"
    for name, job in data["jobs"].items():
        extra = set(job.get("permissions", {})) - {"contents"}
        assert not extra, f"{path.name}:{name} requests {extra}"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_checkout_does_not_persist_credentials_unless_the_job_pushes(path):
    data = load(path)
    for name, job in data["jobs"].items():
        pushes = job.get("permissions", {}).get("contents") == "write"
        for step in job["steps"]:
            if step.get("uses", "").startswith("actions/checkout"):
                persisted = step.get("with", {}).get("persist-credentials")
                assert persisted is pushes, f"{path.name}:{name} checkout persist-credentials"


def test_triggers_are_exactly_the_documented_ones():
    triggers = {path.name: set(load(path)["triggers"]) for path in WORKFLOWS}
    assert triggers == {
        "plan.yml": {"pull_request"},
        "apply.yml": {"push"},
        "apply-force.yml": {"workflow_dispatch"},
        "check.yml": {"schedule", "workflow_dispatch"},
    }


def test_no_workflow_uses_pull_request_target():
    assert "pull_request_target" not in "".join(p.read_text() for p in WORKFLOWS)


def test_only_the_apply_workflows_can_write_and_each_uses_its_own_environment():
    seen = {}
    for path in WORKFLOWS:
        for name, job in jobs(path):
            seen[(path.name, name)] = (job.get("environment"), job.get("permissions", {}))
    for (name, _), (environment, permissions) in seen.items():
        writes = name in ("apply.yml", "apply-force.yml")
        assert (environment in WRITE_ENVIRONMENTS) is writes, f"{name}: environment {environment}"
        assert (permissions.get("contents") == "write") is writes, f"{name}: permissions"
    assert {env for env, _ in seen.values()} == WRITE_ENVIRONMENTS | {"dev-read"}


def test_apply_runs_only_from_main_and_both_writers_share_one_concurrency_group():
    assert workflow("apply.yml")["triggers"]["push"]["branches"] == ["main"]
    writers = [workflow(name)["concurrency"] for name in ("apply.yml", "apply-force.yml")]
    assert len({item["group"] for item in writers}) == 1
    assert all(item["cancel-in-progress"] is False for item in writers)


def test_apply_force_inputs_are_booleans_only():
    inputs = workflow("apply-force.yml")["triggers"]["workflow_dispatch"]["inputs"]
    assert set(inputs) == {"allow_delete", "overwrite_drift"}
    assert all(item["type"] == "boolean" for item in inputs.values())
    assert all(item["default"] is False for item in inputs.values())


def test_the_merge_triggered_apply_never_passes_the_force_flags():
    script = commands("apply.yml")
    assert "racpolicy apply" in script and "--yes" in script
    assert "--allow-delete" not in script and "--overwrite-drift" not in script


def test_apply_force_builds_its_flags_only_from_the_two_booleans():
    script = commands("apply-force.yml")
    assert script.count("--allow-delete") == 1 and script.count("--overwrite-drift") == 1
    assert '"$ALLOW_DELETE" = "true"' in script and '"$OVERWRITE_DRIFT" = "true"' in script


def test_read_only_workflows_only_run_read_only_commands():
    for name in ("plan.yml", "check.yml"):
        script = commands(name)
        assert "racpolicy apply" not in script and "racpolicy capture" not in script
        assert "git push" not in script and "git commit" not in script


def test_dependencies_install_from_the_hash_locked_file_only():
    for path in WORKFLOWS:
        text = path.read_text()
        assert "--require-hashes" in text and "requirements.lock" in text
        assert not re.search(r"pip install (?!.*--require-hashes)", text)


def test_the_snapshot_commit_runs_even_when_apply_fails_and_adds_only_state():
    for name in ("apply.yml", "apply-force.yml"):
        for _, job in jobs(ROOT / ".github/workflows" / name):
            commit = [s for s in job["steps"] if "git push" in s.get("run", "")]
            assert len(commit) == 1
            assert commit[0]["if"] == "always()"
            script = commit[0]["run"]
            assert "git add state/" in script
            assert "git add ." not in script and "git add -A" not in script
            assert "[skip ci]" in script
            assert "pull --rebase" in script


def test_the_exit_code_of_apply_is_what_makes_the_job_red():
    for name in ("apply.yml", "apply-force.yml"):
        for _, job in jobs(ROOT / ".github/workflows" / name):
            order = [s.get("id") or s.get("name") for s in job["steps"]]
            apply_step = next(s for s in job["steps"] if "racpolicy apply" in s.get("run", ""))
            assert apply_step.get("id") == "apply"
            assert "continue-on-error" not in apply_step
            final = job["steps"][-1]
            assert "steps.apply.outcome" in final.get("if", "") or final.get("if") == "always()"
            assert order.index("apply") < len(order) - 1


def test_the_snapshot_commit_stages_only_state_and_never_everything():
    for name in ("apply.yml", "apply-force.yml"):
        for _, job in jobs(ROOT / ".github/workflows" / name):
            commit = [s for s in job["steps"] if "git push" in s.get("run", "")]
            script = commit[0]["run"]
            lines = [line.strip() for line in script.splitlines()]
            adds = [line for line in lines if line.startswith("git add")]
            assert adds == ["git add state/"], f"{name}: {adds}"
            for banned in ("commit -a", "commit --all", "add --all", "add -A", "add ."):
                assert banned not in script, f"{name}: {banned}"
            assert not re.search(r"git commit.* (-a|--all)\b", script), f"{name}: commit -a"
            assert "git stage" not in script and "git -C" not in script, name


def test_apply_push_trigger_has_only_a_branch_filter():
    assert set(workflow("apply.yml")["triggers"]["push"]) == {"branches"}


def test_plan_skips_pull_requests_from_forks():
    job = workflow("plan.yml")["jobs"]["plan"]
    assert job["if"] == "github.event.pull_request.head.repo.full_name == github.repository"


def test_plan_summary_indents_the_plan_instead_of_fencing_it():
    script = next(s["run"] for s in steps(ROOT / ".github/workflows/plan.yml")
                  if "GITHUB_STEP_SUMMARY" in s.get("run", ""))
    assert r"s/\r/\\r/g" in script and "s/^/    /" in script
    block = script[script.index("{"):script.index("GITHUB_STEP_SUMMARY")]
    writers = [line.strip() for line in block.splitlines() if "plan.txt" in line]
    assert len(writers) == 1 and writers[0].startswith("sed -e "), writers
    fences = [line for line in script.splitlines() if re.search(r"`{3,}", line)]
    assert not fences, f"plan text can close a fence: {fences}"


def test_codeowners_covers_the_security_relevant_paths():
    owners = (ROOT / ".github" / "CODEOWNERS").read_text()
    for path in ("/policies/", "/state/", "/environments/", "/src/", "/.github/"):
        assert re.search(rf"^{re.escape(path)}\s+@\S+", owners, re.M), f"no owner for {path}"


def test_dependabot_covers_actions_and_pip():
    data = yaml.safe_load((ROOT / ".github" / "dependabot.yml").read_text())
    assert {u["package-ecosystem"] for u in data["updates"]} == {"github-actions", "pip"}


def _checkouts(name):
    return [s for s in steps(ROOT / ".github/workflows" / name)
            if s.get("uses", "").startswith("actions/checkout")]


@pytest.mark.parametrize("name", ["apply.yml", "apply-force.yml"])
def test_writers_check_out_main_so_a_queued_run_sees_the_previous_snapshot(name):
    # The writers share one concurrency group, so the next run starts after the
    # previous run pushed its snapshot. Checking out the triggering commit instead
    # would plan from a stale snapshot and conflict on state/ during the rebase.
    checkouts = _checkouts(name)
    assert len(checkouts) == 1
    assert checkouts[0]["with"]["ref"] == "main"
    group = workflow(name)["concurrency"]
    assert group == {"group": "policy-writes-dev", "cancel-in-progress": False}


@pytest.mark.parametrize("name", ["plan.yml", "check.yml"])
def test_read_only_workflows_keep_the_default_checkout_ref(name):
    checkouts = _checkouts(name)
    assert len(checkouts) == 1
    assert "ref" not in checkouts[0].get("with", {})
    assert "concurrency" not in workflow(name)
`````

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_workflows.py -q`
Expected: FAIL. The first test fails because `.github/workflows` has no files yet.

- [ ] **Step 3: Write the read-only workflows**

`````yaml file=.github/workflows/plan.yml
name: plan

# Read-only. Runs the plan on pull requests so reviewers see what a merge would do.
# Pull requests from forks get no secrets, so this job does not run for them.
on:
  pull_request:

permissions:
  contents: read

jobs:
  plan:
    if: github.event.pull_request.head.repo.full_name == github.repository
    runs-on: ubuntu-latest
    environment: dev-read
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0
        with:
          python-version: "3.12"
      - name: Install locked dependencies
        run: python -m pip install --require-hashes -r requirements.lock
      - name: Plan
        env:
          PYTHONPATH: src
          RAC_DEV_CLIENT_ID: ${{ secrets.RAC_DEV_CLIENT_ID }}
          RAC_DEV_CLIENT_SECRET: ${{ secrets.RAC_DEV_CLIENT_SECRET }}
        run: |
          set -o pipefail
          python -m racpolicy plan --env dev | tee plan.txt
          {
            echo '### Policy plan'
            echo ''
            sed -e 's/\r/\\r/g' -e 's/^/    /' plan.txt
          } >> "$GITHUB_STEP_SUMMARY"
`````

```yaml file=.github/workflows/check.yml
name: check

# Read-only. Goes red when the tenant no longer matches the repo (drift).
on:
  schedule:
    - cron: "17 3 * * *"
  workflow_dispatch:

permissions:
  contents: read

jobs:
  check:
    runs-on: ubuntu-latest
    environment: dev-read
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0
        with:
          python-version: "3.12"
      - name: Install locked dependencies
        run: python -m pip install --require-hashes -r requirements.lock
      - name: Check
        env:
          PYTHONPATH: src
          RAC_DEV_CLIENT_ID: ${{ secrets.RAC_DEV_CLIENT_ID }}
          RAC_DEV_CLIENT_SECRET: ${{ secrets.RAC_DEV_CLIENT_SECRET }}
        run: python -m racpolicy check --env dev
```

- [ ] **Step 4: Write the two write workflows**

```yaml file=.github/workflows/apply.yml
name: apply

# Runs on every merge to main. It never passes --allow-delete or --overwrite-drift:
# a removed file or a tenant-side change is listed as skipped and the run goes red
# until someone resolves it (run apply-force, or change the repo to match).
on:
  push:
    branches: [main]

permissions:
  contents: read

concurrency:
  group: policy-writes-dev
  cancel-in-progress: false

jobs:
  apply:
    runs-on: ubuntu-latest
    environment: dev-apply
    permissions:
      contents: write
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          # main, not the triggering commit: the concurrency group queues writers, so
          # this run must start from the snapshot the previous run pushed.
          ref: main
          persist-credentials: true
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0
        with:
          python-version: "3.12"
      - name: Install locked dependencies
        run: python -m pip install --require-hashes -r requirements.lock
      - name: Apply
        id: apply
        env:
          PYTHONPATH: src
          RAC_DEV_CLIENT_ID: ${{ secrets.RAC_DEV_CLIENT_ID }}
          RAC_DEV_CLIENT_SECRET: ${{ secrets.RAC_DEV_CLIENT_SECRET }}
        run: python -m racpolicy apply --env dev --yes
      - name: Commit the snapshot
        if: always()
        run: |
          git config user.name "racpolicy-bot"
          git config user.email "racpolicy-bot@users.noreply.github.com"
          git add state/
          if git diff --cached --quiet; then
            echo "snapshot unchanged"
          else
            git commit -m "Update policy snapshot [skip ci]"
            git pull --rebase origin main
            git push origin HEAD:main
          fi
```

```yaml file=.github/workflows/apply-force.yml
name: apply-force

# Manual. The only way to delete policies or overwrite tenant-side changes.
# Inputs are booleans, so nothing the operator types can reach a script.
on:
  workflow_dispatch:
    inputs:
      allow_delete:
        description: "Delete (archive) policies whose files were removed"
        type: boolean
        default: false
      overwrite_drift:
        description: "Overwrite changes made directly in the tenant"
        type: boolean
        default: false

permissions:
  contents: read

concurrency:
  group: policy-writes-dev
  cancel-in-progress: false

jobs:
  apply-force:
    runs-on: ubuntu-latest
    environment: dev-force
    permissions:
      contents: write
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          # main, not the triggering commit: the concurrency group queues writers, so
          # this run must start from the snapshot the previous run pushed.
          ref: main
          persist-credentials: true
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0
        with:
          python-version: "3.12"
      - name: Install locked dependencies
        run: python -m pip install --require-hashes -r requirements.lock
      - name: Apply
        id: apply
        env:
          PYTHONPATH: src
          RAC_DEV_CLIENT_ID: ${{ secrets.RAC_DEV_CLIENT_ID }}
          RAC_DEV_CLIENT_SECRET: ${{ secrets.RAC_DEV_CLIENT_SECRET }}
          ALLOW_DELETE: ${{ inputs.allow_delete }}
          OVERWRITE_DRIFT: ${{ inputs.overwrite_drift }}
        run: |
          flags=""
          if [ "$ALLOW_DELETE" = "true" ]; then flags="$flags --allow-delete"; fi
          if [ "$OVERWRITE_DRIFT" = "true" ]; then flags="$flags --overwrite-drift"; fi
          # flags holds only the two literals above, so word splitting is intended
          # shellcheck disable=SC2086
          python -m racpolicy apply --env dev --yes $flags
      - name: Commit the snapshot
        if: always()
        run: |
          git config user.name "racpolicy-bot"
          git config user.email "racpolicy-bot@users.noreply.github.com"
          git add state/
          if git diff --cached --quiet; then
            echo "snapshot unchanged"
          else
            git commit -m "Update policy snapshot [skip ci]"
            git pull --rebase origin main
            git push origin HEAD:main
          fi
```

- [ ] **Step 5: Write CODEOWNERS and dependabot**

```text file=.github/CODEOWNERS
# Replace @OWNER/policy-reviewers with the real review group before the first real
# policy lands. Pair this with branch protection that requires code-owner review
# (docs/security-setup.md). With no valid owner here, the rule below protects nothing.
/policies/      @OWNER/policy-reviewers
/state/         @OWNER/policy-reviewers
/environments/  @OWNER/policy-reviewers
/src/           @OWNER/policy-reviewers
/.github/       @OWNER/policy-reviewers
```

```yaml file=.github/dependabot.yml
version: 2
updates:
  - package-ecosystem: github-actions
    directory: /
    schedule:
      interval: weekly
  - package-ecosystem: pip
    directory: /
    schedule:
      interval: weekly
```

- [ ] **Step 6: Run the workflow tests, then the whole suite and lint**

Run: `python -m pytest tests/test_workflows.py -q`
Expected: all pass. A failure here means a workflow broke one of the spec's security rules; fix the workflow, not the test.

Run: `python -m pytest -q && ruff check src tests scripts`
Expected: all pass (one skipped), `All checks passed!`

- [ ] **Step 7: Lint the workflows with actionlint (if available)**

Run: `actionlint .github/workflows/*.yml`
Expected: no output. If `actionlint` is not installed (`brew install actionlint`), skip this step and say so in the commit message, because the tests above check the security properties but not workflow syntax.

- [ ] **Step 8: Write the security setup guide**

```markdown file=docs/security-setup.md
# Security setup

The workflows assume the GitHub settings below. They are written from the spec
(section 12) and from general knowledge of how GitHub behaves; **check each against
GitHub's current documentation for your organisation before relying on it**, and
record anything that differs in `docs/api-findings.md`. None of these settings has been
configured or tested for this repository, and GitHub's behaviour for each is not verified.

## Environments

Create three environments in the repository settings.

| Environment | Used by | Secrets | Deployment branches | Reviewers |
|---|---|---|---|---|
| `dev-read` | `plan.yml`, `check.yml` | `RAC_DEV_CLIENT_ID`, `RAC_DEV_CLIENT_SECRET` for a **read-only** service account | any (main only if the account can write; see below) | none |
| `dev-apply` | `apply.yml` | the same two names, for the **write** service account | `main` only | none |
| `dev-force` | `apply-force.yml` | the same two names, for the write service account | `main` only | at least one required reviewer |

For `dev-force`, also turn on **Prevent self-review** for its required reviewers.
Without it, the person who dispatches apply-force with `allow_delete` can approve their
own run, which archives policies and dismisses their alerts with no second person. The
spec requires an approving reviewer for `dev-force`, and that means someone other than
the person who started the run.

Why: a pull request can edit a workflow or `src/`, and `plan.yml` runs that edited code
with `dev-read`'s secrets. The write secrets are only released to runs of `main`, so a
branch with an edited workflow cannot read them.

Store `RAC_DEV_CLIENT_ID`, `RAC_DEV_CLIENT_SECRET` and any App key only as environment
secrets, never as repository or organisation secrets; repository and organisation secrets
are readable from any branch and bypass the environment rules.

If the tenant can issue a read-only service account (`docs/api-findings.md` item 9), put
it in `dev-read`. Even then, assume that any contributor who can push a branch or open a
same-repo pull request can read every policy in the tenant, because their edited code
runs with `dev-read`'s secrets. Treat the plan summary as untrusted for any pull request
that changes `src/` or `.github/`.

If the tenant cannot issue a read-only service account, `dev-read` must not hold a
credential that can write while it allows any branch. The control is restricting
`dev-read`'s deployment branches to `main`; changing `plan.yml`'s trigger alone protects
nothing, because a branch can put a `pull_request` trigger back. So restrict the
deployment branches to `main`, and also change `plan.yml`'s trigger to
`workflow_dispatch` so the plan does not run on pull requests at all (this requires
updating `test_triggers_are_exactly_the_documented_ones` in `tests/test_workflows.py`),
and accept that `check.yml` then also runs only from
`main`. Otherwise anyone who can push a branch could run either workflow from that branch
with edited code and obtain a credential that can write.

Switching `plan.yml` to `workflow_dispatch` also means removing the job's
`if: github.event.pull_request.head.repo.full_name == github.repository`. That
condition reads pull request data, which a manual run does not have, so the job would
always be skipped. Update `test_plan_skips_pull_requests_from_forks` in
`tests/test_workflows.py` in the same change.

Use separate service accounts for dev and prod, and give each only the permissions
listed in `docs/permissions.md`.

## Pull requests from forks

Keep **Send secrets to workflows from fork pull requests** turned off (repository
settings, Actions). That setting is what withholds `dev-read`'s secrets from a fork's
pull request. The fork check in `plan.yml` only skips the job early; it does not stop a
fork's edited workflow from asking for secrets. The spec relies on fork pull requests
getting no secrets.

## Branch protection on `main`

- Require a pull request before merging.
- Require approval from a code owner, and from someone other than the last person to push.
- Do not allow administrators to bypass.

`apply.yml` and `apply-force.yml` commit `state/` straight to `main`. The push is
authenticated by the workflow's `GITHUB_TOKEN`, which GitHub shows as
`github-actions[bot]`. `racpolicy-bot` is only the commit author name the workflow sets;
it is not an account and cannot be added to a bypass list.

Do not put the workflow's `GITHUB_TOKEN` (`github-actions[bot]`) on `main`'s bypass list:
any workflow on any branch can ask for a write token, so that would let anyone who can
push a branch write to `main` without review.

Instead, push the snapshot with a GitHub App token whose App is on `main`'s bypass list.
This has not been verified against GitHub's current documentation, so check it and record
the result in `docs/api-findings.md`. The conditions:

- Store the App's private key only as a secret of the `dev-apply` and `dev-force`
  environments, which allow `main` only, and never as a repository or organisation
  secret; otherwise any branch could read it and push to `main`.
- Install the App only on this repository, with repository contents write and no other
  permission.
- Keep `[skip ci]` in the snapshot commit message, because pushes made with an App token
  can trigger workflows.
- Mint the App token only in the commit step, after apply has finished, and give it to
  that step's push alone. Do not route it through `actions/checkout` with
  `persist-credentials`, which would leave a token that can bypass `main`'s protection in
  `.git/config` while apply runs code that handles untrusted input (rule text from the
  repo and responses from the tenant).
- Limit who can manage the App (organisation owners and App managers). Anyone who can
  manage the App can generate a new private key, and that key can push to `main`.

This needs code changes, not only settings: an App-token step pinned to a full commit SHA
in both apply workflows, the checkout and push steps changed to use that token instead of
`GITHUB_TOKEN`, and `tests/test_workflows.py` updated to match (its checkout and
commit-step tests). **None of this is built yet.**

Until it is built and verified, every push the apply workflows make to a protected `main`
is rejected and the job goes red. No run can record the snapshot, so a later run does not
fix it either:

- Each policy the pipeline updates keeps its old baseline in the committed snapshot.
- The next edit to that policy then reads as "both changed" and is skipped, and the run
  goes red again.
- Clearing that with apply-force and `--overwrite-drift` every time would teach operators
  to overwrite drift routinely. That defeats the drift gate, because a change made
  directly in the tenant would no longer be caught.

So do not rely on the apply workflows on a protected `main` until the App-token change is
built and you have verified, against GitHub's current documentation and a test
repository, that its push is accepted. The snapshot is only correct again after the first
push that succeeds.

Do not keep the snapshot on a branch that anyone who can push branches can write to. The
snapshot decides which tenant policy each file manages and what counts as drift, so
rewriting it can make apply overwrite a policy without `--overwrite-drift`.

## Code owners

`.github/CODEOWNERS` assigns every security-relevant path to `@OWNER/policy-reviewers`.
Replace that placeholder with a real group, then require code-owner review in branch
protection. Without both, nobody is required to read a plan before it is applied.

## Repository settings

- Turn on secret scanning and push protection.
- Set the default workflow permissions to read-only.
- Never add a workflow that uses `pull_request_target` to check out and run pull request code.

## Dependencies

`requirements.lock` is generated and hash-pinned. Regenerate it only deliberately:

    uv pip compile pyproject.toml --universal --generate-hashes --python-version 3.11 -o requirements.lock

Review the diff of a regenerated lock file like any other code change. Dependabot proposes
updates to the pinned Actions and to the lock file.
```

- [ ] **Step 9: Commit**

```bash
git add .github docs/security-setup.md tests/test_workflows.py
git commit -m "Add the GitHub Actions workflows, code owners, and security setup guide"
```

---

### Task 18: Template, samples, README, and docs

**Files:**
- Create: `templates/policy.yaml`, `policies/example-no-pii-in-prompts/policy.yaml`, `policies/example-no-card-numbers/policy.yaml`, `environments/dev.yaml`, `README.md`, `docs/walkthrough.md`, `docs/permissions.md`, `docs/adopting-existing-policies.md`
- Test: `tests/test_docs.py`

**Interfaces:**
- Consumes: the whole tool.
- Produces: the starter template, two sample policies (both `INACTIVE` and `MONITOR`), an example environment file, and the documentation that makes the repo usable as a reference. `tests/test_docs.py` keeps them honest: the template and samples must load with the real loader, must be INACTIVE and MONITOR, and the docs must not contain placeholders or real-looking secrets.

- [ ] **Step 1: Write the failing tests**

````python file=tests/test_docs.py
import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from racpolicy.cli import app
from racpolicy.loader import load_environment, load_policies
from racpolicy.models import DesiredPolicy, Enforcement, Status
from racpolicy.yamlio import POLICY_MAX_BYTES, read_mapping

ROOT = Path(__file__).resolve().parent.parent
DOCS = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]
PLACEHOLDER = re.compile(r"\b(TBD|TODO|FIXME|XXX)\b")


def test_the_template_is_a_valid_policy_that_is_inactive_and_monitor_only():
    data = read_mapping(ROOT / "templates" / "policy.yaml", POLICY_MAX_BYTES)
    policy = DesiredPolicy.model_validate(data)
    assert policy.status is Status.INACTIVE
    assert policy.enforcement is Enforcement.MONITOR


def test_the_samples_load_and_are_all_inactive_and_monitor_only():
    policies = load_policies(ROOT)
    assert len(policies) >= 2
    for key, policy in policies.items():
        assert policy.status is Status.INACTIVE, key
        assert policy.enforcement is Enforcement.MONITOR, key


def test_the_example_environment_holds_no_secret_values():
    # No check on the hostname: the README tells operators to put their real tenant here.
    config = load_environment(ROOT, "dev")
    assert config.client_id_env.isupper() and config.client_secret_env.isupper()


@pytest.mark.parametrize("path", DOCS, ids=lambda p: str(p.relative_to(ROOT)))
def test_docs_have_no_placeholders(path):
    assert not PLACEHOLDER.search(path.read_text()), f"{path.name} has a placeholder marker"


def test_docs_do_not_contain_credentials():
    pattern = re.compile(r"client\|[0-9a-f-]{16,}|client_secret\s*[:=]\s*['\"]?[A-Za-z0-9]{20,}")
    for path in DOCS:
        assert not pattern.search(path.read_text()), f"{path.name} looks like it holds a credential"


def test_the_readme_covers_the_four_commands_and_both_safety_flags():
    text = (ROOT / "README.md").read_text()
    for needle in ("capture", "plan", "apply", "check", "--allow-delete", "--overwrite-drift"):
        assert needle in text


def test_the_readme_is_complete_and_its_code_fences_are_balanced():
    text = (ROOT / "README.md").read_text()
    assert text.count("```") % 2 == 0, "an unclosed code fence usually means a truncated file"
    assert "## Quickstart" in text and "## Maintenance" in text
    assert text.rstrip().endswith("(https://developer.rubrik.com/Rubrik-Security-Cloud-API/API-Reference/).")


def test_the_docs_say_the_sample_is_dev_only_and_import_is_not_built():
    text = (ROOT / "README.md").read_text() + (ROOT / "docs" / "walkthrough.md").read_text()
    assert "dev tenant" in text.lower() or "non-production" in text.lower()
    adopting = (ROOT / "docs" / "adopting-existing-policies.md").read_text()
    assert "import" in adopting.lower() and "not built" in adopting.lower()


COMMANDS = {"capture", "plan", "apply", "check"}
FLAGS = {"--env", "--root", "--yes", "--allow-delete", "--overwrite-drift"}
INVOCATION = re.compile(r"python -m racpolicy\s+(\S+)(.*)")


def command_lines():
    for path in (ROOT / "README.md", ROOT / "docs" / "walkthrough.md"):
        for line in path.read_text().splitlines():
            if "python -m racpolicy" in line:
                yield path.name, line.strip().removeprefix("$ ").replace("`", "")


def test_the_quickstart_sets_pythonpath_before_the_first_command():
    text = (ROOT / "README.md").read_text()
    block = re.search(r"```bash\n(.*?)```", text, re.DOTALL)
    assert block, "the README has no bash block"
    assert "export PYTHONPATH=src" in block.group(1).splitlines()
    lines = text.splitlines()
    export_at = lines.index("export PYTHONPATH=src")
    first_command = next(i for i, line in enumerate(lines) if "python -m racpolicy" in line)
    assert export_at < first_command


def test_documented_commands_and_flags_exist():
    found = list(command_lines())
    assert found
    for name, line in found:
        match = INVOCATION.search(line)
        assert match, f"{name}: cannot parse {line!r}"
        assert match.group(1) in COMMANDS, f"{name}: unknown command in {line!r}"
        for flag in re.findall(r"--[a-z][a-z-]*", match.group(2)):
            assert flag in FLAGS, f"{name}: unknown flag {flag} in {line!r}"


def test_every_documented_command_is_in_the_cli_help():
    result = CliRunner().invoke(app, ["--help"])
    assert result.exit_code == 0
    for command in COMMANDS:
        assert command in result.output


def _security_guide():
    return " ".join((ROOT / "docs" / "security-setup.md").read_text().split())


def test_the_security_guide_does_not_promise_recovery_before_the_app_token_exists():
    text = _security_guide()
    assert "recovers on the next successful run" not in text
    assert "every push" in text and "rejected" in text
    assert "do not rely on the apply workflows" in text


def test_the_security_guide_names_the_settings_the_spec_controls_depend_on():
    text = _security_guide()
    assert "Prevent self-review" in text
    assert "Send secrets to workflows from fork pull requests" in text
    assert "GITHUB_TOKEN" in text and "bypass" in text
    assert "not verified" in text or "unverified" in text


def test_the_security_guide_covers_switching_plan_and_minting_the_app_token():
    text = _security_guide()
    assert "test_plan_skips_pull_requests_from_forks" in text
    assert "commit step" in text and "persist-credentials" in text
    assert "manage the App" in text
````

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_docs.py -q`
Expected: FAIL (the template, samples, and docs do not exist yet).

- [ ] **Step 3: Write the template, the samples, and the environment file**

```yaml file=templates/policy.yaml
# Copy this folder to policies/<key>/policy.yaml. The folder name is the policy's key:
# lowercase letters, digits, and hyphens. It never changes, even if you rename the policy.
#
# This starter is INACTIVE and MONITOR on purpose. Deploy it, look at the alerts it raises,
# then change status and enforcement in a reviewed pull request.
kind: custom
name: "Replace with a short, unique policy name"
description: "One sentence on what this policy is for."
status: INACTIVE
enforcement: MONITOR
severity: HIGH
# Where alerts are raised, and where BLOCK or ASK acts. Both are required.
# Values: PROMPT, AGENT_RESPONSE, TOOL_CALL, TOOL_RESPONSE
monitored_surfaces: [PROMPT, AGENT_RESPONSE]
enforced_surfaces: [PROMPT, AGENT_RESPONSE]
rule:
  instructions: "Describe, in plain language, what should be flagged."
# Omit scope to cover every agent and tool. Names must match a discovered agent or tool exactly
# (case is ignored). A name that matches nothing, or two things, stops the run.
# scope:
#   agents:
#     mode: ONLY            # or ALL_EXCEPT
#     names: ["Finance Assistant"]
#   tools:
#     mode: ALL_EXCEPT
#     names: ["web_search"]
metadata:                   # stays in this repo; never sent to Rubrik
  owner: your-team
  tags: []
```

```yaml file=policies/example-no-pii-in-prompts/policy.yaml
kind: custom
name: "Example: No PII in prompts"
description: "Flags prompts that contain personal data."
status: INACTIVE
enforcement: MONITOR
severity: HIGH
monitored_surfaces: [PROMPT]
enforced_surfaces: [PROMPT]
rule:
  instructions: "Flag any prompt that contains personal data, such as a full name together with an email address, a home address, or a government ID number."
  safe: "A first name on its own, or a company name."
  violates: "A full name together with a phone number or a home address."
metadata:
  owner: example-team
  tags: [example, pii]
```

```yaml file=policies/example-no-card-numbers/policy.yaml
kind: custom
name: "Example: No card numbers in responses"
description: "Flags agent responses that contain a payment card number."
status: INACTIVE
enforcement: MONITOR
severity: HIGH
monitored_surfaces: [AGENT_RESPONSE]
enforced_surfaces: [AGENT_RESPONSE]
rule:
  instructions: "Flag any response that contains a full payment card number."
  safe: "The last four digits of a card."
  violates: "A full 16 digit card number."
# To cover one agent only, uncomment and use the exact name of a discovered agent:
# scope:
#   agents:
#     mode: ONLY
#     names: ["Finance Assistant"]
metadata:
  owner: example-team
  tags: [example, pci]
```

```yaml file=environments/dev.yaml
# Which tenant to talk to, and which environment variables hold the credentials.
# Never put a credential value in this file.
tenant: example.my.rubrik.com
client_id_env: RAC_DEV_CLIENT_ID
client_secret_env: RAC_DEV_CLIENT_SECRET
```

- [ ] **Step 4: Write the README**

````markdown file=README.md
# Rubrik Agent Cloud policies as code

Manage Rubrik Agent Cloud **custom policies** from a Git repository through the public
Graph API. A policy is a YAML file. A pull request shows exactly what a change does, CI
deploys it when it merges, and a scheduled check goes red when the tenant stops matching
the repo.

This is a working pipeline and a reference you can copy. It is built and tested against a
**dev tenant**. Read [docs/security-setup.md](docs/security-setup.md) before pointing it at
anything else.

## What it does

| Command | What it does | Writes? |
|---|---|---|
| `capture` | Records every policy in the tenant, built-ins included, in `state/<env>.snapshot.yaml`. | snapshot only |
| `plan` | Shows what `apply` would do, with weakenings and rule edits called out. | no |
| `apply` | Makes the tenant match the repo. | tenant and snapshot |
| `check` | Like `plan`, but exits 1 when the repo and the tenant disagree. | no |

Only **custom** policies are deployed. Built-in policies appear in the snapshot and are
never changed. Policies you created in the Rubrik UI are listed as *unmanaged* and are
never modified or deleted.

## Safe by default

- A new policy starts **inactive and monitor-only**. Turning it on or making it block is a
  one-line change in a reviewed pull request.
- Every plan flags `WEAKENING` (a policy turned off, enforcement lowered, scope narrowed, a
  delete), `RULE CHANGED` (any edit to rule text, shown in full), and `ESCALATION`
  (a policy turned on or made to block).
- A change someone made directly in the tenant is never overwritten silently. `apply`
  skips it and exits 1 until you pass `--overwrite-drift`.
- A removed policy file does not delete anything until you pass `--allow-delete`.
  Deleting archives the policy and dismisses its alerts, and the API reference documents no
  way to restore it.

## Quickstart (dev tenant)

You need Python 3.11 or later, a dev tenant with Agent Cloud, and a service account for it.

```bash
uv venv --python 3.12 .venv && source .venv/bin/activate
uv pip install --require-hashes -r requirements-dev.lock
export PYTHONPATH=src
export RAC_DEV_CLIENT_ID='client|...'
export RAC_DEV_CLIENT_SECRET='...'
```

The lock files install the dependencies but not the project itself, so run the commands
below from the repo root with `PYTHONPATH=src` set, which is also what the workflows do.

1. Put your tenant hostname in `environments/dev.yaml`.
2. Record what is already there: `python -m racpolicy capture --env dev`.
3. Copy `templates/policy.yaml` to `policies/my-first-policy/policy.yaml` and edit it.
4. See the plan: `python -m racpolicy plan --env dev`.
5. Deploy it: `python -m racpolicy apply --env dev`.
6. Confirm it: `python -m racpolicy check --env dev` prints `check passed`.

[docs/walkthrough.md](docs/walkthrough.md) shows the output of each step, including what
drift looks like.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success. |
| 1 | `check` found differences, an item in `apply` failed, or `apply` skipped something (a delete without `--allow-delete`, or drift without `--overwrite-drift`). |
| 2 | Invalid files, an invalid `--env`, a name that does not resolve, an unknown category, a snapshot for a different tenant, or an authentication error. |

## Layout

```
policies/<key>/policy.yaml   one hand-written file per custom policy; the folder name is the key
environments/<env>.yaml      tenant hostname and the names of the credential variables
state/<env>.snapshot.yaml    generated; never edit by hand
templates/policy.yaml        a starter that is inactive and monitor-only
```

## More

- [docs/walkthrough.md](docs/walkthrough.md): the whole flow with real output.
- [docs/adopting-existing-policies.md](docs/adopting-existing-policies.md): bring a policy you already have under management.
- [docs/permissions.md](docs/permissions.md): what the service account needs.
- [docs/security-setup.md](docs/security-setup.md): GitHub settings the workflows rely on.
- [docs/superpowers/specs/2026-11-30-rac-policy-pipeline-design.md](docs/superpowers/specs/2026-11-30-rac-policy-pipeline-design.md): the design.

## Maintenance

The Graph client is hand-written, so an API change shows up as a failed run, not a compile
error. Watch the changelog and deprecations pages in the
[API reference](https://developer.rubrik.com/Rubrik-Security-Cloud-API/API-Reference/).
````

- [ ] **Step 5: Write the walkthrough, adoption guide, and permissions page**

Capture real output for the walkthrough from the tool, not from memory. After the quickstart works against the dev tenant, run these and paste what they print, scrubbing hostnames and IDs the same way as the fixture:

```bash
python -m racpolicy plan --env dev
python -m racpolicy apply --env dev --yes
python -m racpolicy check --env dev
```

Then make a change in the Rubrik UI to the policy you just deployed and capture the drift output:

```bash
python -m racpolicy check --env dev
python -m racpolicy apply --env dev --yes
python -m racpolicy apply --env dev --yes --overwrite-drift
```

```markdown file=docs/walkthrough.md
# Walkthrough

This follows one policy from a file to the tenant and back through drift. It runs against a
**non-production dev tenant**. The output below is abridged, illustrative output from the
planner and renderer for a policy named `Example: No PII in prompts`. It was produced against
the in-memory test double the test suite uses, not a real tenant. Long lines are shortened
and end in `...` where they are cut, and every cut that drops whole lines is marked with a
line containing only `...`. The repo owner replaces these blocks with real output from their
own dev tenant.

## 1. Plan

`plan` reads the files, reads the tenant, and prints what `apply` would do. It writes nothing.

    $ python -m racpolicy plan --env dev
    Plan: 1 to create

    RULE CHANGED: read the rule text (- removed, + added)
      example-no-pii-in-prompts rule.instructions
          + Flag any prompt that contains personal data, such as a full name together with ...
    ...

    CREATE example-no-pii-in-prompts
      status: INACTIVE
      enforcement: MONITOR
      severity: HIGH
      monitored_surfaces: [PROMPT]
      enforced_surfaces: [PROMPT]
      categories: []
      scope.agents: all
      scope.tools: all

A new policy always prints its rule text, so a reviewer reads what it will flag.

## 2. Apply

    $ python -m racpolicy apply --env dev --yes
    ...
    Applied: 1 created

The snapshot now records the policy's ID and a **baseline**: the policy as it was when you
applied it. Commit the snapshot if your workflow does not do that for you.

## 3. Check

    $ python -m racpolicy check --env dev
    No changes.

    check passed: the repo and the tenant agree

## 4. Drift

Someone turns the policy on and sets it to block in the Rubrik UI. The next check goes red:

    $ python -m racpolicy check --env dev
    Plan: 1 to update

    WEAKENING: applying this would lower protection in the tenant
      WEAKENING example-no-pii-in-prompts enforcement: enforcement lowered: BLOCK -> MONITOR
      WEAKENING example-no-pii-in-prompts status: turned off: ACTIVE -> INACTIVE

    UPDATE example-no-pii-in-prompts  [tenant drift]
      status: ACTIVE -> INACTIVE
      enforcement: BLOCK -> MONITOR
      changed in the tenant since last applied:
          status: INACTIVE -> ACTIVE
          enforcement: MONITOR -> BLOCK
      needs --overwrite-drift

    check failed: the repo and the tenant disagree

The flags describe what applying the file would do to the tenant. Here the repo says
inactive and monitor, the tenant says active and block, so applying would weaken it.

A normal `apply` refuses to do that:

    $ python -m racpolicy apply --env dev --yes
    ...
    Nothing was applied.
    SKIPPED example-no-pii-in-prompts (UPDATE): needs --overwrite-drift
    ...

It exits 1, and the merge-triggered CI run stays red. There are two ways to resolve it:

- **The tenant is right.** Copy the change into `policy.yaml` (set `status: ACTIVE` and
  `enforcement: BLOCK`), review it, and merge. The repo and the tenant now agree, and the
  next `apply` refreshes the baseline.
- **The repo is right.** Run `apply --overwrite-drift` (the `apply-force` workflow has a
  checkbox for it). The tenant is set back to what the file says.

## 5. Editing a rule

Any change to rule text prints the removed and added lines, so an edit that hollows a rule
out is visible in the pull request:

    ...
    RULE CHANGED: read the rule text (- removed, + added)
      example-no-pii-in-prompts rule.instructions
          - Flag any prompt that contains personal data, such as ...
          + Flag nothing.
    ...

## 6. Removing a policy

Delete the folder under `policies/` and merge. `apply` lists the delete and skips it:

    ...
    SKIPPED example-no-pii-in-prompts (DELETE): needs --allow-delete
    ...

Run `apply --allow-delete` (or the `apply-force` workflow with that box ticked) to go ahead.
Deleting archives the policy and dismisses its open alerts.
```

```markdown file=docs/adopting-existing-policies.md
# Adopting policies you already have

`capture` records every policy in the tenant, including custom policies someone created in
the Rubrik UI. They show up as **unmanaged**: the repo never modifies or deletes them.

## Bring one under management

An `import` command that writes the `policy.yaml` for you is **not built yet**. Until it
exists, adopt a policy by hand:

1. Run `capture` and note the policy's name exactly as the tenant shows it.
2. Create `policies/<key>/policy.yaml` from `templates/policy.yaml`. Set `name` to that exact
   name (case is ignored), and copy its status, enforcement, severity, surfaces, scope, and
   rule text into the file.
3. Run `plan`. The policy appears as `ADOPT`. If your file differs from the tenant in any
   setting, the plan lists each difference and says `needs --overwrite-drift`, because the
   pipeline has never seen those settings. If you copied everything correctly there are no
   differences and adoption writes nothing to the tenant.
4. Run `apply`. The snapshot now records the key and a baseline, and the policy is managed.

## What can go wrong

- Two custom policies with the same name: adoption stops with exit 2 and lists both IDs.
  Rename one in the Rubrik UI.
- A built-in policy with the same name: adoption stops with exit 2. Built-ins cannot be
  adopted or deployed. Choose a different name.
- If you lose the snapshot, managed policies look unmanaged and nothing is deleted. The next
  `apply` re-adopts them by name, and any whose settings differ from their file need
  `--overwrite-drift`.
```

```markdown file=docs/permissions.md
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
```

- [ ] **Step 6: Run the tests, then the whole suite and lint**

Run: `python -m pytest tests/test_docs.py -q`
Expected: all pass.

Run: `python -m pytest -q && ruff check src tests scripts`
Expected: all pass (one skipped), `All checks passed!`

- [ ] **Step 7: Finish `docs/permissions.md` and `docs/walkthrough.md` from the dev tenant**

Open `docs/api-findings.md` (written in Task 10). Replace the sentence in `docs/permissions.md` that tells the reader to "fill in the table" with the actual role names and the exact error text you recorded. In `docs/walkthrough.md`, replace each `...` and each abridged line with the real output you captured in Step 5. Run `python -m pytest tests/test_docs.py -q` again.

- [ ] **Step 8: Commit**

```bash
git add templates policies environments README.md docs tests/test_docs.py
git commit -m "Add the template, sample policies, README, and docs"
```

---

## Plan Self-Review Notes

Spec coverage, section by section:

| Spec section | Task |
|---|---|
| 5 Desired-state file | 3, 4 |
| 6 Snapshot | 9 |
| 7 Graph API usage | 6, 7, 8 |
| 8 Commands | 9, 15 |
| 9 Planning, flags, drift | 11, 12, 13 |
| 10 Apply | 14 |
| 11 Configuration | 3, 4, 9 |
| 12 CI and GitHub settings | 17 |
| 13 Testing | every task; integration in 16 |
| 14 Open items | 10 (items 1 to 8, 10 where the tenant answers), 17 (items 9 and 10 need a runner) |
| 15 Deliverables | 18 |

Deferred on purpose (threat model P1, recorded in `docs/threat-model.md` section 9): circuit breaker (S6), token revocation (S7), resolved-name authorization display (S8), commit-only-`state/` check (S9, partly covered by `git add state/` and the workflow test), alert on a red check (S11), and the S3 identity check, which the repo owner declined.
