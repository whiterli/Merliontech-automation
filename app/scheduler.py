import logging
from datetime import datetime, timezone

from apscheduler.schedulers.background import BackgroundScheduler

from app.config import get_settings
from app.database import SessionLocal
from app.services.collection_run import CollectionInProgressError, collection_guard, run_configured_collection, run_full_cycle
from app.services.offers import match_all

logger = logging.getLogger(__name__)
_scheduler: BackgroundScheduler | None = None

# Задачи не накапливаются и не запускаются параллельно сами с собой:
# повторный запуск одной задачи блокируется на уровне планировщика,
# а полный цикл дополнительно защищён блокировкой в collection_run.
JOB_KWARGS = {"max_instances": 1, "coalesce": True, "misfire_grace_time": 300}


def _matching_job() -> None:
    try:
        with collection_guard(trigger="scheduled_matching"), SessionLocal() as db, db.begin():
            result = match_all(db)
        logger.info(
            "плановое сопоставление: проверено %s, слито %s, на проверке %s",
            result["checked"],
            len(result["merged"]),
            len(result["pending"]),
        )
    except CollectionInProgressError:
        logger.info("плановое сопоставление пропущено: сбор уже выполняется")
    except Exception:
        logger.exception("плановое сопоставление завершилось ошибкой")


def _collection_job() -> None:
    try:
        runs = run_configured_collection(trigger="scheduled_urls")
    except CollectionInProgressError:
        logger.info("плановый сбор по URL пропущен: сбор уже выполняется")
        return
    except Exception:
        logger.exception("плановый сбор карточек завершился ошибкой")
        return
    for run in runs:
        logger.info(
            "плановый сбор: источник=%s статус=%s проверено=%s найдено=%s ошибок=%s",
            run.source,
            run.status,
            run.checked_count,
            run.found_count,
            run.error_count,
        )


def _catalog_collection_job() -> None:
    """Плановый полный цикл: сбор каталога → сопоставление."""
    try:
        run_full_cycle(trigger="scheduled")
    except CollectionInProgressError:
        logger.info("плановый полный цикл пропущен: сбор уже выполняется")
    except Exception:
        logger.exception("плановый полный цикл сбора завершился ошибкой")


def scheduler_jobs() -> list[dict]:
    """Снимок задач планировщика для API статуса."""
    if _scheduler is None:
        return []
    return [
        {
            "id": job.id,
            "next_run_at": job.next_run_time,
        }
        for job in _scheduler.get_jobs()
    ]


def start_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        return
    settings = get_settings()
    scheduler = BackgroundScheduler()
    scheduler.add_job(
        _matching_job,
        trigger="interval",
        minutes=settings.scheduler_interval_minutes,
        id="match-products",
        replace_existing=True,
        **JOB_KWARGS,
    )
    scheduler.add_job(
        _catalog_collection_job,
        trigger="interval",
        minutes=settings.collection_parsers_interval_minutes,
        id="collect-catalog-full-cycle",
        replace_existing=True,
        **JOB_KWARGS,
    )
    if settings.collection_run_on_startup:
        scheduler.add_job(
            _catalog_collection_job,
            trigger="date",
            run_date=datetime.now(timezone.utc),
            id="collect-catalog-on-startup",
            **JOB_KWARGS,
        )
    if settings.collection_sources:
        scheduler.add_job(
            _collection_job,
            trigger="interval",
            minutes=settings.collection_interval_minutes,
            id="collect-product-urls",
            replace_existing=True,
            **JOB_KWARGS,
        )
    scheduler.start()
    _scheduler = scheduler
    logger.info(
        "планировщик запущен: сопоставление каждые %s мин, полный цикл сбора каждые %s мин",
        settings.scheduler_interval_minutes,
        settings.collection_parsers_interval_minutes,
    )


def shutdown_scheduler() -> None:
    global _scheduler
    if _scheduler is None:
        return
    # Корректное завершение: ждём окончания выполняющихся задач.
    _scheduler.shutdown(wait=True)
    _scheduler = None
    logger.info("планировщик остановлен")
