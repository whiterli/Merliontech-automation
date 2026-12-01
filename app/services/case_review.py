"""Ручная проверка карточек, отличающихся от эталона по характеристикам."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import MATCH_CONFIRMED, MATCH_PENDING, MATCH_REJECTED, CompetitorProduct, Product, ProductMatch
from app.services.offers import _sync_competitor_product, _sync_product_match, get_or_create_store, parse_offer_payload


def stage_review(db: Session, target: Product, payload: dict, reasons: list[str], observed_at) -> str:
    parsed = parse_offer_payload(payload)
    store = get_or_create_store(db, parsed)
    candidate = _sync_competitor_product(db, parsed, store)
    row = _sync_product_match(
        db, product_id=target.id, competitor_product_id=candidate.id,
        score=0.74, method="case_review", status=MATCH_PENDING,
    )
    if row.match_status == MATCH_REJECTED:
        return MATCH_REJECTED
    previous = row.review_evidence or {}
    if row.match_status == MATCH_CONFIRMED and previous.get("reasons") == reasons:
        return MATCH_CONFIRMED
    row.match_status = MATCH_PENDING
    row.match_method = "case_review"
    row.verified_at = None
    row.review_evidence = {
        "payload": payload, "reasons": reasons, "observed_at": observed_at.isoformat(),
    }
    return MATCH_PENDING


def was_rejected(db: Session, target_id: int, store_id: int, article: str) -> bool:
    return db.scalar(
        select(ProductMatch.id).join(CompetitorProduct)
        .where(
            ProductMatch.product_id == target_id,
            ProductMatch.match_status == MATCH_REJECTED,
            CompetitorProduct.store_id == store_id,
            CompetitorProduct.article == article,
        )
    ) is not None
