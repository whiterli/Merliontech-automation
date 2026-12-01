"""Сводка для главной страницы одним запросом.

Раньше фронтенд собирал главную из `GET /api/dashboard/{id}` по каждому
товару: на 14 товарах это 15 запросов, и каждый ответ содержал полную
историю цен. Здесь те же числа считаются на сервере одним проходом, а
история для графика отдаётся за ограниченный период и в облегчённом виде.
"""

from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import CompetitorOffer, PriceHistory, Product, utcnow

DEFAULT_OVERVIEW_DAYS = 30
MAX_OVERVIEW_POINTS = 2000


def _money(value) -> float | None:
    return None if value is None else round(float(value), 2)


def _competitor_rows(offers: list[CompetitorOffer]) -> list[CompetitorOffer]:
    """Розничные предложения конкурентов; при их отсутствии — демонстрационные.

    Правило то же, что в карточке товара: если есть живые наблюдения, витрины
    кейса не участвуют в сравнении, иначе они показаны с пометкой «Демо».
    """
    competitors = [item for item in offers if not item.store.is_own]
    real = [item for item in competitors if not item.is_demo]
    return real or competitors


def _tracked_product_ids(db: Session) -> list[int]:
    return list(
        db.scalars(select(Product.id).where(Product.merged_into_id.is_(None))).all()
    )


def catalog_overview(db: Session, *, days: int = DEFAULT_OVERVIEW_DAYS) -> dict:
    products = list(
        db.scalars(
            select(Product)
            .where(Product.merged_into_id.is_(None))
            .order_by(Product.id)
            .options(selectinload(Product.offers).selectinload(CompetitorOffer.store))
        ).all()
    )

    offers_total = 0
    offers_in_stock = 0
    discount_offers = 0
    best_discount: Decimal | None = None
    min_competitor_price: Decimal | None = None
    products_with_offers = 0
    products_with_discount = 0
    last_collected_at: datetime | None = None
    store_ids: set[int] = set()

    for product in products:
        offers = list(product.offers)
        if not offers:
            continue
        products_with_offers += 1
        offers_total += len(offers)
        for offer in offers:
            store_ids.add(offer.store_id)
            if offer.availability_status == "in_stock":
                offers_in_stock += 1
            if offer.collected_at and (last_collected_at is None or offer.collected_at > last_collected_at):
                last_collected_at = offer.collected_at

        ranking = _competitor_rows(offers)
        discounted = False
        for offer in ranking:
            if offer.discount is not None and offer.discount > 0:
                discount_offers += 1
                discounted = True
                if best_discount is None or offer.discount > best_discount:
                    best_discount = offer.discount
        if discounted:
            products_with_discount += 1
        prices = [offer.current_price for offer in ranking]
        if prices:
            cheapest = min(prices)
            if min_competitor_price is None or cheapest < min_competitor_price:
                min_competitor_price = cheapest

    availability = {"in_stock": 0, "out_of_stock": 0, "unknown": 0}
    trend: list[dict] = []
    product_ids = _tracked_product_ids(db)
    if product_ids:
        availability_rows = db.execute(
            select(CompetitorOffer.availability_status, func.count())
            .where(CompetitorOffer.product_id.in_(product_ids))
            .group_by(CompetitorOffer.availability_status)
        ).all()
        for status, count in availability_rows:
            availability[status if status in availability else "unknown"] += int(count)

        since = utcnow() - timedelta(days=days)
        trend_rows = db.execute(
            select(func.date(PriceHistory.recorded_at), func.avg(PriceHistory.price))
            .join(CompetitorOffer, PriceHistory.offer_id == CompetitorOffer.id)
            .where(
                CompetitorOffer.product_id.in_(product_ids),
                PriceHistory.recorded_at >= since,
            )
            .group_by(func.date(PriceHistory.recorded_at))
            .order_by(func.date(PriceHistory.recorded_at))
            .limit(MAX_OVERVIEW_POINTS)
        ).all()
        trend = [
            {"day": day.isoformat() if hasattr(day, "isoformat") else str(day), "price": _money(price)}
            for day, price in trend_rows
        ]

    return {
        "products_tracked": len(products),
        "products_with_offers": products_with_offers,
        "stores_with_offers": len(store_ids),
        "offers_total": offers_total,
        "offers_in_stock": offers_in_stock,
        "discount_offers": discount_offers,
        "products_with_discount": products_with_discount,
        "best_discount": _money(best_discount),
        "min_competitor_price": _money(min_competitor_price),
        "last_collected_at": last_collected_at,
        "availability": availability,
        "trend_days": days,
        "trend": trend,
    }
