"""Приём предложений конкурентов, история цен и пакетное сопоставление."""

import logging
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    LOCKED_MATCH_STATUSES,
    MATCH_AUTO,
    MATCH_CONFIRMED,
    MATCH_PENDING,
    MATCH_REJECTED,
    CompetitorOffer,
    CompetitorProduct,
    MatchReview,
    PriceHistory,
    Product,
    ProductMatch,
    Store,
    status_from_availability,
    utcnow,
)
from app.services.crud import ensure_category
from app.services.matching import MatchResult, ProductIdentity, score_products
from app.services.normalization import (
    DataValidationError,
    build_search_text,
    canonical_store,
    clean_text,
    normalize_article,
    normalize_store_key,
    parse_availability,
    parse_discount,
    parse_price,
    parse_specifications,
    parse_stock,
)

logger = logging.getLogger(__name__)
OWN_STORE_KEY = normalize_store_key("Ситилинк")


@dataclass
class ParsedOffer:
    product_name: str
    brand: str | None
    model: str | None
    article: str | None
    category: str | None
    description: str | None
    image_url: str | None
    specifications: dict
    store_name: str
    store_website: str | None
    store_key: str
    external_article: str
    product_url: str | None
    current_price: Decimal
    old_price: Decimal | None
    discount: Decimal | None
    availability: bool | None
    stock_quantity: int | None
    promotion: str | None
    promotion_description: str | None


@dataclass
class OfferUpsertResult:
    offer_id: int
    product_id: int
    store_id: int
    created_product: bool
    created_offer: bool
    price_changed: bool
    match_status: str
    confidence: float | None = None
    candidate_product_id: int | None = None
    reasons: list[str] = field(default_factory=list)


def parse_offer_payload(payload: dict) -> ParsedOffer:
    try:
        name = clean_text(payload.get("product_name"), limit=500)
        if name is None:
            raise DataValidationError("не указано название товара")
        brand = clean_text(payload.get("brand"), limit=255)
        model = clean_text(payload.get("model"), limit=255)
        article = clean_text(payload.get("article"), limit=255)
        category = clean_text(payload.get("category"), limit=255)
        description = clean_text(payload.get("description"), limit=4000)
        image_url = clean_text(payload.get("image_url"), limit=1000)
        product_url = clean_text(payload.get("product_url"), limit=1000)
        specifications = parse_specifications(payload.get("specifications"))
        store_name, website, store_key = canonical_store(str(payload.get("store") or ""))
        current_price = parse_price(payload.get("current_price"), required=True)
        old_price = parse_price(payload.get("old_price"), required=False)
        try:
            provided_discount = parse_discount(payload.get("discount"))
        except DataValidationError as exc:
            logger.error("скидка отброшена, в базу не пишем: %s", exc)
            provided_discount = None
        discount = _resolve_discount(current_price, old_price, provided_discount)
        availability = parse_availability(payload.get("availability"))
        stock_quantity = parse_stock(payload.get("stock_quantity"))
        promotion = clean_text(payload.get("promotion"), limit=500)
        promotion_description = clean_text(payload.get("promotion_description"), limit=4000)
        external_article = article or _synthetic_article(name, brand, model)
    except DataValidationError:
        logger.error(
            "предложение отклонено: name=%s store=%s",
            payload.get("product_name"),
            payload.get("store"),
            exc_info=True,
        )
        raise
    return ParsedOffer(
        product_name=name,
        brand=brand,
        model=model,
        article=article,
        category=category,
        description=description,
        image_url=image_url,
        specifications=specifications,
        store_name=store_name,
        store_website=website,
        store_key=store_key,
        external_article=external_article,
        product_url=product_url,
        current_price=current_price,
        old_price=old_price,
        discount=discount,
        availability=availability,
        stock_quantity=stock_quantity,
        promotion=promotion,
        promotion_description=promotion_description,
    )


