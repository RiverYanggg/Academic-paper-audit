import pytest


@pytest.fixture(autouse=True)
def no_real_web_search(monkeypatch):
    """Tests never call a real AI engine. A test of the default removes the variable itself."""
    monkeypatch.setenv("PREFLIGHT_WEB_SEARCH", "0")
