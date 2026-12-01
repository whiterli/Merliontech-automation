"""Сбор карточек с витрин и запись через существующий upsert_offer."""

import argparse
import json
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from time import monotonic

import httpx
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import CollectionProductSettings, get_settings
from app.database import SessionLocal, ensure_schema
from app.logging_config import setup_logging
from app.models import MATCH_CONFIRMED, MATCH_REJECTED, CollectionLog, Product, Store, utcnow
from app.parsers.base import CatalogQuery, Listing, SourceError, SourceLimitation
from app.parsers.http import PageFetcher
from app.parsers.registry import limitation_by_key, parser_by_key, unavailable_sources, working_parsers
from app.parsers.selection import choose_listing
from app.services.case_catalog import case_queries, evaluate_case, seed_case_catalog
from app.services.case_review import stage_review, was_rejected
from app.services.crud import mark_prices_demonstrative
from app.services.normalization import DataValidationError, canonical_store, parse_price
from app.services.offers import mark_offer_unavailable, upsert_offer
from app.services.parsers import CollectionSource, ProductCollection, ProductParser, ProductTarget
from app.services.seed import load_citilink_payloads, seed_citilink

logger = logging.getLogger(__name__)
OUTCOMES = ("success", "not_found", "unavailable", "site_error", "parse_error", "save_error")
ERROR_OUTCOMES = ("site_error", "parse_error", "save_error")
MAX_ERROR_DETAILS = 10


