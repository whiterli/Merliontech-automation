"""Create a new local SQLite database from confirmed MerlionTech case observations."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import sys

from sqlalchemy import create_engine
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

FRONTEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FRONTEND.parent))

from app.database import Base
from app.models import CompetitorOffer, PriceHistory, Product, Store, status_from_availability
from app.services.crud import mark_prices_demonstrative
from app.services.normalization import build_search_text, normalize_article, normalize_store_key


def load_snapshot(destination: Path) -> tuple[int, int]:
    snapshot = json.loads((FRONTEND / "src" / "demo-data.json").read_text(encoding="utf-8"))
    with destination.open("xb"):
        pass

    engine = create_engine(URL.create("sqlite", database=str(destination)))
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as db, db.begin():
            for item in snapshot["products"]:
                fields = {key: item[key] for key in ("id", "name", "brand", "model", "article", "category", "specifications")}
                db.add(Product(
                    **fields,
                    is_demo=True,
                    search_text=build_search_text(*(item[key] for key in ("name", "brand", "model", "article", "category"))),
                    normalized_article=normalize_article(item["article"]),
                ))
            for item in snapshot["stores"]:
                db.add(Store(**item, normalized_name=normalize_store_key(item["name"])))
            db.flush()
            for item in snapshot["offers"]:
                fields = {key: item[key] for key in ("id", "product_id", "external_article", "current_price",
                                                     "old_price", "discount", "promotion")}
                observed_at = datetime.fromisoformat(item["updated_at"])
                db.add(CompetitorOffer(
                    **fields,
                    store_id=item["store"]["id"],
                    availability_status=status_from_availability(item.get("availability")),
                    is_demo=True,
                    collected_at=observed_at,
                    updated_at=observed_at,
                ))
            db.flush()
            for item in snapshot["history"]:
                fields = {key: item[key] for key in ("id", "offer_id", "price", "old_price")}
                db.add(PriceHistory(**fields, is_demo=True, recorded_at=datetime.fromisoformat(item["recorded_at"])))
            mark_prices_demonstrative(db)
    finally:
        engine.dispose()
    return len(snapshot["products"]), len(snapshot["history"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="Path to a new SQLite file")
    args = parser.parse_args()
    try:
        products, points = load_snapshot(args.database.resolve())
    except FileExistsError:
        parser.error("Choose a new filename. The existing database was left intact.")
    print(f"Imported {products} products and {points} history points into {args.database}")
