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


def market_feed(db: Session) -> tuple[list[CompetitorOffer], list[PriceHistory]]:
    active_offers = (
        select(CompetitorOffer)
        .join(Product)
        .where(Product.merged_into_id.is_(None))
    )
    offers = list(db.scalars(active_offers.options(selectinload(CompetitorOffer.store)).order_by(CompetitorOffer.id)))
    points = list(db.scalars(
        select(PriceHistory)
        .where(PriceHistory.offer_id.in_(active_offers.with_only_columns(CompetitorOffer.id)),
               PriceHistory.recorded_at >= utcnow() - timedelta(days=DEFAULT_OVERVIEW_DAYS))
        .options(selectinload(PriceHistory.offer).selectinload(CompetitorOffer.store))
        .order_by(PriceHistory.recorded_at.desc(), PriceHistory.id.desc())
        .limit(MAX_OVERVIEW_POINTS)
    ))
    return offers, points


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
        prices = [offer.current_price for offer in ranking if offer.availability_status != "out_of_stock"]
        if prices:
            cheapest = min(prices)
            if min_competitor_price is None or cheapest < min_competitor_price:
                min_competitor_price = cheapest

    availability = {"in_stock": 0, "out_of_stock": 0, "unknown": 0}
    trend: list[dict] = []
    if products:
        product_ids = select(Product.id).where(Product.merged_into_id.is_(None))
        availability_rows = db.execute(
            select(CompetitorOffer.availability_status, func.count())
            .where(CompetitorOffer.product_id.in_(product_ids))
            .group_by(CompetitorOffer.availability_status)
        ).all()
        for status, count in availability_rows:
            availability[status if status in availability else "unknown"] += int(count)

        since = utcnow() - timedelta(days=days)
        timestamp = PriceHistory.recorded_at
        if db.get_bind().dialect.name == "postgresql":
            day = func.date(func.timezone("Europe/Moscow", timestamp))
        else:
            day = func.date(timestamp, "+3 hours")
        ranked = (
            select(day.label("day"), PriceHistory.price.label("price"), func.row_number().over(
                partition_by=(day, PriceHistory.offer_id),
                order_by=(timestamp.desc(), PriceHistory.id.desc()),
            ).label("position"))
            .join(CompetitorOffer)
            .where(
                CompetitorOffer.product_id.in_(product_ids),
                timestamp >= since,
            )
        ).subquery()
        trend_rows = db.execute(
            select(ranked.c.day, func.avg(ranked.c.price))
            .where(ranked.c.position == 1)
            .group_by(ranked.c.day)
            .order_by(ranked.c.day)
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