def _resolve_discount(
    current: Decimal,
    old: Decimal | None,
    provided: Decimal | None,
) -> Decimal | None:
    if old is not None and old > 0 and old >= current:
        computed = ((old - current) / old * Decimal(100)).quantize(Decimal("0.01"))
        if provided is not None and abs(provided - computed) > Decimal("1"):
            logger.warning(
                "скидка %s не сходится с ценами %s -> %s, сохраняю %s",
                provided,
                old,
                current,
                computed,
            )
        return computed
    if old is not None and old < current:
        logger.warning("старая цена %s меньше текущей %s, скидку не записываем", old, current)
        return Decimal("0.00")
    return provided


def _synthetic_article(name: str, brand: str | None, model: str | None) -> str:
    key = normalize_article("|".join(part for part in (brand, model, name) if part))
    return f"name:{key[:220]}"


def identity_from_parsed(parsed: ParsedOffer) -> ProductIdentity:
    return ProductIdentity(
        name=parsed.product_name,
        brand=parsed.brand,
        model=parsed.model,
        article=parsed.article,
        specifications=parsed.specifications,
        category=parsed.category,
    )


def identity_from_product(product: Product) -> ProductIdentity:
    return ProductIdentity(
        name=product.name,
        brand=product.brand,
        model=product.model,
        article=product.article,
        specifications=product.specifications or {},
        category=product.category,
    )


def _apply_product_fields(db: Session, product: Product, parsed: ParsedOffer) -> None:
    if not product.name:
        product.name = parsed.product_name
    product.brand = product.brand or parsed.brand
    product.model = product.model or parsed.model
    product.article = product.article or parsed.article
    product.category = product.category or parsed.category
    product.description = product.description or parsed.description
    product.image_url = product.image_url or parsed.image_url
    if product.category and product.category_id is None:
        category = ensure_category(db, product.category)
        if category is not None:
            product.category_id = category.id
            product.category = category.name
    merged_specs = dict(product.specifications or {})
    for key, value in parsed.specifications.items():
        merged_specs.setdefault(key, value)
    product.specifications = merged_specs
    product.normalized_article = normalize_article(product.article)
    product.search_text = build_search_text(
        product.name,
        product.brand,
        product.model,
        product.article,
        product.category,
    )
    product.updated_at = utcnow()


def _new_product(db: Session, parsed: ParsedOffer) -> Product:
    category = ensure_category(db, parsed.category)
    product = Product(
        name=parsed.product_name,
        brand=parsed.brand,
        model=parsed.model,
        article=parsed.article,
        category=category.name if category is not None else parsed.category,
        category_id=category.id if category is not None else None,
        description=parsed.description,
        image_url=parsed.image_url,
        specifications=parsed.specifications,
        normalized_article=normalize_article(parsed.article),
        search_text=build_search_text(
            parsed.product_name,
            parsed.brand,
            parsed.model,
            parsed.article,
            parsed.category,
        ),
        origin="discovered",
    )
    return product


def active_products(db: Session) -> list[Product]:
    return list(
        db.scalars(select(Product).where(Product.merged_into_id.is_(None)).order_by(Product.id)).all()
    )


def _merged_identities(db: Session) -> dict[int, list[ProductIdentity]]:
    merged = db.scalars(select(Product).where(Product.merged_into_id.is_not(None)))
    identities: dict[int, list[ProductIdentity]] = {}
    for product in merged:
        canonical = resolve_product(db, product.id)
        if canonical is not None:
            identities.setdefault(canonical.id, []).append(identity_from_product(product))
    return identities


def get_or_create_store(db: Session, parsed: ParsedOffer) -> Store:
    store = db.scalar(select(Store).where(Store.normalized_name == parsed.store_key))
    if store is None:
        store = Store(
            name=parsed.store_name,
            website=parsed.store_website,
            normalized_name=parsed.store_key,
            is_active=True,
            is_own=parsed.store_key == OWN_STORE_KEY,
        )
        db.add(store)
        db.flush()
        return store
    if store.website is None and parsed.store_website is not None:
        store.website = parsed.store_website
    if parsed.store_key == OWN_STORE_KEY:
        store.is_own = True
    return store


