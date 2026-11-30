"""Сбор карточек с витрин и запись через существующий upsert_offer."""

import argparse
import json
import logging

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal, ensure_schema
from app.logging_config import setup_logging
from app.models import CollectionLog, Product, Store, utcnow
from app.parsers.base import CatalogQuery, Listing, SourceError, SourceLimitation
from app.parsers.http import PageFetcher
from app.parsers.registry import UNAVAILABLE_SOURCES, limitation_by_key, parser_by_key, working_parsers
from app.parsers.selection import choose_listing
from app.services.normalization import DataValidationError, canonical_store, parse_price
from app.services.offers import upsert_offer
from app.services.seed import load_citilink_payloads, seed_citilink

logger = logging.getLogger(__name__)


def catalog_queries() -> list[CatalogQuery]:
    queries: list[CatalogQuery] = []
    for item in load_citilink_payloads():
        queries.append(
            CatalogQuery(
                product_name=item["product_name"],
                brand=item.get("brand"),
                model=item.get("model"),
                article=item.get("article"),
                category=item.get("category"),
                specifications=item.get("specifications") or {},
            )
        )
    return queries


def ensure_store(db: Session, raw_name: str) -> Store:
    name, website, key = canonical_store(raw_name)
    store = db.scalar(select(Store).where(Store.normalized_name == key))
    if store is None:
        store = Store(name=name, website=website, normalized_name=key, is_active=True, is_own=False)
        db.add(store)
        db.flush()
        return store
    if store.website is None and website is not None:
        store.website = website
    return store


def _label(query: CatalogQuery) -> str:
    return query.article or query.product_name


def _payload(query: CatalogQuery, listing: Listing) -> dict:
    return {
        "product_name": listing.product_name,
        "brand": query.brand,
        "model": query.model,
        "article": listing.article,
        "category": query.category,
        "description": listing.description,
        "image_url": listing.image_url,
        "specifications": listing.specifications,
        "store": listing.store,
        "product_url": listing.product_url,
        "current_price": listing.current_price,
        "old_price": listing.old_price,
        "discount": listing.discount,
        "availability": listing.availability,
        "promotion": listing.promotion,
    }


def _empty_source(key: str, store: str, *, status: str, limitation: str | None = None) -> dict:
    return {
        "key": key,
        "store": store,
        "status": status,
        "products_requested": 0,
        "products_found": 0,
        "offers_saved": 0,
        "offers_updated": 0,
        "not_found": [],
        "errors": [],
        "limitation": limitation,
        "offers": [],
    }


def _finish_log(
    db: Session,
    store: Store,
    *,
    status: str,
    found: int,
    updated: int,
    errors: int,
    message: str | None,
) -> int:
    row = CollectionLog(
        store_id=store.id,
        started_at=utcnow(),
        finished_at=utcnow(),
        status=status,
        products_found=found,
        products_updated=updated,
        errors_count=errors,
        error_message=(message or None),
        is_demo=False,
    )
    db.add(row)
    db.flush()
    return row.id


def _clip(parts: list[str]) -> str | None:
    text = "; ".join(part for part in parts if part)
    if not text:
        return None
    return text[:4000]


def _record_limitation(db: Session, item: SourceLimitation) -> dict:
    store = ensure_store(db, item.store_name)
    log_id = _finish_log(
        db,
        store,
        status="failed",
        found=0,
        updated=0,
        errors=1,
        message=item.reason,
    )
    db.commit()
    result = _empty_source(item.key, store.name, status="failed", limitation=item.reason)
    result["log_id"] = log_id
    return result


