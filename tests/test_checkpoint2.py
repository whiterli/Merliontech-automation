from dataclasses import replace

from sqlalchemy import select

from app.config import get_settings
from app.database import SessionLocal
from app.models import CollectionLog, CompetitorOffer, PriceHistory, Product
from app.parsers.base import Listing, SourceError
from app.services.case_catalog import case_queries, fits_case, seed_case_catalog
from app.services.collection import collect_prices


def test_official_catalog_matches_all_14_and_persists_to_api(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "legacy_demo_catalog", False)
    sources = "technomarket,phone,byte_harbor,mouse_store,klava_shop"
    # Артикулы проверены отдельно по HTML. Номер из книги не берётся из результата парсера.
    expected = [
        "1", "2", "3", "iphone-18-pro", "galaxy-s26-ultra", "tecno-camon-50",
        "unit-toshiba", "unit-seagate", "1", "2", "3",
        "nuphy-air75", "bloody-ms98-plus", "bloody-s98-naraka",
    ]
    with SessionLocal() as db:
        seed_case_catalog(db)
        seed_case_catalog(db)
        db.commit()
    for _ in range(2):
        response = client.post("/api/collection/run", params={"sources": sources})
        assert response.status_code == 200
        runs = response.json()["sources"]
        assert all(run["status"] == "success" and run["is_demo"] for run in runs)
        mappings = {
            offer["query_article"]: offer["article"] for run in runs for offer in run["offers"]
        }
        assert mappings == {f"CASE-{i}": sku for i, sku in enumerate(expected, 1)}
    products = client.get("/api/products").json()
    assert products["total"] == 14 and products["prices_are_demonstrative"]
    for product in products["items"]:
        dashboard = client.get(f"/api/dashboard/{product['id']}").json()
        assert len(dashboard["offers"]) == len(dashboard["history"]) == 1
        assert dashboard["offers"][0]["is_demo"] and dashboard["offers"][0]["product_url"] is None
        assert dashboard["offers"][0]["current_price"] == dashboard["history"][0]["price"]


def test_case_match_rejects_wrong_memory_battery_color_and_model():
    queries = {query.article: query for query in case_queries()}
    samsung = Listing("Samsung Galaxy S26 Ultra 12/256GB черный", "100", "10000", "", "test")
    assert fits_case(queries["CASE-5"], samsung)
    assert not fits_case(queries["CASE-5"], replace(samsung, product_name=samsung.product_name.replace("256", "512")))
    assert not fits_case(queries["CASE-5"], replace(samsung, product_name=samsung.product_name.replace("черный", "голубой")))
    assert not fits_case(queries["CASE-5"], replace(samsung, product_name=samsung.product_name.replace("S26", "S25")))
    tecno = replace(samsung, product_name="TECNO Camon 50 12/256Gb чёрный")
    assert not fits_case(queries["CASE-6"], replace(tecno, specifications={"Ёмкость аккумулятора, мАч": "6150"}))
    assert not fits_case(queries["CASE-6"], replace(tecno, product_name=tecno.product_name.replace("50", "50 Ultra")))


def test_failed_source_isolated_and_live_price_and_stock_history_persist(client, monkeypatch):
    import app.services.collection as collection

    monkeypatch.setattr(get_settings(), "legacy_demo_catalog", False)
    state = Listing("Toshiba Canvio Basics 1TB HDTB510EK3AA", "T100", "11 000 ₽",
                    "https://example.com/product/1", "Audit store", availability=True)

    class Unavailable:
        key, store_name = "blocked", "Blocked test source"
        targets = {"CASE-7": "T100", "CASE-8": "T200"}

        def search(self, query):
            raise SourceError("HTTP 403")

    class Working:
        key, store_name = "working", state.store
        targets = {"CASE-7": "T100"}

        def search(self, query):
            return [state]

    monkeypatch.setattr(collection, "working_parsers", lambda fetcher: [Unavailable(), Working()])
    monkeypatch.setattr(collection, "unavailable_sources", lambda: ())
    with SessionLocal() as db:
        seed_case_catalog(db)
        db.commit()
        first = collect_prices(db, fetcher=object())["sources"]
        assert [run["status"] for run in first] == ["failed", "success"]
        failure = db.get(CollectionLog, first[0]["log_id"])
        assert failure.checked_count == 1 and failure.outcome_counts["skipped"] == 1
        state = replace(state, current_price="10 000 ₽")
        collect_prices(db, fetcher=object())
        state = replace(state, current_price=None, availability=False)
        collect_prices(db, fetcher=object())
    with SessionLocal() as reopened:
        offer = reopened.scalar(select(CompetitorOffer))
        assert not offer.is_demo and offer.current_price == 10000 and offer.availability_status == "out_of_stock"
        points = list(reopened.scalars(select(PriceHistory).order_by(PriceHistory.id)))
        assert [p.price for p in points] == [11000, 10000, 10000]
        assert [p.availability_status for p in points] == ["in_stock", "in_stock", "out_of_stock"]
        product_id = reopened.scalar(select(Product.id).where(Product.article == "CASE-7"))
    dashboard = client.get(f"/api/dashboard/{product_id}").json()
    assert [point["price"] for point in dashboard["history"]] == [11000, 10000, 10000]
    assert dashboard["analytics"]["best_offer_id"] is None