def _ensure_review(db: Session, product_id: int, candidate_id: int, result: MatchResult) -> None:
    if product_id == candidate_id:
        return
    left, right = sorted((product_id, candidate_id))
    existing = db.scalar(
        select(MatchReview).where(
            MatchReview.product_id == left,
            MatchReview.candidate_product_id == right,
            MatchReview.status == "pending",
        )
    )
    if existing is not None:
        return
    db.add(
        MatchReview(
            product_id=left,
            candidate_product_id=right,
            confidence=Decimal(str(round(result.confidence, 4))),
            reasons=result.reasons,
            status="pending",
        )
    )


def choose_product(db: Session, parsed: ParsedOffer) -> tuple[Product, bool, MatchResult | None, int | None]:
    incoming = identity_from_parsed(parsed)
    merged = _merged_identities(db)
    best: MatchResult | None = None
    best_product: Product | None = None
    for product in active_products(db):
        result = score_products(incoming, identity_from_product(product))
        if result.decision == "match" and any(
            score_products(incoming, member).decision != "match" for member in merged.get(product.id, [])
        ):
            result = MatchResult(0.74, "review", ["различаются характеристики ранее объединённых карточек"])
        if best is None or result.confidence > best.confidence:
            best = result
            best_product = product
    if best is not None and best.decision == "match" and best_product is not None:
        _apply_product_fields(db, best_product, parsed)
        return best_product, False, best, best_product.id
    created = _new_product(db, parsed)
    db.add(created)
    db.flush()
    if best is not None and best.decision == "review" and best_product is not None:
        _ensure_review(db, created.id, best_product.id, best)
        return created, True, best, best_product.id
    return created, True, best, None


def _same_money(left, right) -> bool:
    if left is None and right is None:
        return True
    if left is None or right is None:
        return False
    return Decimal(str(left)).quantize(Decimal("0.01")) == Decimal(str(right)).quantize(Decimal("0.01"))


def _record_history(db: Session, offer: CompetitorOffer, *, when: datetime | None = None) -> PriceHistory:
    """Добавляет точку. Существующие строки price_history не изменяются."""
    point = PriceHistory(
        offer_id=offer.id,
        price=offer.current_price,
        old_price=offer.old_price,
        discount_percent=offer.discount,
        availability_status=offer.availability_status,
        is_demo=offer.is_demo,
        recorded_at=when or utcnow(),
    )
    db.add(point)
    return point


def _sync_competitor_product(db: Session, parsed: ParsedOffer, store: Store) -> CompetitorProduct:
    row = db.scalar(
        select(CompetitorProduct).where(
            CompetitorProduct.store_id == store.id,
            CompetitorProduct.article == parsed.external_article,
        )
    )
    specs = dict(parsed.specifications)
    if row is None:
        row = CompetitorProduct(
            store_id=store.id,
            name=parsed.product_name,
            brand=parsed.brand,
            model=parsed.model,
            article=parsed.external_article,
            product_url=parsed.product_url,
            image_url=parsed.image_url,
            characteristics=specs,
            normalized_article=normalize_article(parsed.article or parsed.external_article),
            search_text=build_search_text(
                parsed.product_name,
                parsed.brand,
                parsed.model,
                parsed.article,
                parsed.category,
            ),
        )
        db.add(row)
        db.flush()
        return row
    row.name = parsed.product_name
    row.brand = row.brand or parsed.brand
    row.model = row.model or parsed.model
    if parsed.product_url:
        row.product_url = parsed.product_url
    if parsed.image_url:
        row.image_url = parsed.image_url
    merged = dict(row.characteristics or {})
    for key, value in specs.items():
        merged.setdefault(key, value)
    row.characteristics = merged
    row.normalized_article = normalize_article(parsed.article or parsed.external_article)
    row.search_text = build_search_text(row.name, row.brand, row.model, row.article, parsed.category)
    row.updated_at = utcnow()
    return row


def _score_value(score: float) -> Decimal:
    value = Decimal(str(round(score, 4)))
    if value < 0:
        return Decimal("0")
    if value > 1:
        return Decimal("1")
    return value


def _method_from_reasons(reasons: list[str]) -> str:
    text = " ".join(reasons)
    if "артикул" in text:
        return "article"
    if "бренд и модель" in text:
        return "brand_model"
    return "name_specs"


