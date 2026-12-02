"""Полный цикл сбора: список товаров → сбор по источникам → нормализация →
сохранение и история (внутри upsert_offer) → сопоставление → дашборд читает БД.

Модуль — единая точка запуска для планировщика и ручного запуска через API.
Блокировка не допускает одновременных конфликтующих запусков одного и того же
сбора независимо от того, кто его инициировал.
"""

import logging
import threading
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

from filelock import FileLock, Timeout
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import utcnow
from app.services.collection import collect_configured_sources, collect_prices
from app.services.offers import match_all

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_current: dict | None = None
_ADVISORY_LOCK_KEY = 731580841791511


class CollectionInProgressError(RuntimeError):
    """Сбор уже выполняется — повторный запуск заблокирован."""


def current_run() -> dict | None:
    """Снимок текущего запуска или None, если сбор не выполняется."""
    return dict(_current) if _current is not None else None


@contextmanager
def _database_lock(session_factory: Callable[[], Session]):
    with session_factory() as db:
        engine = db.get_bind()
    if engine.dialect.name == "postgresql":
        # Transaction-scoped lock on an independent connection covers per-source commits.
        with engine.begin() as connection:
            acquired = connection.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": _ADVISORY_LOCK_KEY})
            if not acquired:
                raise CollectionInProgressError("сбор уже выполняется")
            yield
    elif engine.dialect.name == "sqlite" and engine.url.database not in {None, "", ":memory:"}:
        database_path = Path(str(engine.url.database)).resolve()
        lock_path = database_path.with_suffix(database_path.suffix + ".collection.lock")
        try:
            with FileLock(lock_path, timeout=0).acquire():
                yield
        except Timeout as exc:
            raise CollectionInProgressError("сбор уже выполняется") from exc
    else:
        yield


@contextmanager
def collection_guard(*, trigger: str, sources: list[str] | None = None,
                     session_factory: Callable[[], Session] = SessionLocal):
    global _current
    if not _lock.acquire(blocking=False):
        raise CollectionInProgressError("сбор уже выполняется")
    try:
        with _database_lock(session_factory):
            started = utcnow()
            _current = {"started_at": started, "trigger": trigger, "sources": sources}
            yield started
    finally:
        _current = None
        _lock.release()


def run_configured_collection(*, trigger: str) -> list:
    with collection_guard(trigger=trigger):
        return collect_configured_sources()


def run_full_cycle(
    *,
    sources: list[str] | None = None,
    trigger: str = "manual",
    session_factory: Callable[[], Session] = SessionLocal,
) -> dict:
    """Запускает сбор и последующее сопоставление.

    Шаг «Список товаров» — каталог Ситилинка (catalog_queries в collect_prices).
    Шаги «Нормализация», «Сохранение», «История» выполняются в upsert_offer
    для каждой найденной карточки. Ошибка одного источника не останавливает
    остальные (изоляция в collect_prices). После сбора — сопоставление.
    Дашборд обновляется автоматически, т.к. читает актуальную БД.
    """
    with collection_guard(trigger=trigger, sources=sources, session_factory=session_factory) as started:
        logger.info("запуск полного цикла сбора: инициатор=%s, источники=%s", trigger, sources or "все")
        with session_factory() as db:
            report = collect_prices(db, sources=sources)
        for source in report["sources"]:
            logger.info(
                "сбор: источник=%s статус=%s найдено=%s/%s ошибок=%s",
                source["store"],
                source["status"],
                source["products_found"],
                source["products_requested"],
                len(source["errors"]),
            )
        try:
            with session_factory() as db, db.begin():
                matching = match_all(db)
        except Exception:
            logger.exception("сопоставление после сбора завершилось ошибкой")
            matching = None
        if matching is not None:
            logger.info(
                "сопоставление после сбора: проверено %s, слито %s, на проверке %s",
                matching["checked"],
                len(matching["merged"]),
                len(matching["pending"]),
            )
        return {
            "started_at": started,
            "finished_at": utcnow(),
            "trigger": trigger,
            "collection": report,
            "matching": matching,
        }
