import logging
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.database import get_db
from app.models import CompetitorOffer, MatchReview, Product, Store
from app.schemas import (
    AnalyticsOut,
    DashboardOut,
    HistoryPointOut,
    MatchingOut,
    OfferIn,
    OfferOut,
    OfferWriteOut,
    ProductListOut,
    ProductOut,
    ReviewOut,
    StoreOut,
)
from app.services.normalization import DataValidationError, normalize_store_key, normalize_text
from app.services.offers import (
    match_all,
    product_history,
    product_offers,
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


def _product_out(product: Product, offers: list[CompetitorOffer] | None = None) -> ProductOut:
    rows = offers if offers is not None else list(product.offers or [])
    prices = [float(item.current_price) for item in rows]
    discounts = [float(item.discount) for item in rows if item.discount is not None]
    return ProductOut(
        id=product.id,
        name=product.name,
        brand=product.brand,
        model=product.model,
        article=product.article,
        category=product.category,
        specifications=product.specifications or {},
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
        availability=offer.availability,
        promotion=offer.promotion,
        updated_at=offer.updated_at,
    )


def _history_out(item) -> HistoryPointOut:
    return HistoryPointOut(
        id=item.id,
        offer_id=item.offer_id,
        store_name=item.offer.store.name,
        price=float(item.price),
        old_price=_money(item.old_price),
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
        stmt = stmt.where(Product.search_text.like(_like(brand), escape="\\"))
    if category:
        stmt = stmt.where(Product.search_text.like(_like(category), escape="\\"))
    if store:
        stmt = (
            stmt.join(CompetitorOffer, CompetitorOffer.product_id == Product.id)
            .join(Store, Store.id == CompetitorOffer.store_id)
            .where(Store.normalized_name == normalize_store_key(store))
        )
    total = db.scalar(select(func.count()).select_from(stmt.distinct().subquery())) or 0
    products = list(
        db.scalars(
            stmt.options(selectinload(Product.offers)).distinct().order_by(Product.id).limit(limit).offset(offset)
        ).all()
    )
    return ProductListOut(
        items=[_product_out(item) for item in products],
        total=total,
        limit=limit,
        offset=offset,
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


@router.get("/stores", response_model=list[StoreOut], tags=["stores"])
def list_stores(db: Session = Depends(get_db)) -> list[StoreOut]:
    stores = db.scalars(select(Store).order_by(Store.name)).all()
    return [StoreOut.model_validate(item) for item in stores]


@router.post("/offers", response_model=OfferWriteOut, tags=["offers"])
def create_offer(payload: OfferIn, db: Session = Depends(get_db)) -> OfferWriteOut:
    try:
        result = upsert_offer(db, payload.model_dump())
        db.commit()
    except DataValidationError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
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
        result = match_all(db)
        db.commit()
    except Exception as exc:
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
    prices = [float(item.current_price) for item in offers]
    discounts = [float(item.discount) for item in offers if item.discount is not None]
    available = [item for item in offers if item.availability is True]
    pool = available or offers
    best = min(pool, key=lambda item: item.current_price)
    by_offer: dict[int, list] = defaultdict(list)
    for point in history:
        by_offer[point.offer_id].append(point)
    points = by_offer.get(best.id, [])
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
        best_offer_id=best.id,
        best_store=best.store.name,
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