def _sync_product_match(
    db: Session,
    *,
    product_id: int,
    competitor_product_id: int,
    score: float,
    method: str,
    status: str,
    reasons: list[str] | None = None,
) -> ProductMatch:
    row = db.scalar(
        select(ProductMatch).where(
            ProductMatch.product_id == product_id,
            ProductMatch.competitor_product_id == competitor_product_id,
        )
    )
    if row is not None and row.match_status in LOCKED_MATCH_STATUSES:
        return row
    if row is not None and method == "new_card" and row.match_method != "new_card":
        return row
    score_value = _score_value(score)
    if row is None:
        row = ProductMatch(
            product_id=product_id,
            competitor_product_id=competitor_product_id,
            match_score=score_value,
            match_method=method,
            match_status=status,
            reasons=reasons or [],
        )
        db.add(row)
        return row
    row.match_score = score_value
    row.match_method = method
    row.match_status = status
    row.reasons = reasons or []
    return row


def _link_match(
    db: Session,
    *,
    store: Store,
    product: Product,
    listing: CompetitorProduct,
    match: MatchResult | None,
    candidate_id: int | None,
) -> None:
    """Автосвязь только при высокой уверенности. Сомнение остаётся pending."""
    if store.is_own:
        _sync_product_match(
            db,
            product_id=product.id,
            competitor_product_id=listing.id,
            score=1,
            method="own_catalog",
            status=MATCH_AUTO,
            reasons=["предложение из собственного каталога"],
        )
        return
    if match is not None and match.decision == "review" and candidate_id is not None:
        _sync_product_match(
            db,
            product_id=product.id,
            competitor_product_id=listing.id,
            score=1,
            method="new_card",
            status=MATCH_AUTO,
        )
        _sync_product_match(
            db,
            product_id=candidate_id,
            competitor_product_id=listing.id,
            score=match.confidence,
            method=_method_from_reasons(match.reasons),
            status=MATCH_PENDING,
            reasons=match.reasons,
        )
        return
    if match is not None and match.decision == "match":
        _sync_product_match(
            db,
            product_id=product.id,
            competitor_product_id=listing.id,
            score=match.confidence,
            method=match.method or _method_from_reasons(match.reasons),
            status=MATCH_AUTO,
            reasons=match.reasons,
        )
        return
    _sync_product_match(
        db,
        product_id=product.id,
        competitor_product_id=listing.id,
        score=1,
        method="new_card",
        status=MATCH_AUTO,
        reasons=["уверенное сопоставление отсутствует, создана отдельная карточка"],
    )


def upsert_offer(
    db: Session, payload: dict, *, preserve_missing_fields: bool = False,
    catalog_product: Product | None = None, is_demo: bool = False,
) -> OfferUpsertResult:
    parsed = parse_offer_payload(payload)
    store = get_or_create_store(db, parsed)
    existing = db.scalar(
        select(CompetitorOffer).where(
            CompetitorOffer.store_id == store.id,
            CompetitorOffer.external_article == parsed.external_article,
        )
    )
    if catalog_product is not None:
        if existing is not None and existing.product_id != catalog_product.id:
            raise DataValidationError("артикул источника уже связан с другим товаром")
        match = MatchResult(0.93, "match", ["подтверждены модель и параметры каталога"], method="case_catalog")
        return _save_offer(
            db, parsed, store, catalog_product, existing, created_product=False,
            match=match, candidate_id=catalog_product.id, is_demo=is_demo,
            preserve_missing_fields=preserve_missing_fields,
        )
    if existing is not None:
        product = db.get(Product, existing.product_id)
        if product is None or product.merged_into_id is not None:
            product, created_product, match, candidate_id = choose_product(db, parsed)
        else:
            created_product = False
            match = None
            candidate_id = product.id
            _apply_product_fields(db, product, parsed)
        return _save_offer(
            db,
            parsed,
            store,
            product,
            existing,
            created_product=created_product,
            match=match,
            candidate_id=candidate_id,
            preserve_missing_fields=preserve_missing_fields,
        )

    product, created_product, match, candidate_id = choose_product(db, parsed)
    same_store_offer = db.scalar(
        select(CompetitorOffer).where(
            CompetitorOffer.product_id == product.id,
            CompetitorOffer.store_id == store.id,
        )
    )
    return _save_offer(
        db,
        parsed,
        store,
        product,
        same_store_offer,
        created_product=created_product,
        match=match,
        candidate_id=candidate_id,
        preserve_missing_fields=preserve_missing_fields,
    )


