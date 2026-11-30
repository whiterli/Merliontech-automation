"""Демонстрационные товары Ситилинка. Повторный запуск не дублирует записи.

Цены, старые цены и тексты акций выдуманы. В базе они помечены is_demo = true
и не являются рыночными данными.
"""

import json
import logging
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import CollectionLog, CompetitorOffer, PriceHistory, Product, utcnow
from app.services.crud import mark_prices_demonstrative
from app.services.normalization import normalize_store_key
from app.services.offers import _resolve_discount, upsert_offer

logger = logging.getLogger(__name__)
SEED_PATH = Path(__file__).resolve().parents[1] / "data" / "citilink_products.json"


DEMO_PROMO_TEXT = (
    "Демонстрационная акция для проверки журнала цен. "
    "Это не реальное предложение магазина и не рыночная цена."
)


def load_citilink_payloads() -> list[dict]:
    raw = json.loads(SEED_PATH.read_text(encoding="utf-8"))
    payloads = []
    for item in raw:
        payload = dict(item)
        payload["store"] = "Ситилинк"
        payload["product_url"] = f"https://example.invalid/citilink/{item['article']}"
        payload["stock_quantity"] = 12 if item.get("availability", True) else 0
        if item.get("promotion"):
            payload["promotion_description"] = DEMO_PROMO_TEXT
        payloads.append(payload)
    return payloads


COMPETITORS = (
    ("Wildberries", 0.97, "Скидка кошелька", True),
    ("Ozon", 1.02, "Скидка", True),
    ("Яндекс Маркет", 1.04, "Промокод", True),
    ("DNS", 0.99, None, True),
    ("М.Видео", 1.01, "Бонусы", True),
    ("ОнлайнТрейд", 0.96, "Цена дня", False),
)


def _shop_price(base: int, factor: float) -> int:
    return int(round(base * factor / 10.0) * 10)


def load_competitor_payloads() -> list[dict]:
    payloads = []
    for index, item in enumerate(load_citilink_payloads()):
        base = int(item["current_price"])
        old = int(item["old_price"]) if item.get("old_price") else base
        for offset, (store, factor, promotion, in_stock) in enumerate(COMPETITORS):
            current = _shop_price(base, factor)
            # Один товар на магазин снимаем с витрины, чтобы на панели было разное наличие.
            available = in_stock and not (offset == 3 and index % 5 == 0)
            if store == "ОнлайнТрейд":
                available = index % 2 == 0
            slug = normalize_store_key(store)
            payloads.append(
                {
                    "product_name": item["product_name"],
                    "brand": item["brand"],
                    "model": item["model"],
                    "article": item["article"],
                    "category": item["category"],
                    "description": item.get("description"),
                    "store": store,
                    "current_price": current,
                    "old_price": max(old, current),
                    "availability": available,
                    "stock_quantity": 4 + index if available else 0,
                    "promotion": promotion if available else None,
                    "promotion_description": DEMO_PROMO_TEXT if promotion and available else None,
                    "product_url": f"https://example.invalid/{slug}/{item['article']}",
                    "specifications": item["specifications"],
                }
            )
    return payloads


def _add_past_prices(db: Session, offer: CompetitorOffer) -> None:
    if offer.old_price is None:
        return
    now = utcnow()
    current = Decimal(str(offer.current_price))
    old = Decimal(str(offer.old_price))
    middle = ((current + old) / 2).quantize(Decimal("0.01"))
    db.add(
        PriceHistory(
            offer_id=offer.id,
            price=old,
            old_price=None,
            discount_percent=None,
            availability_status=offer.availability_status,
            is_demo=True,
            recorded_at=now - timedelta(days=14),
        )
    )
    db.add(
        PriceHistory(
            offer_id=offer.id,
            price=middle,
            old_price=old,
            discount_percent=_resolve_discount(middle, old, None),
            availability_status=offer.availability_status,
            is_demo=True,
            recorded_at=now - timedelta(days=7),
        )
    )


def _mark_demonstration(db: Session, product_id: int, offer_id: int) -> None:
    product = db.get(Product, product_id)
    if product is not None:
        product.is_demo = True
    offer = db.get(CompetitorOffer, offer_id)
    if offer is None:
        return
    offer.is_demo = True
    if offer.competitor_product is not None:
        offer.competitor_product.is_demo = True
    points = db.scalars(select(PriceHistory).where(PriceHistory.offer_id == offer.id)).all()
    for point in points:
        point.is_demo = True


def _write_collection_log(db: Session, store_id: int, *, found: int, started) -> None:
    db.add(
        CollectionLog(
            store_id=store_id,
            started_at=started,
            finished_at=utcnow(),
            status="success",
            products_found=found,
            products_updated=0,
            errors_count=0,
            is_demo=True,
        )
    )


def seed_citilink(db: Session) -> int:
    existing = db.scalar(select(func.count()).select_from(Product)) or 0
    if existing:
        return 0
    started = utcnow()
    created = 0
    store_id = None
    for payload in load_citilink_payloads():
        result = upsert_offer(db, payload)
        offer = db.get(CompetitorOffer, result.offer_id)
        if offer is not None and payload.get("old_price") and offer.old_price is not None:
            _add_past_prices(db, offer)
        _mark_demonstration(db, result.product_id, result.offer_id)
        store_id = result.store_id
        created += 1
    if store_id is not None and created:
        _write_collection_log(db, store_id, found=created, started=started)
        mark_prices_demonstrative(db)
    logger.info("загружены демонстрационные товары Ситилинка: %s", created)
    return created


def seed_competitors(db: Session) -> int:
    started = utcnow()
    created = 0
    per_store: dict[int, int] = {}
    for payload in load_competitor_payloads():
        result = upsert_offer(db, payload)
        if not result.created_offer:
            continue
        offer = db.get(CompetitorOffer, result.offer_id)
        if offer is not None:
            _add_past_prices(db, offer)
        _mark_demonstration(db, result.product_id, result.offer_id)
        per_store[result.store_id] = per_store.get(result.store_id, 0) + 1
        created += 1
    for store_id, found in per_store.items():
        _write_collection_log(db, store_id, found=found, started=started)
    if created:
        mark_prices_demonstrative(db)
    logger.info("загружены демонстрационные предложения конкурентов: %s", created)
    return created
