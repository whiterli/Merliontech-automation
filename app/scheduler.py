import logging

from apscheduler.schedulers.background import BackgroundScheduler

from app.config import get_settings
from app.database import SessionLocal
from app.services.collection import collect_configured_sources
from app.services.offers import match_all

logger = logging.getLogger(__name__)
_scheduler: BackgroundScheduler | None = None


def _matching_job() -> None:
    db = SessionLocal()
    try:
        result = match_all(db)
        db.commit()
        logger.info(
            "плановое сопоставление: проверено %s, слито %s, на проверке %s",
            result["checked"],
            len(result["merged"]),
            len(result["pending"]),
        )
    except Exception:
        db.rollback()
        logger.exception("плановое сопоставление завершилось ошибкой")
    finally:
        db.close()


def _collection_job() -> None:
    try:
        runs = collect_configured_sources()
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
    )
    if settings.collection_sources:
        scheduler.add_job(
            _collection_job,
            trigger="interval",
            minutes=settings.collection_interval_minutes,
            id="collect-product-urls",
            replace_existing=True,
        )
    scheduler.start()
    _scheduler = scheduler
    logger.info("планировщик запущен, интервал %s мин", settings.scheduler_interval_minutes)


def shutdown_scheduler() -> None:
    global _scheduler
    if _scheduler is None:
        return
    _scheduler.shutdown(wait=False)
    _scheduler = None