def mark_offer_unavailable(
    db: Session, payload: dict, *, record_history: bool = False, catalog_product: Product | None = None,
) -> None:
    """Обновляет наличие, сохраняя последнюю подтверждённую цену."""
    _, _, store_key = canonical_store(payload["store"])
    article = clean_text(payload.get("article"), limit=255)
    name = clean_text(payload.get("product_name"), limit=500)
    if article is None:
        if name is None:
            return
        article = _synthetic_article(name, payload.get("brand"), payload.get("model"))
    existing = db.scalar(
        select(CompetitorOffer)
        .join(Store)
        .where(Store.normalized_name == store_key, CompetitorOffer.external_article == article)
    )
    if existing is None:
        return
    if catalog_product is not None and existing.product_id != catalog_product.id:
        raise DataValidationError("артикул источника уже связан с другим товаром")
    changed = existing.availability_status != "out_of_stock"
    existing.availability_status = "out_of_stock"
    existing.stock_quantity = 0
    existing.updated_at = utcnow()
    existing.collected_at = existing.updated_at
    if changed and record_history:
        _record_history(db, existing, when=existing.updated_at)


def _save_offer(
    db: Session,
    parsed: ParsedOffer,
    store: Store,
    product: Product,
    existing: CompetitorOffer | None,
    *,
    created_product: bool,
    match: MatchResult | None,
    candidate_id: int | None,
    preserve_missing_fields: bool = False,
    is_demo: bool = False,
) -> OfferUpsertResult:
    if store.is_own:
        product.origin = "citilink"
    listing = _sync_competitor_product(db, parsed, store)
    price_changed = False
    created_offer = existing is None
    observed_at = utcnow()
    if existing is None:
        existing = CompetitorOffer(
            product_id=product.id,
            competitor_product_id=listing.id,
            store_id=store.id,
            external_article=parsed.external_article,
            current_price=parsed.current_price,
            old_price=parsed.old_price,
            discount=parsed.discount,
            availability_status=status_from_availability(parsed.availability),
            stock_quantity=parsed.stock_quantity,
            is_demo=is_demo,
            promotion=parsed.promotion,
            promotion_description=parsed.promotion_description,
            product_url=parsed.product_url,
            collected_at=observed_at,
            updated_at=observed_at,
        )
        db.add(existing)
        db.flush()
        _record_history(db, existing, when=observed_at)
        price_changed = True
    else:
        if preserve_missing_fields:
            if parsed.old_price is None:
                parsed.old_price = existing.old_price
                if parsed.discount is None:
                    parsed.discount = (
                        _resolve_discount(parsed.current_price, parsed.old_price, None)
                        if not _same_money(existing.current_price, parsed.current_price)
                        else existing.discount
                    )
            if parsed.promotion is None:
                parsed.promotion = existing.promotion
        price_changed = not _same_money(existing.current_price, parsed.current_price) or not _same_money(
            existing.old_price, parsed.old_price
        )
        availability_changed = parsed.availability is not None and (
            existing.availability_status != status_from_availability(parsed.availability)
        )
        provenance_changed = existing.is_demo != is_demo
        existing.is_demo = is_demo
        existing.product_id = product.id
        existing.competitor_product_id = listing.id
        existing.external_article = parsed.external_article
        existing.current_price = parsed.current_price
        existing.old_price = parsed.old_price
        existing.discount = parsed.discount
        if parsed.availability is not None:
            existing.availability_status = status_from_availability(parsed.availability)
        if parsed.stock_quantity is not None:
            existing.stock_quantity = parsed.stock_quantity
        elif parsed.availability is False:
            existing.stock_quantity = 0
        elif parsed.availability is True and existing.stock_quantity == 0:
            existing.stock_quantity = None
        existing.promotion = parsed.promotion
        if parsed.promotion_description is not None or parsed.promotion is None:
            existing.promotion_description = parsed.promotion_description
        if parsed.product_url:
            existing.product_url = parsed.product_url
        existing.collected_at = observed_at
        existing.updated_at = observed_at
        if price_changed or availability_changed or provenance_changed:
            db.flush()
            _record_history(db, existing, when=observed_at)
    listing.is_demo = is_demo
    _link_match(
        db,
        store=store,
        product=product,
        listing=listing,
        match=match,
        candidate_id=candidate_id,
    )
    status = "created" if created_product else "updated"
    confidence = None
    reasons: list[str] = []
    if match is not None:
        status = match.decision if not created_product else ("review" if match.decision == "review" else "created")
        if match.decision == "match":
            status = "matched"
        confidence = match.confidence
        reasons = match.reasons
    logger.info(
        "предложение сохранено offer=%s product=%s store=%s status=%s",
        existing.id,
        product.id,
        store.name,
        status,
    )
    return OfferUpsertResult(
        offer_id=existing.id,
        product_id=product.id,
        store_id=store.id,
        created_product=created_product,
        created_offer=created_offer,
        price_changed=price_changed,
        match_status=status,
        confidence=confidence,
        candidate_product_id=candidate_id if status == "review" else None,
        reasons=reasons,
    )


