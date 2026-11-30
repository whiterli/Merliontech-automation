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
from app.models import CompetitorOffer, PriceHistory, Product, Store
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
                    search_text=build_search_text(*(item[key] for key in ("name", "brand", "model", "article", "category"))),
                    normalized_article=normalize_article(item["article"]),
                ))
            for item in snapshot["stores"]:
                db.add(Store(**item, normalized_name=normalize_store_key(item["name"])))
            db.flush()
            for item in snapshot["offers"]:
                fields = {key: value for key, value in item.items() if key not in ("store", "updated_at")}
                db.add(CompetitorOffer(
                    **fields,
                    store_id=item["store"]["id"],
                    updated_at=datetime.fromisoformat(item["updated_at"]),
                ))
            db.flush()
            for item in snapshot["history"]:
                fields = {key: value for key, value in item.items() if key not in ("store_name", "recorded_at")}
                db.add(PriceHistory(**fields, recorded_at=datetime.fromisoformat(item["recorded_at"])))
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
