import logging
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as DatabaseTimeoutError
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.database import get_db
from app.models import (
    CollectionLog,
    CompetitorOffer,
    CompetitorProduct,
    MatchReview,
    Product,
    ProductMatch,
    Store,
    availability_from_status,
)
from app.parsers.registry import working_parsers
from app.schemas import (
    AnalyticsOut,
    AvailabilitySummaryOut,
    CatalogOverviewOut,
    CatalogSourceOut,
    CollectionHistoryOut,
    CollectionLogOut,
    CollectionRunOut,
    CollectionSourceOut,
    CollectionStatusOut,
    CurrentRunOut,
    SchedulerJobOut,
    DashboardOut,
    DiscountRowOut,
    HistoryPointOut,
    MarketFeedOut,
    MatchingOut,
    OfferIn,
    OfferOut,
    OfferWriteOut,
    ProductListOut,
    ProductMatchOut,
    ProductOut,
    ProductPriceAnalyticsOut,
    PromotionRowOut,
    ReviewOut,
    StoreOut,
)
from app.services.collection_run import CollectionInProgressError, collection_guard, current_run, run_full_cycle
from app.services.case_catalog import InvalidCaseCatalog
from app.services.analytics import (
    availability_summary,
    largest_discounts,
    product_price_analytics,
    promotions_by_store,
)
from app.services.crud import prices_are_demonstrative
from app.services.normalization import DataValidationError, normalize_store_key, normalize_text
from app.services.overview import catalog_overview, market_feed
from app.services.offers import (
    confirm_match,
    match_all,
    product_history,
    product_offers,
    reject_match,
    resolve_product,
    upsert_offer,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api")


def _money(value) -> float | None:
    if value is None:
        return None
    return float(value)


def _like(value: str) -> str:
    escaped = normalize_text(value).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _matching_labels(db: Session, column, value: str) -> list[str]:
    """Apply the same Unicode normalization on SQLite and PostgreSQL."""
    target = normalize_text(value)
    labels = db.scalars(select(column).where(column.is_not(None)).distinct())
    return [label for label in labels if normalize_text(label) == target]


def _product_out(product: Product, offers: list[CompetitorOffer] | None = None) -> ProductOut:
    rows = offers if offers is not None else list(product.offers or [])
    ranking = [item for item in rows if not item.is_demo] or rows
    prices = [float(item.current_price) for item in ranking]
    discounts = [float(item.discount) for item in ranking if item.discount is not None]
    return ProductOut(
        id=product.id,
        name=product.name,
        brand=product.brand,
        model=product.model,
        article=product.article,
        category_id=product.category_id,
        category=product.category,
        description=product.description,
        image_url=product.image_url,
        specifications=product.specifications or {},
        is_demo=product.is_demo,
        offers_count=len(rows),
        min_price=min(prices) if prices else None,
        max_discount=max(discounts) if discounts else None,
    )


def _offer_out(offer: CompetitorOffer) -> OfferOut:
    return OfferOut(
        id=offer.id,
        product_id=offer.product_id,
        store=StoreOut.model_validate(offer.store),
        external_article=offer.external_article,
        current_price=float(offer.current_price),
        old_price=_money(offer.old_price),
        discount=_money(offer.discount),
        availability=availability_from_status(offer.availability_status),
        availability_status=offer.availability_status,
        stock_quantity=offer.stock_quantity,
        promotion=offer.promotion,
        promotion_description=offer.promotion_description,
        product_url=offer.product_url,
        is_demo=offer.is_demo,
        updated_at=offer.updated_at,
    )


def _history_out(item) -> HistoryPointOut:
    return HistoryPointOut(
        id=item.id,
        offer_id=item.offer_id,
        store_name=item.offer.store.name,
        price=float(item.price),
        old_price=_money(item.old_price),
        availability_status=item.availability_status,
        is_demo=item.is_demo,
        recorded_at=item.recorded_at,
    )


def _require_product(db: Session, product_id: int) -> Product:
    product = resolve_product(db, product_id)
    if product is None or product.merged_into_id is not None:
        raise HTTPException(status_code=404, detail="товар не найден")
    return product


@router.get("/products", response_model=ProductListOut, tags=["products"])
def list_products(
    q: str | None = Query(default=None, description="Поиск по названию, бренду, модели, артикулу"),
    brand: str | None = None,
    category: str | None = None,
    store: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> ProductListOut:
    stmt = select(Product).where(Product.merged_into_id.is_(None))
    if q:
        stmt = stmt.where(Product.search_text.like(_like(q), escape="\\"))
    if brand:
        stmt = stmt.where(Product.brand.in_(_matching_labels(db, Product.brand, brand)))
    if category:
        stmt = stmt.where(Product.category.in_(_matching_labels(db, Product.category, category)))
    if store:
        store_offer_exists = (
            select(CompetitorOffer.id)
            .join(Store, Store.id == CompetitorOffer.store_id)
            .where(
                CompetitorOffer.product_id == Product.id,
                Store.normalized_name == normalize_store_key(store),
            )
            .exists()
        )
        stmt = stmt.where(store_offer_exists)
    total = db.scalar(stmt.with_only_columns(func.count())) or 0
    products = list(
        db.scalars(
            stmt.options(selectinload(Product.offers)).order_by(Product.id).limit(limit).offset(offset)
        ).all()
    )
    return ProductListOut(
        items=[_product_out(item) for item in products],
        total=total,
        limit=limit,
        offset=offset,
        prices_are_demonstrative=prices_are_demonstrative(db),
    )


@router.get("/products/{product_id}", response_model=ProductOut, tags=["products"])
def get_product(product_id: int, db: Session = Depends(get_db)) -> ProductOut:
    product = _require_product(db, product_id)
    offers = product_offers(db, product.id)
    return _product_out(product, offers)


@router.get("/products/{product_id}/offers", response_model=list[OfferOut], tags=["products"])
def get_offers(product_id: int, db: Session = Depends(get_db)) -> list[OfferOut]:
    product = _require_product(db, product_id)
    return [_offer_out(item) for item in product_offers(db, product.id)]


@router.get("/products/{product_id}/history", response_model=list[HistoryPointOut], tags=["products"])
def get_history(product_id: int, db: Session = Depends(get_db)) -> list[HistoryPointOut]:
    product = _require_product(db, product_id)
    return [_history_out(item) for item in product_history(db, product.id)]


@router.get("/overview", response_model=CatalogOverviewOut, tags=["analytics"])
def get_overview(
    days: int = Query(default=30, ge=1, le=365),
    db: Session = Depends(get_db),
) -> CatalogOverviewOut:
    """KPI главной страницы и динамика средней цены за период.

    Один запрос вместо обхода `/api/dashboard/{id}` по каждому товару.
    """
    return CatalogOverviewOut.model_validate(catalog_overview(db, days=days))


@router.get("/stores", response_model=list[StoreOut], tags=["stores"])
def list_stores(db: Session = Depends(get_db)) -> list[StoreOut]:
    stores = db.scalars(select(Store).order_by(Store.name)).all()
    return [StoreOut.model_validate(item) for item in stores]


@router.get("/market-feed", response_model=MarketFeedOut, tags=["analytics"])
def get_market_feed(db: Session = Depends(get_db)) -> MarketFeedOut:
    offers, history = market_feed(db)
    return MarketFeedOut(offers=[_offer_out(row) for row in offers], history=[_history_out(row) for row in history])


@router.post("/offers", response_model=OfferWriteOut, tags=["offers"])
def create_offer(payload: OfferIn, db: Session = Depends(get_db)) -> OfferWriteOut:
    try:
        result = upsert_offer(db, payload.model_dump(exclude_unset=True))
        db.commit()
    except DataValidationError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except IntegrityError as exc:
        db.rollback()
        logger.exception("ограничение базы при сохранении предложения")
        raise HTTPException(status_code=409, detail="нарушено ограничение базы") from exc
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("не удалось сохранить предложение")
        raise HTTPException(status_code=500, detail="не удалось сохранить предложение") from exc
    return OfferWriteOut(
        offer_id=result.offer_id,
        product_id=result.product_id,
        store_id=result.store_id,
        created_product=result.created_product,
        created_offer=result.created_offer,
        price_changed=result.price_changed,
        match_status=result.match_status,
        confidence=result.confidence,
        candidate_product_id=result.candidate_product_id,
        reasons=result.reasons,
    )


@router.post("/matching", response_model=MatchingOut, tags=["matching"])
def run_matching(db: Session = Depends(get_db)) -> MatchingOut:
    try:
        with collection_guard(trigger="manual_matching"):
            result = match_all(db)
            db.commit()
    except CollectionInProgressError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("сопоставление завершилось ошибкой")
        raise HTTPException(status_code=500, detail="не удалось выполнить сопоставление") from exc
    return MatchingOut.model_validate(result)


@router.get("/matching/reviews", response_model=list[ReviewOut], tags=["matching"])
def list_reviews(db: Session = Depends(get_db)) -> list[ReviewOut]:
    rows = db.scalars(
        select(MatchReview).where(MatchReview.status == "pending").order_by(MatchReview.confidence.desc())
    ).all()
    return [
        ReviewOut(
            id=item.id,
            product_id=item.product_id,
            candidate_product_id=item.candidate_product_id,
            confidence=float(item.confidence),
            reasons=item.reasons or [],
            status=item.status,
        )
        for item in rows
    ]


def _analytics(offers: list[CompetitorOffer], history: list) -> AnalyticsOut:
    if not offers:
        return AnalyticsOut(offers_count=0, in_stock_count=0)
    ranking = [item for item in offers if not item.is_demo] or offers
    prices = [float(item.current_price) for item in ranking]
    discounts = [float(item.discount) for item in ranking if item.discount is not None]
    available = [item for item in offers if item.availability_status == "in_stock"]
    pool = [item for item in ranking if item.availability_status == "in_stock"] or [
        item for item in ranking if item.availability_status == "unknown"
    ]
    best = min(pool, key=lambda item: item.current_price) if pool else None
    by_offer: dict[int, list] = defaultdict(list)
    for point in history:
        by_offer[point.offer_id].append(point)
    points = by_offer.get(best.id, []) if best else []
    change = None
    if len(points) >= 2:
        change = float(points[-1].price) - float(points[-2].price)
    return AnalyticsOut(
        offers_count=len(offers),
        in_stock_count=len(available),
        min_price=min(prices),
        max_price=max(prices),
        avg_price=round(sum(prices) / len(prices), 2),
        max_discount=max(discounts) if discounts else None,
        best_offer_id=best.id if best else None,
        best_store=best.store.name if best else None,
        price_change=change,
    )


@router.get("/dashboard/{product_id}", response_model=DashboardOut, tags=["dashboard"])
def get_dashboard(product_id: int, db: Session = Depends(get_db)) -> DashboardOut:
    product = _require_product(db, product_id)
    offers = product_offers(db, product.id)
    history = product_history(db, product.id)
    return DashboardOut(
        product=_product_out(product, offers),
        offers=[_offer_out(item) for item in offers],
        history=[_history_out(item) for item in history],
        analytics=_analytics(offers, history),
    )


def _match_out(row: ProductMatch) -> ProductMatchOut:
    return ProductMatchOut(
        id=row.id,
        product_id=row.product_id,
        competitor_product_id=row.competitor_product_id,
        store_name=row.competitor_product.store.name,
        product_name=row.product.name,
        competitor_name=row.competitor_product.name,
        competitor_article=row.competitor_product.article,
        match_score=float(row.match_score),
        match_method=row.match_method,
        match_status=row.match_status,
        reasons=row.reasons,
        created_at=row.created_at,
        verified_at=row.verified_at,
    )


@router.get("/products/{product_id}/analytics", response_model=ProductPriceAnalyticsOut, tags=["analytics"])
def get_product_analytics(
    product_id: int,
    days: int = Query(default=30, ge=1, le=365),
    db: Session = Depends(get_db),
) -> ProductPriceAnalyticsOut:
    product = _require_product(db, product_id)
    return ProductPriceAnalyticsOut.model_validate(product_price_analytics(db, product.id, days=days))


@router.get("/analytics/discounts", response_model=list[DiscountRowOut], tags=["analytics"])
def get_discounts(limit: int = Query(default=10, ge=1, le=100), db: Session = Depends(get_db)) -> list[DiscountRowOut]:
    return [DiscountRowOut.model_validate(item) for item in largest_discounts(db, limit=limit)]


@router.get("/analytics/promotions", response_model=list[PromotionRowOut], tags=["analytics"])
def get_promotions(db: Session = Depends(get_db)) -> list[PromotionRowOut]:
    return [PromotionRowOut.model_validate(item) for item in promotions_by_store(db)]


@router.get("/analytics/availability", response_model=AvailabilitySummaryOut, tags=["analytics"])
def get_availability(db: Session = Depends(get_db)) -> AvailabilitySummaryOut:
    return AvailabilitySummaryOut.model_validate(availability_summary(db))


@router.get("/product-matches", response_model=list[ProductMatchOut], tags=["matching"])
def list_product_matches(
    product_id: int | None = None,
    status: str | None = None,
    db: Session = Depends(get_db),
) -> list[ProductMatchOut]:
    stmt = select(ProductMatch).options(
        selectinload(ProductMatch.product),
        selectinload(ProductMatch.competitor_product).selectinload(CompetitorProduct.store)
    )
    if product_id is not None:
        stmt = stmt.where(ProductMatch.product_id == product_id)
    if status:
        stmt = stmt.where(ProductMatch.match_status == status)
    rows = db.scalars(stmt.order_by(ProductMatch.id)).all()
    return [_match_out(item) for item in rows]


@router.post("/product-matches/{match_id}/confirm", response_model=ProductMatchOut, tags=["matching"])
def confirm_product_match(match_id: int, db: Session = Depends(get_db)) -> ProductMatchOut:
    try:
        with collection_guard(trigger="manual_matching"):
            confirm_match(db, match_id)
            db.commit()
    except CollectionInProgressError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except LookupError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("не удалось подтвердить сопоставление")
        raise HTTPException(status_code=500, detail="не удалось подтвердить сопоставление") from exc
    row = db.scalar(
        select(ProductMatch)
        .where(ProductMatch.id == match_id)
        .options(selectinload(ProductMatch.competitor_product).selectinload(CompetitorProduct.store))
    )
    return _match_out(row)


@router.post("/product-matches/{match_id}/reject", response_model=ProductMatchOut, tags=["matching"])
def reject_product_match(match_id: int, db: Session = Depends(get_db)) -> ProductMatchOut:
    try:
        with collection_guard(trigger="manual_matching"):
            reject_match(db, match_id)
            db.commit()
    except CollectionInProgressError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except LookupError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("не удалось отклонить сопоставление")
        raise HTTPException(status_code=500, detail="не удалось отклонить сопоставление") from exc
    row = db.scalar(
        select(ProductMatch)
        .where(ProductMatch.id == match_id)
        .options(selectinload(ProductMatch.competitor_product).selectinload(CompetitorProduct.store))
    )
    return _match_out(row)


@router.post("/collection/run", response_model=CollectionRunOut, tags=["collection"])
def run_collection(
    sources: str | None = Query(default=None, description="Ключи через запятую: mvideo, compday, technomarket, phone, byte_harbor, mouse_store, klava_shop"),
) -> CollectionRunOut:
    """Ручной запуск полного цикла: сбор → сопоставление.

    Выполняется под общей с планировщиком блокировкой: повторный запуск,
    пока идёт сбор, отклоняется с 409.
    """
    selected = [item.strip() for item in sources.split(",") if item.strip()] if sources else None
    try:
        result = run_full_cycle(sources=selected, trigger="manual")
    except CollectionInProgressError as exc:
        raise HTTPException(status_code=409, detail="сбор уже выполняется") from exc
    except (FileNotFoundError, InvalidCaseCatalog) as exc:
        logger.warning("сбор не запущен: %s", exc)
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        logger.exception("сбор цен не записан")
        raise HTTPException(status_code=500, detail="не удалось сохранить результат сбора") from exc
    return CollectionRunOut.model_validate(result["collection"])


@router.get("/collection/status", response_model=CollectionStatusOut, tags=["collection"])
def collection_status(db: Session = Depends(get_db)) -> CollectionStatusOut:
    """Текущий и последний запуск сбора, состояние планировщика."""
    from app.scheduler import scheduler_jobs

    settings = get_settings()
    current = current_run()
    last = db.scalar(
        select(CollectionLog).order_by(CollectionLog.started_at.desc(), CollectionLog.id.desc()).limit(1)
    )
    return CollectionStatusOut(
        running=current is not None,
        current=CurrentRunOut.model_validate(current) if current is not None else None,
        scheduler_enabled=settings.scheduler_enabled,
        parsers_interval_minutes=settings.collection_parsers_interval_minutes,
        jobs=[SchedulerJobOut.model_validate(item) for item in scheduler_jobs()],
        last_run=CollectionLogOut.model_validate(last) if last is not None else None,
        catalog_sources=[
            CatalogSourceOut(key=parser.key, name=parser.store_name, is_demo=getattr(parser, "is_demo", False))
            for parser in working_parsers(None)
        ],
    )


@router.get("/collection/history", response_model=CollectionHistoryOut, tags=["collection"])
def collection_history(
    source: str | None = Query(default=None, min_length=1, max_length=255),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> CollectionHistoryOut:
    stmt = select(CollectionLog)
    if source is not None:
        stmt = stmt.where(CollectionLog.source == source)
    try:
        total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        logs = db.scalars(
            stmt.order_by(CollectionLog.started_at.desc(), CollectionLog.id.desc()).limit(limit).offset(offset)
        ).all()
    except (OperationalError, DatabaseTimeoutError) as exc:
        logger.exception("не удалось прочитать журнал сбора")
        raise HTTPException(status_code=503, detail="журнал сбора временно недоступен") from exc
    return CollectionHistoryOut(
        items=[CollectionLogOut.model_validate(log) for log in logs],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/collection/sources", response_model=list[CollectionSourceOut], tags=["collection"])
def collection_source_statuses(db: Session = Depends(get_db)) -> list[CollectionSourceOut]:
    ranked_runs = select(
        CollectionLog.id,
        func.row_number()
        .over(partition_by=CollectionLog.source, order_by=(CollectionLog.started_at.desc(), CollectionLog.id.desc()))
        .label("position"),
    ).subquery()
    try:
        logs = db.scalars(
            select(CollectionLog).join(ranked_runs, ranked_runs.c.id == CollectionLog.id).where(ranked_runs.c.position == 1)
        ).all()
    except (OperationalError, DatabaseTimeoutError) as exc:
        logger.exception("не удалось прочитать статусы источников")
        raise HTTPException(status_code=503, detail="журнал сбора временно недоступен") from exc
    latest = {log.source: CollectionLogOut.model_validate(log) for log in logs if log.source}
    sources = set(get_settings().collection_sources) | set(latest)
    return [
        CollectionSourceOut(source=name, status=log.status, last_run=log)
        if (log := latest.get(name)) is not None
        else CollectionSourceOut(source=name, status="never_run")
        for name in sorted(sources)
    ]


@router.get("/collection-logs", response_model=list[CollectionLogOut], tags=["collection"])
def list_collection_logs(db: Session = Depends(get_db)) -> list[CollectionLogOut]:
    rows = db.scalars(select(CollectionLog).order_by(CollectionLog.started_at.desc(), CollectionLog.id.desc())).all()
    return [CollectionLogOut.model_validate(item) for item in rows]
