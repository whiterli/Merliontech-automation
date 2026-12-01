"""Импорт архивных наблюдений М.Видео без изменения текущей цены."""

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from app.database import SessionLocal, ensure_schema
from app.models import CompetitorOffer, PriceHistory, Product, Store, status_from_availability
from app.parsers.base import Listing
from app.parsers.catalog_retail import MVIDEO, MvideoCards
from app.services.case_catalog import case_queries, fits_case
from app.services.collection_lock import database_collection_lock
from app.services.normalization import parse_price
from app.services.offers import _resolve_discount


def import_history(path: Path) -> int:
    records = json.loads(path.read_text(encoding="utf-8-sig"))
    catalog = {MvideoCards.targets[query.article]: query for query in case_queries()
               if query.article in MvideoCards.targets}
    written = 0
    with SessionLocal() as db, database_collection_lock(db), db.begin():
        for row in records:
            url = row["url"]
            sku = url.rsplit("/", 1)[-1]
            query = catalog.get(sku)
            if query is None or url != f"{MVIDEO}/products/{sku}" or row["current"] is None:
                continue
            listing = Listing(row["name"], sku, row["current"], url, "М.Видео",
                              specifications=row["specs"])
            if not fits_case(query, listing):
                continue
            observed_at = datetime.fromisoformat(row["observed_at"])
            if observed_at.tzinfo is None:
                raise ValueError(f"{sku}: в архивном наблюдении нужен часовой пояс")
            offer = db.scalar(
                select(CompetitorOffer).join(Product).join(Store)
                .where(Product.article == query.article, Store.name == "М.Видео",
                       CompetitorOffer.external_article == sku, CompetitorOffer.is_demo.is_(False))
            )
            if offer is None:
                continue
            latest = offer.collected_at
            if latest.tzinfo is None:
                latest = latest.replace(tzinfo=timezone.utc)
            if observed_at >= latest or db.scalar(
                select(PriceHistory.id).where(PriceHistory.offer_id == offer.id,
                                             PriceHistory.recorded_at == observed_at)
            ) is not None:
                continue
            current = parse_price(row["current"], required=True)
            old = parse_price(row.get("old"), required=False)
            availability = {"orderable": True, "out_of_stock": False}.get(row["availability"])
            db.add(PriceHistory(
                offer_id=offer.id, price=current, old_price=old,
                discount_percent=_resolve_discount(current, old, None),
                availability_status=status_from_availability(availability),
                is_demo=False, recorded_at=observed_at,
            ))
            written += 1
    return written


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    args = cli.parse_args()
    ensure_schema()
    print(f"Архивных точек добавлено: {import_history(args.archive)}")
