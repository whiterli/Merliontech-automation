"""Создание схемы и демонстрационное наполнение."""

import logging

from app.config import get_settings
from app.database import SessionLocal, ensure_schema
from app.logging_config import setup_logging
from app.services.case_catalog import InvalidCaseCatalog, seed_case_catalog
from app.services.crud import seed_reference
from app.services.seed import seed_citilink, seed_competitors

logger = logging.getLogger(__name__)


def init_database() -> None:
    settings = get_settings()
    ensure_schema()
    db = SessionLocal()
    try:
        seed_reference(db)
        if settings.seed_on_startup:
            if settings.legacy_demo_catalog:
                seed_citilink(db)
                seed_competitors(db)
            else:
                try:
                    seed_case_catalog(db)
                except (FileNotFoundError, InvalidCaseCatalog) as exc:
                    # Каталог кейса не хранится в git. API должен стартовать и показать причину.
                    logger.warning("каталог кейса не загружен: %s", exc)
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("не удалось подготовить базу")
        raise
    finally:
        db.close()


def main() -> None:
    setup_logging(get_settings().log_level)
    init_database()
    logger.info("база готова")


if __name__ == "__main__":
    main()