def _collect_parser(db: Session, parser, queries: list[CatalogQuery]) -> dict:
    store = ensure_store(db, parser.store_name)
    found_rows: list[dict] = []
    not_found: list[str] = []
    errors: list[str] = []
    updated = 0
    stopped = False
    for query in queries:
        label = _label(query)
        if stopped:
            not_found.append(label)
            continue
        try:
            listings = parser.search(query)
        except SourceError as exc:
            errors.append(f"{label}: {exc}")
            not_found.append(label)
            stopped = True
            continue
        listing = choose_listing(query, listings)
        if listing is None:
            not_found.append(label)
            logger.info("нет подходящей карточки %s в %s", label, parser.store_name)
            continue
        try:
            with db.begin_nested():
                saved = upsert_offer(db, _payload(query, listing))
                db.flush()
        except (DataValidationError, IntegrityError, SQLAlchemyError) as exc:
            errors.append(f"{label}: {exc.__class__.__name__}")
            not_found.append(label)
            logger.exception("не удалось сохранить карточку %s из %s", label, parser.store_name)
            continue
        if not saved.created_offer:
            updated += 1
        found_rows.append(
            {
                "query_article": query.article,
                "product_name": listing.product_name,
                "article": listing.article,
                "price": float(parse_price(listing.current_price, required=True)),
                "url": listing.product_url,
                "offer_id": saved.offer_id,
                "product_id": saved.product_id,
                "created_offer": saved.created_offer,
                "match_status": saved.match_status,
            }
        )
    if not_found and found_rows:
        status = "partial"
    elif errors and not found_rows:
        status = "failed"
    elif not_found:
        status = "partial"
    else:
        status = "success"
    message = _clip(
        ([errors[0]] if errors else [])
        + ([f"не найдено: {', '.join(not_found)}"] if not_found else [])
    )
    log_id = _finish_log(
        db,
        store,
        status=status,
        found=len(found_rows),
        updated=updated,
        errors=len(not_found),
        message=message,
    )
    db.commit()
    return {
        "key": parser.key,
        "store": store.name,
        "status": status,
        "products_requested": len(queries),
        "products_found": len(found_rows),
        "offers_saved": len(found_rows),
        "offers_updated": updated,
        "not_found": not_found,
        "errors": errors,
        "limitation": None,
        "log_id": log_id,
        "offers": found_rows,
    }


def collect_prices(db: Session, sources: list[str] | None = None, fetcher=None) -> dict:
    """Собирает 14 товаров Ситилинка. Повторный запуск обновляет те же предложения."""
    requested = None if not sources else [item.strip().lower() for item in sources if item.strip()]
    queries = catalog_queries()
    own_fetcher = fetcher is None
    if own_fetcher:
        fetcher = PageFetcher()
    report: list[dict] = []
    try:
        parsers = working_parsers(fetcher)
        selected = parsers if requested is None else [parser_by_key(fetcher, key) for key in requested]
        live = [parser for parser in selected if parser is not None]
        for parser in live:
            report.append(_collect_parser(db, parser, queries))
        limitations = UNAVAILABLE_SOURCES if requested is None else []
        if requested is not None:
            limitations = [item for key in requested if (item := limitation_by_key(key)) is not None]
        for item in limitations:
            report.append(_record_limitation(db, item))
        if requested is not None:
            known = {parser.key for parser in parsers}
            known.update(item.key for item in UNAVAILABLE_SOURCES)
            for key in requested:
                if key not in known:
                    report.append(
                        _empty_source(
                            key,
                            key,
                            status="failed",
                            limitation=f"неизвестный источник {key}",
                        )
                    )
    finally:
        if own_fetcher:
            fetcher.close()
    return {"sources": report}


def main() -> None:
    parser = argparse.ArgumentParser(description="Сбор публичных цен конкурентов по 14 товарам Ситилинка")
    parser.add_argument(
        "--sources",
        default="",
        help="Ключи через запятую: eldorado, compday. Пусто — рабочие источники и журнал недоступных.",
    )
    args = parser.parse_args()
    setup_logging(get_settings().log_level)
    ensure_schema()
    db = SessionLocal()
    try:
        if (db.scalar(select(func.count()).select_from(Product)) or 0) == 0:
            seed_citilink(db)
            db.commit()
        selected = [item.strip() for item in args.sources.split(",") if item.strip()] or None
        result = collect_prices(db, sources=selected)
    finally:
        db.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
