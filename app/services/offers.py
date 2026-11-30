"""Приём предложений конкурентов, история цен и пакетное сопоставление."""

import logging
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import CompetitorOffer, MatchReview, PriceHistory, Product, Store, utcnow
from app.services.matching import MatchResult, ProductIdentity, score_products
from app.services.normalization import (
    DataValidationError,
    build_search_text,
    canonical_store,
    clean_text,
    normalize_article,
    parse_availability,
    parse_discount,
    parse_price,
    parse_specifications,
)

logger = logging.getLogger(__name__)


@dataclass
class ParsedOffer:
    product_name: str
    brand: str | None
    model: str | None
    article: str | None
    category: str | None
    specifications: dict
    store_name: str
    store_website: str | None
    store_key: str
    external_article: str
    current_price: Decimal
    old_price: Decimal | None
    discount: Decimal | None
    availability: bool | None
    promotion: str | None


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
        promotion = clean_text(payload.get("promotion"), limit=255)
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
        specifications=specifications,
        store_name=store_name,
        store_website=website,
        store_key=store_key,
        external_article=external_article,
        current_price=current_price,
        old_price=old_price,
        discount=discount,
        availability=availability,
        promotion=promotion,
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
    )


def identity_from_product(product: Product) -> ProductIdentity:
    return ProductIdentity(
        name=product.name,
        brand=product.brand,
        model=product.model,
        article=product.article,
        specifications=product.specifications or {},
    )


def _apply_product_fields(product: Product, parsed: ParsedOffer) -> None:
    if not product.name:
        product.name = parsed.product_name
    product.brand = product.brand or parsed.brand
    product.model = product.model or parsed.model
    product.article = product.article or parsed.article
    product.category = product.category or parsed.category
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


def _new_product(parsed: ParsedOffer) -> Product:
    product = Product(
        name=parsed.product_name,
        brand=parsed.brand,
        model=parsed.model,
        article=parsed.article,
        category=parsed.category,
        specifications=parsed.specifications,
        normalized_article=normalize_article(parsed.article),
        search_text=build_search_text(
            parsed.product_name,
            parsed.brand,
            parsed.model,
            parsed.article,
            parsed.category,
        ),
    )
    return product


def active_products(db: Session) -> list[Product]:
    return list(
        db.scalars(
            select(Product)
            .where(Product.merged_into_id.is_(None))
            .order_by(Product.id)
        ).all()
    )


def get_or_create_store(db: Session, parsed: ParsedOffer) -> Store:
    store = db.scalar(select(Store).where(Store.normalized_name == parsed.store_key))
    if store is not None:
        return store
    store = Store(
        name=parsed.store_name,
        website=parsed.store_website,
        normalized_name=parsed.store_key,
    )
    db.add(store)
    db.flush()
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
    best: MatchResult | None = None
    best_product: Product | None = None
    for product in active_products(db):
        result = score_products(incoming, identity_from_product(product))
        if best is None or result.confidence > best.confidence:
            best = result
            best_product = product
    if best is not None and best.decision == "match" and best_product is not None:
        _apply_product_fields(best_product, parsed)
        return best_product, False, best, best_product.id
    created = _new_product(parsed)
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


def _record_history(
    db: Session,
    offer: CompetitorOffer,
    *,
    when: datetime | None = None,
) -> None:
    db.add(
        PriceHistory(
            offer_id=offer.id,
            price=offer.current_price,
            old_price=offer.old_price,
            recorded_at=when or utcnow(),
        )
    )


def upsert_offer(db: Session, payload: dict) -> OfferUpsertResult:
    parsed = parse_offer_payload(payload)
    store = get_or_create_store(db, parsed)
    existing = db.scalar(
        select(CompetitorOffer).where(
            CompetitorOffer.store_id == store.id,
            CompetitorOffer.external_article == parsed.external_article,
        )
    )
    if existing is not None:
        product = db.get(Product, existing.product_id)
        if product is None or product.merged_into_id is not None:
            product, created_product, match, candidate_id = choose_product(db, parsed)
        else:
            created_product = False
            match = None
            candidate_id = product.id
            _apply_product_fields(product, parsed)
        return _save_offer(
            db,
            parsed,
            store,
            product,
            existing,
            created_product=created_product,
            match=match,
            candidate_id=candidate_id,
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
    )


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
) -> OfferUpsertResult:
    price_changed = False
    created_offer = existing is None
    if existing is None:
        existing = CompetitorOffer(
            product_id=product.id,
            store_id=store.id,
            external_article=parsed.external_article,
            current_price=parsed.current_price,
            old_price=parsed.old_price,
            discount=parsed.discount,
            availability=parsed.availability,
            promotion=parsed.promotion,
            updated_at=utcnow(),
        )
        db.add(existing)
        db.flush()
        _record_history(db, existing)
        price_changed = True
    else:
        price_changed = not _same_money(existing.current_price, parsed.current_price) or not _same_money(
            existing.old_price, parsed.old_price
        )
        existing.product_id = product.id
        existing.external_article = parsed.external_article
        existing.current_price = parsed.current_price
        existing.old_price = parsed.old_price
        existing.discount = parsed.discount
        if parsed.availability is not None:
            existing.availability = parsed.availability
        existing.promotion = parsed.promotion
        existing.updated_at = utcnow()
        if price_changed:
            db.flush()
            _record_history(db, existing)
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


def merge_products(db: Session, source: Product, target: Product) -> None:
    if source.id == target.id:
        return
    if source.merged_into_id is not None:
        return
    offers = list(db.scalars(select(CompetitorOffer).where(CompetitorOffer.product_id == source.id)).all())
    for offer in offers:
        current = db.scalar(
            select(CompetitorOffer).where(
                CompetitorOffer.product_id == target.id,
                CompetitorOffer.store_id == offer.store_id,
            )
        )
        if current is None:
            offer.product_id = target.id
            continue
        survivor, loser = (offer, current) if offer.updated_at >= current.updated_at else (current, offer)
        histories = list(
            db.scalars(select(PriceHistory).where(PriceHistory.offer_id == loser.id)).all()
        )
        for item in histories:
            item.offer_id = survivor.id
        db.delete(loser)
        db.flush()
        survivor.product_id = target.id
    source.merged_into_id = target.id
    source.updated_at = utcnow()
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
    pairs: list[tuple[float, int, int]] = []
    for index, left in enumerate(products):
        for right in products[index + 1 :]:
            result = score_products(identity_from_product(left), identity_from_product(right))
            if result.decision == "match":
                pairs.append((result.confidence, left.id, right.id))
            elif result.decision == "review":
                _ensure_review(db, left.id, right.id, result)

    parent = {product.id: product.id for product in products}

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
        parent[other] = canonical

    groups: dict[int, list[int]] = {}
    for product in products:
        groups.setdefault(find(product.id), []).append(product.id)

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
