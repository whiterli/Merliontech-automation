"""Сводки по ценам, предложениям и журналу сбора."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import CollectionLog, CompetitorOffer, PriceHistory, Product, Store


def _money(value) -> float | None:
    if value is None:
        return None
    return round(float(value), 2)


def min_price_by_product(db: Session) -> list[dict]:
    rows = db.execute(
        select(
            Product.id,
            Product.name,
            func.min(CompetitorOffer.current_price),
            func.count(CompetitorOffer.id),
        )
        .join(CompetitorOffer, CompetitorOffer.product_id == Product.id)
        .where(Product.merged_into_id.is_(None))
        .group_by(Product.id, Product.name)
        .order_by(Product.id)
    ).all()
    return [
        {
            "product_id": product_id,
            "product_name": name,
            "min_price": _money(price),
            "offers": int(offers),
        }
        for product_id, name, price, offers in rows
    ]


def max_discount_by_product(db: Session) -> list[dict]:
    rows = db.execute(
        select(Product.id, Product.name, func.max(CompetitorOffer.discount))
        .join(CompetitorOffer, CompetitorOffer.product_id == Product.id)
        .where(Product.merged_into_id.is_(None), CompetitorOffer.discount.is_not(None))
        .group_by(Product.id, Product.name)
        .order_by(func.max(CompetitorOffer.discount).desc(), Product.id)
    ).all()
    return [
        {"product_id": product_id, "product_name": name, "max_discount": _money(discount)}
        for product_id, name, discount in rows
    ]


def prices_by_store(db: Session, product_id: int) -> list[dict]:
    rows = db.execute(
        select(
            Store.name,
            CompetitorOffer.current_price,
            CompetitorOffer.old_price,
            CompetitorOffer.discount,
            CompetitorOffer.availability_status,
            CompetitorOffer.collected_at,
        )
        .join(Store, Store.id == CompetitorOffer.store_id)
        .where(CompetitorOffer.product_id == product_id)
        .order_by(CompetitorOffer.current_price, Store.name)
    ).all()
    return [
        {
            "store": store,
            "price": _money(price),
            "old_price": _money(old_price),
            "discount_percent": _money(discount),
            "availability_status": status,
            "collected_at": collected_at,
        }
        for store, price, old_price, discount, status, collected_at in rows
    ]


def price_dynamics(db: Session, product_id: int) -> list[dict]:
    rows = db.execute(
        select(Store.name, PriceHistory.price, PriceHistory.old_price, PriceHistory.recorded_at)
        .join(CompetitorOffer, PriceHistory.offer_id == CompetitorOffer.id)
        .join(Store, Store.id == CompetitorOffer.store_id)
        .where(CompetitorOffer.product_id == product_id)
        .order_by(PriceHistory.recorded_at, PriceHistory.id)
    ).all()
    return [
        {
            "store": store,
            "price": _money(price),
            "old_price": _money(old_price),
            "recorded_at": recorded_at,
        }
        for store, price, old_price, recorded_at in rows
    ]


def offer_counts(db: Session) -> dict:
    offers = db.scalar(select(func.count()).select_from(CompetitorOffer)) or 0
    with_offers = db.scalar(select(func.count(func.distinct(CompetitorOffer.product_id)))) or 0
    return {"offers": int(offers), "products_with_offers": int(with_offers)}


def products_without_offers(db: Session) -> list[dict]:
    rows = db.execute(
        select(Product.id, Product.name)
        .outerjoin(CompetitorOffer, CompetitorOffer.product_id == Product.id)
        .where(Product.merged_into_id.is_(None), CompetitorOffer.id.is_(None))
        .order_by(Product.id)
    ).all()
    return [{"product_id": product_id, "product_name": name} for product_id, name in rows]


def collection_outcomes(db: Session) -> dict:
    rows = db.execute(select(CollectionLog.status, func.count()).group_by(CollectionLog.status)).all()
    counts = {"success": 0, "failed": 0, "partial": 0, "running": 0}
    for status, count in rows:
        key = status if status in counts else "failed"
        counts[key] += int(count)
    return counts
