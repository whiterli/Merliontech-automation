"""Аналитика цен. Имена полей в SQL — физические колонки PostgreSQL."""

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import CompetitorOffer, PriceHistory, Product, Store, utcnow
from app.services.offers import product_offers


def _money(value) -> float | None:
    if value is None:
        return None
    return round(float(value), 2)


def product_price_analytics(db: Session, product_id: int, *, days: int = 30) -> dict:
    offers = product_offers(db, product_id)
    competitors = [item for item in offers if not item.store.is_own]
    real_competitors = [item for item in competitors if not item.is_demo]
    competitors = real_competitors or competitors
    own = next((item for item in offers if item.store.is_own), None)
    competitor_prices = [item.current_price for item in competitors]
    minimum = min(competitor_prices) if competitor_prices else None
    maximum = max(competitor_prices) if competitor_prices else None
    own_price = own.current_price if own is not None else None
    gap = None
    deviation = None
    if own_price is not None and minimum is not None and minimum > 0:
        gap = (own_price - minimum).quantize(Decimal("0.01"))
        deviation = (gap / minimum * Decimal(100)).quantize(Decimal("0.01"))
    in_stock = [item for item in competitors if item.availability_status == "in_stock"]
    pool = in_stock or [item for item in competitors if item.availability_status == "unknown"]
    best = min(pool, key=lambda item: item.current_price) if pool else None
    selected = own or best
    series = [selected] if selected else []
    since = utcnow() - timedelta(days=days)
    points: list[PriceHistory] = []
    if series:
        points = list(
            db.scalars(
                select(PriceHistory)
                .where(
                    PriceHistory.offer_id.in_([item.id for item in series]),
                    PriceHistory.recorded_at >= since,
                )
                .order_by(PriceHistory.recorded_at, PriceHistory.id)
            ).all()
        )
    change = None
    if len(points) >= 2:
        change = (points[-1].price - points[0].price).quantize(Decimal("0.01"))
    return {
        "product_id": product_id,
        "min_competitor_price": _money(minimum),
        "max_competitor_price": _money(maximum),
        "citilink_price": _money(own_price),
        "price_gap": _money(gap),
        "deviation_percent": _money(deviation),
        "best_store": best.store.name if best is not None else None,
        "best_price": _money(best.current_price) if best is not None else None,
        "in_stock_offers": sum(1 for item in offers if item.availability_status == "in_stock"),
        "out_of_stock_offers": sum(1 for item in offers if item.availability_status == "out_of_stock"),
        "unknown_availability_offers": sum(1 for item in offers if item.availability_status == "unknown"),
        "period_days": days,
        "period_price_change": _money(change),
        "prices_are_demonstrative": any(item.is_demo for item in offers),
    }


def largest_discounts(db: Session, *, limit: int = 10) -> list[dict]:
    rows = db.execute(
        select(Product.id, Product.name, Store.name, CompetitorOffer.discount, CompetitorOffer.is_demo)
        .join(CompetitorOffer, CompetitorOffer.product_id == Product.id)
        .join(Store, Store.id == CompetitorOffer.store_id)
        .where(CompetitorOffer.discount.is_not(None), CompetitorOffer.discount > 0)
        .order_by(CompetitorOffer.discount.desc(), Product.id)
        .limit(limit)
    ).all()
    return [
        {
            "product_id": product_id,
            "product_name": name,
            "store": store_name,
            "discount_percent": float(discount),
            "is_demo": bool(is_demo),
        }
        for product_id, name, store_name, discount, is_demo in rows
    ]


def availability_summary(db: Session) -> dict:
    rows = db.execute(
        select(
            CompetitorOffer.availability_status,
            func.count(),
            func.count(func.distinct(CompetitorOffer.product_id)),
        ).group_by(CompetitorOffer.availability_status)
    ).all()
    offers = {status: 0 for status in ("in_stock", "out_of_stock", "unknown")}
    products = {status: 0 for status in ("in_stock", "out_of_stock", "unknown")}
    for status, offer_count, product_count in rows:
        key = status if status in offers else "unknown"
        offers[key] = int(offer_count)
        products[key] = int(product_count)
    return {"offers": offers, "products": products}


def promotions_by_store(db: Session) -> list[dict]:
    rows = db.execute(
        select(Store.name, func.count())
        .join(CompetitorOffer, CompetitorOffer.store_id == Store.id)
        .where(CompetitorOffer.promotion.is_not(None), CompetitorOffer.promotion != "")
        .group_by(Store.name)
        .order_by(func.count().desc(), Store.name)
    ).all()
    return [{"store": name, "promotions": int(count)} for name, count in rows]


def price_history_for_product(db: Session, product_id: int) -> list[PriceHistory]:
    return list(
        db.scalars(
            select(PriceHistory)
            .join(CompetitorOffer, PriceHistory.offer_id == CompetitorOffer.id)
            .where(CompetitorOffer.product_id == product_id)
            .options(selectinload(PriceHistory.offer).selectinload(CompetitorOffer.store))
            .order_by(PriceHistory.recorded_at, PriceHistory.id)
        ).all()
    )
