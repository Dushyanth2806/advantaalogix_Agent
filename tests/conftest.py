import pytest

from advantaalogix_agent.core.settings import Settings, reset_settings_cache
from advantaalogix_agent.models.base import create_all, make_engine, make_session_factory


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Tests never read the developer's real .env or environment."""
    import os
    for key in list(os.environ):
        if key.split("_")[0] in {"AGENT", "ALLOWED", "APPROVER", "TEST", "APPROVAL", "AUTO", "CUSTOMER",
                                  "RATE", "REMINDER", "THREAD", "DEFAULT", "REQUIRE", "POLL", "DATABASE",
                                  "DATA", "LOG", "ANTHROPIC", "GMAIL"}:
            monkeypatch.delenv(key, raising=False)
    reset_settings_cache()
    yield
    reset_settings_cache()


@pytest.fixture
def make_settings():
    def _make(**kw) -> Settings:
        kw.setdefault("verification_scope", "case")           # the older whole-shipment re-check; "email" has its own tests
        kw.setdefault("run_all_modules", False)                # the single-request routing has its own tests; run-all has its own
        kw.setdefault("verification_reply_style", "full")      # the long report; the short summary has its own tests
        return Settings(_env_file=None, **kw)
    return _make


@pytest.fixture
def session():
    engine = make_engine("sqlite:///:memory:")
    create_all(engine)
    s = make_session_factory(engine)()
    yield s
    s.close()


@pytest.fixture(autouse=True)
def _fresh_web_lookup_memory():
    """The web lookup reuses a recent answer for the same goods (kept in memory); every test starts with none."""
    from advantaalogix_agent.services import web_research
    web_research._RECENT.clear()
    yield
