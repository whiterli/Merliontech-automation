"""Тестовые товары Ситилинка. Повторный запуск не дублирует записи."""

import json
import logging
from datetime import timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import PriceHistory, utcnow
from app.services.offers import upsert_offer

logger = logging.getLogger(__name__)
SEED_PATH = Path(__file__).resolve().parents[1] / "data" / "citilink_products.json"


def load_citilink_payloads() -> list[dict]:
    raw = json.loads(SEED_PATH.read_text(encoding="utf-8"))
    payloads = []
    for item in raw:
        payload = dict(item)
        payload["store"] = "Ситилинк"
        payloads.append(payload)
    return payloads


def seed_citilink(db: Session) -> int:
    from app.models import Product

    existing = db.scalar(select(func.count()).select_from(Product)) or 0
    if existing:
        return 0
    created = 0
    now = utcnow()
    for payload in load_citilink_payloads():
        result = upsert_offer(db, payload)
        history = list(
            db.scalars(select(PriceHistory).where(PriceHistory.offer_id == result.offer_id)).all()
        )
        current = next(item for item in history)
        old_price = payload.get("old_price")
        if old_price and current.old_price is not None:
            older = PriceHistory(
                offer_id=result.offer_id,
                price=current.old_price,
                old_price=None,
                recorded_at=now - timedelta(days=14),
            )
            middle_price = (current.price + current.old_price) / 2
            middle = PriceHistory(
                offer_id=result.offer_id,
                price=middle_price,
                old_price=current.old_price,
                recorded_at=now - timedelta(days=7),
            )
            db.add(older)
            db.add(middle)
        created += 1
    logger.info("загружены тестовые товары Ситилинка: %s", created)
    return created
