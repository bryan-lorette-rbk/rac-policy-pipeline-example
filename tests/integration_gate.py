"""The one place that decides whether the live-tenant test may run."""

from collections.abc import Mapping

REQUIRED = ("RAC_DEV_TENANT", "RAC_DEV_CLIENT_ID", "RAC_DEV_CLIENT_SECRET")


def enabled(env: Mapping[str, str]) -> bool:
    """True only when RAC_INTEGRATION is exactly 1 and all three tenant variables hold a value."""
    if env.get("RAC_INTEGRATION") != "1":
        return False
    return all((env.get(name) or "").strip() for name in REQUIRED)
