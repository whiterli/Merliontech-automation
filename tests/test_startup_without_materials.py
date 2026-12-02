import importlib
import sys
from types import SimpleNamespace

from app import bootstrap


def test_registry_imports_without_playwright(monkeypatch):
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    monkeypatch.delitem(sys.modules, "app.parsers.catalog_retail", raising=False)
    monkeypatch.delitem(sys.modules, "app.parsers.registry", raising=False)
    registry = importlib.import_module("app.parsers.registry")
    assert registry.working_parsers is not None


def test_init_database_survives_missing_case_catalog(monkeypatch):
    class FakeSession:
        committed = False

        def commit(self):
            self.committed = True

        def rollback(self):
            raise AssertionError("откат не ожидается")

        def close(self):
            pass

    session = FakeSession()

    def missing_catalog(_db):
        raise FileNotFoundError("app/data/case_catalog.csv")

    monkeypatch.setattr(bootstrap, "get_settings", lambda: SimpleNamespace(seed_on_startup=True, legacy_demo_catalog=False))
    monkeypatch.setattr(bootstrap, "ensure_schema", lambda: None)
    monkeypatch.setattr(bootstrap, "seed_reference", lambda _db: None)
    monkeypatch.setattr(bootstrap, "seed_case_catalog", missing_catalog)
    monkeypatch.setattr(bootstrap, "SessionLocal", lambda: session)
    bootstrap.init_database()
    assert session.committed