def test_review_controls_price_publication_and_keeps_real_observation_time(client, monkeypatch):
    from datetime import datetime, timedelta, timezone

    import app.services.collection as collection

    monkeypatch.setattr(get_settings(), "legacy_demo_catalog", False)
    first_time = datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc)
    state = Listing(
        "TECNO Camon 50 12/256Gb чёрный", "400742493", "29 999 ₽",
        "https://example.com/product/1", "Test retail",
        specifications={"Ёмкость аккумулятора, мАч": "6150"}, observed_at=first_time,
    )

    class Retail:
        key, store_name = "test_retail", state.store
        targets = {"CASE-6": state.article}

        def search(self, query):
            return [state]

    monkeypatch.setattr(collection, "working_parsers", lambda fetcher: [Retail()])
    monkeypatch.setattr(collection, "unavailable_sources", lambda: ())
    with SessionLocal() as db:
        seed_case_catalog(db)
        product_id = db.scalar(select(Product.id).where(Product.article == "CASE-6"))
        db.commit()

    def collect():
        response = client.post("/api/collection/run")
        assert response.status_code == 200
        return response.json()["sources"][0]

    assert collect()["offers_saved"] == 0
    queue = client.get("/api/product-matches", params={"status": "pending"}).json()
    assert len(queue) == 1
    row = queue[0]
    assert row["reference_article"] == "CASE-6" and "6150" in row["reasons"][0]
    assert row["candidate_price"] == 29999 and row["candidate_article"] == "400742493"
    assert client.get(f"/api/products/{product_id}/offers").json() == []
    assert client.post(f"/api/product-matches/{row['id']}/confirm").status_code == 200
    assert client.post(f"/api/product-matches/{row['id']}/reject").status_code == 409
    assert collect()["offers_saved"] == 1
    state = replace(state, observed_at=first_time + timedelta(hours=1))
    assert collect()["offers_saved"] == 1
    history = client.get(f"/api/products/{product_id}/history").json()
    assert [point["price"] for point in history] == [29999, 29999]
    assert [datetime.fromisoformat(point["recorded_at"]).replace(tzinfo=timezone.utc) for point in history] == [
        first_time, first_time + timedelta(hours=1),
    ]
    state = replace(state, specifications={"Ёмкость аккумулятора, мАч": "6000"}, observed_at=first_time + timedelta(hours=2))
    assert collect()["offers_saved"] == 0
    assert client.get("/api/product-matches", params={"status": "pending"}).json()[0]["id"] == row["id"]
    assert client.post(f"/api/product-matches/{row['id']}/reject").status_code == 200
    state = replace(state, specifications={"Ёмкость аккумулятора, мАч": "6500"})
    assert collect()["offers_saved"] == 0
    assert client.get("/api/product-matches", params={"status": "pending"}).json() == []
    assert len(client.get(f"/api/products/{product_id}/history").json()) == 2


def test_second_sqlite_process_cannot_start_the_same_cycle(tmp_path):
    import subprocess
    import sys

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.services.collection_lock import database_collection_lock

    url = f"sqlite:///{tmp_path / 'lock-test.db'}"
    script = """
import sys
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app.services.collection_lock import CollectionInProgressError, database_collection_lock
with Session(create_engine(sys.argv[1])) as db:
    try:
        with database_collection_lock(db):
            print("acquired")
    except CollectionInProgressError:
        print("blocked")
"""
    with Session(create_engine(url)) as db, database_collection_lock(db):
        blocked = subprocess.check_output([sys.executable, "-c", script, url], text=True, timeout=10)
        assert blocked.strip() == "blocked"
    acquired = subprocess.check_output([sys.executable, "-c", script, url], text=True, timeout=10)
    assert acquired.strip() == "acquired"
