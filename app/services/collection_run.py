"""Полный цикл сбора: список товаров → сбор по источникам → нормализация →
сохранение и история (внутри upsert_offer) → сопоставление → дашборд читает БД.

Модуль — единая точка запуска для планировщика и ручного запуска через API.
Блокировка не допускает одновременных конфликтующих запусков одного и того же
сбора независимо от того, кто его инициировал.
"""

import logging
import threading
from collections.abc import Callable
from datetime import datetime

from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import utcnow
from app.services.collection import collect_prices
from app.services.offers import match_all

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_current: dict | None = None


class CollectionInProgressError(RuntimeError):
    """Сбор уже выполняется — повторный запуск заблокирован."""


def current_run() -> dict | None:
    """Снимок текущего запуска или None, если сбор не выполняется."""
    return dict(_current) if _current is not None else None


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
    global _current
    if not _lock.acquire(blocking=False):
        raise CollectionInProgressError("сбор уже выполняется")
    started = utcnow()
    _current = {"started_at": started, "trigger": trigger, "sources": sources}
    logger.info("запуск полного цикла сбора: инициатор=%s, источники=%s", trigger, sources or "все")
    try:
        db = session_factory()
        try:
            report = collect_prices(db, sources=sources)
        finally:
            db.close()
        for source in report["sources"]:
            logger.info(
                "сбор: источник=%s статус=%s найдено=%s/%s ошибок=%s",
                source["store"],
                source["status"],
                source["products_found"],
                source["products_requested"],
                len(source["errors"]),
            )
        db = session_factory()
        try:
            matching = match_all(db)
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("сопоставление после сбора завершилось ошибкой")
            matching = None
        finally:
            db.close()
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
    finally:
        _current = None
        _lock.release()
        logger.info("полный цикл сбора завершён: инициатор=%s", trigger)
