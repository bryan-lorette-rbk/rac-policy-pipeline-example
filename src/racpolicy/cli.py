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
