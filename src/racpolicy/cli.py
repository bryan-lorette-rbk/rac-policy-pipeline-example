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
