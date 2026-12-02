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
