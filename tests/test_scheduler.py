"""Планировщик и полный цикл сбора: блокировка, порядок шагов, изоляция источников."""

import threading

import pytest
from sqlalchemy import select

from app.database import SessionLocal
from app.models import CollectionLog
from app.parsers.base import Listing
from app.services import collection as collection_module
from app.services import collection_run
from app.services.collection import collect_prices
from app.services.collection_run import CollectionInProgressError, current_run, run_full_cycle


class _Parser:
    def __init__(self, key, store_name, listings=None, exc=None):
        self.key = key
        self.store_name = store_name
        self._listings = listings or []
        self._exc = exc

    def search(self, query):
        if self._exc is not None:
            raise self._exc
        return self._listings


def _listing(store):
    return Listing(
        product_name="Ноутбук ASUS Vivobook Go 15 E1504TA-BQ403",
        article="E1504TA-BQ403",
        current_price="34990",
        product_url="https://shop.example/item/1",
        store=store,
    )


def test_failing_source_does_not_stop_other_sources(client, monkeypatch):
    """Один источник упал с непредвиденной ошибкой — второй всё равно собран."""
    parsers = [
        _Parser("broken", "Сломанный магазин", exc=RuntimeError("непредвиденный сбой")),
        _Parser("working", "Рабочий магазин", listings=[_listing("Рабочий магазин")]),
    ]
    monkeypatch.setattr(collection_module, "working_parsers", lambda fetcher: parsers)
    db = SessionLocal()
    try:
        report = collect_prices(db, fetcher=object())
    finally:
        db.close()
    by_key = {source["key"]: source for source in report["sources"]}
    assert by_key["broken"]["status"] == "failed"
    assert "внутренняя ошибка" in by_key["broken"]["limitation"]
    # Второй источник отработал полностью: все 14 товаров запрошены, ошибок нет.
    assert by_key["working"]["status"] in {"success", "partial"}
    assert by_key["working"]["products_requested"] == 14
    assert by_key["working"]["errors"] == []
    # Оба запуска записаны в журнал.
    db = SessionLocal()
    try:
        sources = db.scalars(select(CollectionLog.source).where(CollectionLog.source.in_(["Сломанный магазин", "Рабочий магазин"]))).all()
        assert set(sources) == {"Сломанный магазин", "Рабочий магазин"}
    finally:
        db.close()


def test_full_cycle_runs_matching_after_collection(client, monkeypatch):
    """Порядок полного цикла: сбор → сопоставление."""
    steps = []
    report = {"sources": [{"store": "Магазин", "status": "success", "products_found": 1, "products_requested": 1, "errors": []}]}
    monkeypatch.setattr(collection_run, "collect_prices", lambda db, sources=None: steps.append("collect") or report)
    monkeypatch.setattr(
        collection_run,
        "match_all",
        lambda db: steps.append("match") or {"checked": 0, "merged": [], "pending": []},
    )
    result = run_full_cycle(trigger="test")
    assert steps == ["collect", "match"]
    assert result["collection"] is report
    assert result["matching"] == {"checked": 0, "merged": [], "pending": []}
    assert result["trigger"] == "test"
    # После завершения блокировка свободна и текущего запуска нет.
    assert current_run() is None


def test_full_cycle_blocks_concurrent_run(client, monkeypatch):
    """Повторный запуск во время выполнения отклоняется."""
    entered = threading.Event()
    release = threading.Event()

    def slow_collect(db, sources=None):
        entered.set()
        assert release.wait(timeout=10)
        return {"sources": []}

    monkeypatch.setattr(collection_run, "collect_prices", slow_collect)
    monkeypatch.setattr(collection_run, "match_all", lambda db: {"checked": 0, "merged": [], "pending": []})
    errors = []

    def worker():
        try:
            run_full_cycle(trigger="scheduled")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    thread = threading.Thread(target=worker)
    thread.start()
    try:
        assert entered.wait(timeout=10)
        current = current_run()
        assert current is not None and current["trigger"] == "scheduled"
        with pytest.raises(CollectionInProgressError):
            run_full_cycle(trigger="manual")
    finally:
        release.set()
        thread.join(timeout=10)
    assert not errors
    assert current_run() is None


def test_manual_run_conflict_returns_409(client, monkeypatch):
    from app.api import routes

    def busy(**kwargs):
        raise CollectionInProgressError("сбор уже выполняется")

    monkeypatch.setattr(routes, "run_full_cycle", busy)
    response = client.post("/api/collection/run")
    assert response.status_code == 409
    assert response.json()["detail"] == "сбор уже выполняется"


def test_manual_run_uses_full_cycle(client, monkeypatch):
    from app.api import routes

    calls = []
    report = {"sources": []}

    def fake_cycle(sources=None, trigger="manual", **kwargs):
        calls.append((sources, trigger))
        return {"collection": report, "matching": None}

    monkeypatch.setattr(routes, "run_full_cycle", fake_cycle)
    response = client.post("/api/collection/run?sources=eldorado, compday")
    assert response.status_code == 200
    assert response.json() == {"sources": []}
    assert calls == [(["eldorado", "compday"], "manual")]


def test_collection_status_endpoint(client):
    response = client.get("/api/collection/status")
    assert response.status_code == 200
    data = response.json()
    assert data["running"] is False
    assert data["current"] is None
    assert data["scheduler_enabled"] is False  # SCHEDULER_ENABLED=false в conftest
    assert data["parsers_interval_minutes"] >= 1
    assert data["jobs"] == []
    assert data["last_run"] is None


def test_scheduler_starts_and_stops_gracefully(monkeypatch):
    from app import scheduler as scheduler_module

    monkeypatch.setattr(scheduler_module, "_scheduler", None)
    scheduler_module.start_scheduler()
    try:
        jobs = scheduler_module.scheduler_jobs()
        ids = {job["id"] for job in jobs}
        assert "collect-catalog-full-cycle" in ids
        assert "match-products" in ids
        assert all(job["next_run_at"] is not None for job in jobs)
    finally:
        scheduler_module.shutdown_scheduler()
    assert scheduler_module.scheduler_jobs() == []
def test_database_guard_blocks_a_second_process_even_with_an_independent_engine(client):
    import subprocess
    import sys

    code = """
from app.services.collection_run import CollectionInProgressError, collection_guard
try:
    with collection_guard(trigger='another_process'):
        raise SystemExit(4)
except CollectionInProgressError:
    pass
"""
    with collection_run.collection_guard(trigger="test"):
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, result.stderr

    with collection_run.collection_guard(trigger="after_release"):
        assert current_run()["trigger"] == "after_release"