def resolve_product(db: Session, product_id: int) -> Product | None:
    product = db.get(Product, product_id)
    seen: set[int] = set()
    while product is not None and product.merged_into_id and product.id not in seen:
        seen.add(product.id)
        product = db.get(Product, product.merged_into_id)
    return product


def _reassign_offer(db: Session, offer: CompetitorOffer, target_id: int) -> None:
    if offer.product_id == target_id:
        return
    conflict = db.scalar(
        select(CompetitorOffer).where(
            CompetitorOffer.product_id == target_id,
            CompetitorOffer.store_id == offer.store_id,
            CompetitorOffer.id != offer.id,
        )
    )
    if conflict is None:
        offer.product_id = target_id
        return
    survivor, loser = (offer, conflict) if offer.updated_at >= conflict.updated_at else (conflict, offer)
    for item in db.scalars(select(PriceHistory).where(PriceHistory.offer_id == loser.id)).all():
        item.offer_id = survivor.id
    db.flush()
    db.delete(loser)
    db.flush()
    survivor.product_id = target_id


def confirm_match(db: Session, match_id: int) -> ProductMatch:
    row = db.get(ProductMatch, match_id)
    if row is None:
        raise LookupError("сопоставление не найдено")
    target = resolve_product(db, row.product_id)
    if target is None or target.merged_into_id is not None:
        raise LookupError("товар не найден")
    offers = list(
        db.scalars(
            select(CompetitorOffer).where(CompetitorOffer.competitor_product_id == row.competitor_product_id)
        ).all()
    )
    for offer in offers:
        _reassign_offer(db, offer, target.id)
    row.product_id = target.id
    row.match_status = MATCH_CONFIRMED
    row.match_method = "manual"
    row.verified_at = utcnow()
    return row


def reject_match(db: Session, match_id: int) -> ProductMatch:
    row = db.get(ProductMatch, match_id)
    if row is None:
        raise LookupError("сопоставление не найдено")
    row.match_status = MATCH_REJECTED
    row.verified_at = utcnow()
    return row