def catalog_queries() -> list[CatalogQuery]:
    if not get_settings().legacy_demo_catalog:
        return case_queries()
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
        "promotion_description": listing.promotion_description,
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
    started_at: datetime | None = None,
    duration_ms: int | None = None,
    checked: int | None = None,
    outcomes: dict | None = None,
    is_demo: bool = False,
) -> int:
    row = CollectionLog(
        store_id=store.id,
        source=store.name,
        started_at=started_at or utcnow(),
        finished_at=utcnow(),
        status=status,
        products_found=found,
        products_updated=updated,
        errors_count=errors,
        error_message=(message or None),
        checked_count=checked if checked is not None else found + errors,
        found_count=found,
        error_count=errors,
        error_text=(message or None),
        duration_ms=duration_ms,
        outcome_counts=outcomes or {},
        is_demo=is_demo,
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
    started_at, started = utcnow(), monotonic()
    store = ensure_store(db, parser.store_name)
    found_rows: list[dict] = []
    not_found: list[str] = []
    errors: list[str] = []
    updated = 0
    is_demo = getattr(parser, "is_demo", False)
    case_mode = not get_settings().legacy_demo_catalog
    targets = getattr(parser, "targets", None)
    category = getattr(parser, "category", None)
    queries = [
        query for query in queries
        if (targets is None or query.article in targets) and (category is None or query.category == category)
    ]
    if targets is not None:
        order = {article: index for index, article in enumerate(targets)}
        queries.sort(key=lambda query: order[query.article])
    outcomes = dict.fromkeys(OUTCOMES + ("skipped", "review", "rejected"), 0)
    for index, query in enumerate(queries):
        label = _label(query)
        try:
            listings = parser.search(query)
        except SourceError as exc:
            errors.append(f"{label}: {exc}")
            outcomes["site_error"] += 1
            if exc.abort_source:
                outcomes["skipped"] = len(queries) - index - 1
                break
            continue
        review = []
        if case_mode:
            evaluated = [(item, *evaluate_case(query, item)) for item in listings]
            matches = [item for item, accepted, _ in evaluated if accepted]
            if matches:
                listing = choose_listing(query, matches) if len(matches) > 1 else matches[0]
            else:
                listing, review = next(((item, reasons) for item, _, reasons in evaluated if reasons), (None, []))
        else:
            listing = choose_listing(query, listings)
        if listing is None:
            not_found.append(label)
            if listings and case_mode:
                errors.append(f"{label}: отличающаяся или неподтверждённая комплектация")
                outcomes["parse_error"] += 1
            else:
                outcomes["not_found"] += 1
            continue
        try:
            with db.begin_nested():
                target = db.scalar(select(Product).where(
                    Product.article == query.article, Product.merged_into_id.is_(None)
                )) if case_mode else None
                if case_mode and target is None:
                    raise DataValidationError(f"{label}: отсутствует эталонная карточка")
                payload = _payload(query, listing)
                observed = listing.observed_at or utcnow()
                if target is not None and was_rejected(db, target.id, store.id, listing.article):
                    outcomes["rejected"] += 1
                    continue
                if listing.current_price is None and listing.availability is False:
                    if not review:
                        mark_offer_unavailable(db, payload, record_history=case_mode)
                    outcomes["unavailable"] += 1
                    continue
                if review:
                    decision = stage_review(db, target, payload, review, observed)
                    if decision != MATCH_CONFIRMED:
                        outcome = "rejected" if decision == MATCH_REJECTED else "review"
                        outcomes[outcome] += 1
                        if outcome == "review":
                            errors.append(f"{label}: ручная проверка — {' '.join(review)}")
                        continue
                saved = upsert_offer(
                    db, payload, catalog_product=target, is_demo=is_demo,
                    observed_at=observed, record_observation=case_mode and not is_demo,
                )
                db.flush()
        except (DataValidationError, SQLAlchemyError) as exc:
            errors.append(f"{label}: {exc.__class__.__name__}")
            outcomes["save_error" if isinstance(exc, SQLAlchemyError) else "parse_error"] += 1
            logger.exception("не удалось сохранить карточку %s из %s", label, parser.store_name)
            continue
        updated += int(not saved.created_offer)
        outcomes["success"] += 1
        found_rows.append({
            "query_article": query.article, "product_name": listing.product_name,
            "article": listing.article, "price": float(parse_price(listing.current_price, required=True)),
            "url": listing.product_url or None, "offer_id": saved.offer_id,
            "product_id": saved.product_id, "created_offer": saved.created_offer,
            "match_status": saved.match_status,
        })
    status = "success"
    if errors and not found_rows and not outcomes["unavailable"]:
        status = "failed"
    elif errors or not_found or outcomes["unavailable"] or outcomes["rejected"]:
        status = "partial"
    message = _clip(
        errors[:MAX_ERROR_DETAILS] + ([f"не найдено: {', '.join(not_found)}"] if not_found else [])
    )
    log_id = _finish_log(
        db, store, status=status, found=len(found_rows), updated=updated,
        errors=len(errors), message=message, started_at=started_at,
        checked=len(queries) - outcomes["skipped"], outcomes=outcomes,
        duration_ms=round((monotonic() - started) * 1000), is_demo=is_demo,
    )
    if is_demo and found_rows:
        mark_prices_demonstrative(db)
    db.commit()
    return {
        "key": parser.key, "store": store.name, "status": status, "is_demo": is_demo,
        "products_requested": len(queries), "products_found": len(found_rows),
        "offers_saved": len(found_rows), "offers_updated": updated, "not_found": not_found,
        "errors": errors, "limitation": None, "log_id": log_id, "offers": found_rows,
    }

def collect_prices(db: Session, sources: list[str] | None = None, fetcher=None) -> dict:
    """Собирает 14 товаров Ситилинка. Повторный запуск обновляет те же предложения."""
    requested = None if not sources else [item.strip().lower() for item in sources if item.strip()]
    queries = catalog_queries()
    own_fetcher = fetcher is None
    if own_fetcher:
        fetcher = PageFetcher()
    report: list[dict] = []
    selected = []
    try:
        parsers = working_parsers(fetcher)
        selected = parsers if requested is None else [parser_by_key(fetcher, key) for key in requested]
        live = [parser for parser in selected if parser is not None]
        for parser in live:
            try:
                report.append(_collect_parser(db, parser, queries))
            except Exception as exc:
                # Падение одного источника не останавливает остальные.
                db.rollback()
                logger.exception("источник %s завершился непредвиденной ошибкой", parser.store_name)
                failure = _empty_source(
                    parser.key,
                    parser.store_name,
                    status="failed",
                    limitation=f"внутренняя ошибка сборщика: {exc.__class__.__name__}",
                )
                try:
                    store = ensure_store(db, parser.store_name)
                    failure["log_id"] = _finish_log(
                        db,
                        store,
                        status="failed",
                        found=0,
                        updated=0,
                        errors=1,
                        message=failure["limitation"],
                    )
                    db.commit()
                except SQLAlchemyError:
                    db.rollback()
                    logger.exception("не удалось записать журнал падения источника %s", parser.store_name)
                report.append(failure)
        limitations = unavailable_sources() if requested is None else []
        if requested is not None:
            limitations = [item for key in requested if (item := limitation_by_key(key)) is not None]
        for item in limitations:
            report.append(_record_limitation(db, item))
        if requested is not None:
            known = {parser.key for parser in parsers}
            known.update(item.key for item in unavailable_sources())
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
        for parser in selected:
            if close := getattr(parser, "close", None):
                try:
                    close()
                except Exception:
                    logger.exception("не удалось закрыть адаптер %s", parser.key)
        if own_fetcher:
            fetcher.close()
    return {"sources": report}


@dataclass
class CollectionRun:
    source: str
    started_at: datetime
    finished_at: datetime | None = None
    status: str = "success"
    checked_count: int = 0
    found_count: int = 0
    error_count: int = 0
    error_text: str | None = None
    duration_ms: int = 0
    outcome_counts: dict[str, int] = field(default_factory=lambda: dict.fromkeys(OUTCOMES, 0))
    id: int | None = None
    log_error: str | None = None


def _save_product(result: ProductCollection, source: str, session_factory: Callable[[], Session]) -> ProductCollection:
    if result.status == "success" and result.payload is None:
        return ProductCollection("parse_error", "partial_data", "Предложение не содержит данных")
    if result.status not in {"success", "unavailable"} or result.payload is None:
        return result
    if not isinstance(result.payload, dict):
        return ProductCollection("parse_error", "invalid_offer", "Предложение не прошло проверку")
    payload = {**result.payload, "store": source}
    try:
        with session_factory() as db, db.begin():
            if result.status == "unavailable":
                mark_offer_unavailable(db, payload)
            else:
                upsert_offer(db, payload, preserve_missing_fields=True)
    except DataValidationError:
        return ProductCollection("parse_error", "invalid_offer", "Предложение не прошло проверку")
    except SQLAlchemyError:
        logger.exception("ошибка сохранения предложения источника %s", source)
        return ProductCollection("save_error", "database_error", "Не удалось сохранить данные товара в БД")
    except Exception:
        logger.exception("непредвиденная ошибка сохранения предложения источника %s", source)
        return ProductCollection("save_error", "save_failure", "Не удалось сохранить данные товара")
    return result


def _persist_run(run: CollectionRun, session_factory: Callable[[], Session]) -> None:
    try:
        with session_factory() as db, db.begin():
            record = CollectionLog(
                source=run.source,
                started_at=run.started_at,
                finished_at=run.finished_at,
                status=run.status,
                products_found=run.found_count,
                products_updated=0,
                errors_count=run.error_count,
                error_message=run.error_text,
                checked_count=run.checked_count,
                found_count=run.found_count,
                error_count=run.error_count,
                error_text=run.error_text,
                duration_ms=run.duration_ms,
                outcome_counts=run.outcome_counts,
                is_demo=False,
            )
            db.add(record)
            db.flush()
            record_id = record.id
        run.id = record_id
    except Exception:
        run.log_error = "Не удалось записать журнал сбора в БД"
        logger.exception(
            "%s: источник=%s, начало=%s, окончание=%s, статус=%s, проверено=%d, "
            "найдено=%d, ошибок=%d, длительность_мс=%d, исходы=%s, детали=%s",
            run.log_error,
            run.source,
            run.started_at,
            run.finished_at,
            run.status,
            run.checked_count,
            run.found_count,
            run.error_count,
            run.duration_ms,
            run.outcome_counts,
            run.error_text,
        )


def _collect_source(source: CollectionSource, parser: ProductParser, session_factory: Callable[[], Session]) -> CollectionRun:
    started = monotonic()
    run = CollectionRun(source=source.name, started_at=utcnow())
    details: list[str] = []
    for index, target in enumerate(source.products, start=1):
        try:
            observed = parser.collect(source.name, target)
            if observed.status not in OUTCOMES:
                raise ValueError(f"Неизвестный исход парсера: {observed.status}")
        except Exception:
            logger.exception("ошибка парсера: источник=%s, товар=%d", source.name, index)
            observed = ProductCollection("parse_error", "parser_failure", "Внутренняя ошибка парсера")
        result = _save_product(observed, source.name, session_factory)
        run.checked_count += 1
        if observed.status == "success" and result.status != "parse_error":
            run.found_count += 1
        run.outcome_counts[result.status] += 1
        if result.status in ERROR_OUTCOMES:
            run.error_count += 1
            if len(details) < MAX_ERROR_DETAILS:
                message = (result.message or result.status)[:500]
                details.append(f"Товар {index}: {result.code or result.status} — {message}")
        if observed.abort_source:
            skipped = len(source.products) - index
            if skipped:
                details.append(f"Оставшиеся товары источника пропущены: {skipped}")
            break
    if run.error_count:
        run.status = "failed" if run.error_count == run.checked_count else "partial"
    if run.error_count > MAX_ERROR_DETAILS:
        details.append(f"Скрыто сообщений об ошибках: {run.error_count - MAX_ERROR_DETAILS}")
    run.error_text = "\n".join(details) or None
    run.finished_at = utcnow()
    run.duration_ms = round((monotonic() - started) * 1000)
    _persist_run(run, session_factory)
    return run


def collect_sources(
    sources: Iterable[CollectionSource],
    parser: ProductParser,
    *,
    session_factory: Callable[[], Session] = SessionLocal,
) -> list[CollectionRun]:
    return [_collect_source(source, parser, session_factory) for source in sources]


def collect_configured_sources() -> list[CollectionRun]:
    sources = [
        CollectionSource(
            name,
            tuple(
                ProductTarget(str(item.url), item.article)
                if isinstance(item, CollectionProductSettings)
                else ProductTarget(str(item))
                for item in products
            ),
        )
        for name, products in get_settings().collection_sources.items()
    ]
    with httpx.Client(follow_redirects=True, max_redirects=5) as client:
        return collect_sources(sources, ProductParser(client))


def main() -> None:
    parser = argparse.ArgumentParser(description="Сбор публичных цен конкурентов по 14 товарам Ситилинка")
    parser.add_argument(
        "--sources",
        default="",
        help="Ключи через запятую, например compday,mvideo. Пусто — полный список источников.",
    )
    args = parser.parse_args()
    settings = get_settings()
    setup_logging(settings.log_level)
    ensure_schema()
    if settings.collection_sources and not args.sources:
        completed = collect_configured_sources()
        if not completed:
            logger.warning("Источники сбора не настроены в COLLECTION_SOURCES")
        raise SystemExit(int(not completed or any(run.status != "success" or run.log_error for run in completed)))
    from app.services.collection_lock import database_collection_lock

    with SessionLocal() as db, database_collection_lock(db):
        if not settings.legacy_demo_catalog:
            seed_case_catalog(db)
            db.commit()
        elif (db.scalar(select(func.count()).select_from(Product)) or 0) == 0:
            seed_citilink(db)
            db.commit()
        selected = [item.strip() for item in args.sources.split(",") if item.strip()] or None
        result = collect_prices(db, sources=selected)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
