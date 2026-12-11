import pytest

from racpolicy.output import clear_secrets


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    """Keep the secret registry and the CI environment from leaking between tests."""
    clear_secrets()
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    yield
    clear_secrets()