def merge_products(db: Session, source: Product, target: Product) -> None:
    if source.id == target.id:
        return
    if source.merged_into_id is not None:
        return
    offers = list(db.scalars(select(CompetitorOffer).where(CompetitorOffer.product_id == source.id)).all())
    for offer in offers:
        _reassign_offer(db, offer, target.id)
    source.merged_into_id = target.id
    source.updated_at = utcnow()
    matches = list(db.scalars(select(ProductMatch).where(ProductMatch.product_id == source.id)).all())
    for item in matches:
        conflict = db.scalar(
            select(ProductMatch).where(
                ProductMatch.product_id == target.id,
                ProductMatch.competitor_product_id == item.competitor_product_id,
            )
        )
        if conflict is None:
            item.product_id = target.id
            continue
        if item.match_score > conflict.match_score and conflict.match_status not in LOCKED_MATCH_STATUSES:
            conflict.match_score = item.match_score
            conflict.match_method = item.match_method
            conflict.match_status = item.match_status
            conflict.reasons = item.reasons
        db.delete(item)
    reviews = db.scalars(
        select(MatchReview).where(
            MatchReview.status == "pending",
            or_(
                MatchReview.product_id.in_([source.id, target.id]),
                MatchReview.candidate_product_id.in_([source.id, target.id]),
            ),
        )
    ).all()
    for review in reviews:
        review.status = "merged"


def match_all(db: Session) -> dict:
    products = active_products(db)
    merged_identities = _merged_identities(db)
    identities = {product.id: [identity_from_product(product), *merged_identities.get(product.id, [])]
                  for product in products}
    pairs: list[tuple[float, int, int]] = []
    eligible = {product.id: set() for product in products}
    for index, left in enumerate(products):
        for right in products[index + 1 :]:
            result = score_products(identities[left.id][0], identities[right.id][0])
            if result.decision == "match":
                if all(score_products(a, b).decision == "match" for a in identities[left.id] for b in identities[right.id]):
                    pairs.append((result.confidence, left.id, right.id))
                    eligible[left.id].add(right.id)
                    eligible[right.id].add(left.id)
                else:
                    _ensure_review(db, left.id, right.id, MatchResult(
                        0.74, "review", ["различаются характеристики ранее объединённых карточек"],
                    ))
            elif result.decision == "review":
                _ensure_review(db, left.id, right.id, result)

    parent = {product.id: product.id for product in products}
    groups = {product.id: {product.id} for product in products}

    def find(item: int) -> int:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    for _confidence, left_id, right_id in sorted(pairs, reverse=True):
        left_root = find(left_id)
        right_root = find(right_id)
        if left_root == right_root:
            continue
        canonical = min(left_root, right_root)
        other = max(left_root, right_root)
        if not all(groups[other] <= eligible[member] for member in groups[canonical]):
            continue
        parent[other] = canonical
        groups[canonical].update(groups.pop(other))

    merged: list[dict] = []
    for ids in groups.values():
        ordered = sorted(ids)
        canonical_id = ordered[0]
        canonical = db.get(Product, canonical_id)
        if canonical is None:
            continue
        for other_id in ordered[1:]:
            source = db.get(Product, other_id)
            if source is None or source.merged_into_id is not None:
                continue
            merge_products(db, source, canonical)
            merged.append({"source_id": source.id, "target_id": canonical.id})

    pending = list(
        db.scalars(select(MatchReview).where(MatchReview.status == "pending").order_by(MatchReview.id)).all()
    )
    return {
        "checked": len(products),
        "merged": merged,
        "pending": [
            {
                "id": item.id,
                "product_id": item.product_id,
                "candidate_product_id": item.candidate_product_id,
                "confidence": float(item.confidence),
                "reasons": item.reasons,
                "status": item.status,
            }
            for item in pending
        ],
    }


def product_offers(db: Session, product_id: int) -> list[CompetitorOffer]:
    return list(
        db.scalars(
            select(CompetitorOffer)
            .where(CompetitorOffer.product_id == product_id)
            .options(selectinload(CompetitorOffer.store))
            .order_by(CompetitorOffer.current_price)
        ).all()
    )


def product_history(db: Session, product_id: int) -> list[PriceHistory]:
    return list(
        db.scalars(
            select(PriceHistory)
            .join(CompetitorOffer, PriceHistory.offer_id == CompetitorOffer.id)
            .where(CompetitorOffer.product_id == product_id)
            .options(selectinload(PriceHistory.offer).selectinload(CompetitorOffer.store))
            .order_by(PriceHistory.recorded_at, PriceHistory.id)
        ).all()
    )
