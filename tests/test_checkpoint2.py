import csv
from dataclasses import replace

import pytest

from sqlalchemy import select

from app.config import get_settings
from app.database import SessionLocal
from app.models import CollectionLog, CompetitorOffer, PriceHistory, Product
from app.parsers.base import Listing, SourceError
from app.services import case_catalog
from app.services.case_catalog import case_queries, fits_case, seed_case_catalog
from app.services.collection import collect_prices


@pytest.fixture
def reversed_catalog(tmp_path, monkeypatch):
    catalog = tmp_path / "case_catalog.csv"
    with catalog.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, delimiter=";")
        writer.writerow(["case_id", "reference_name", "category"])
        for case_id in reversed(case_catalog.IDENTITIES):
            writer.writerow([case_id, f"Тестовый товар {case_id}", "Категория"])
    monkeypatch.setattr(case_catalog, "DATA", tmp_path)


@pytest.mark.skipif(
    not (case_catalog.DATA / "case_catalog.csv").is_file()
    or any(not (case_catalog.DATA / "storefronts" / f"{key}.html").is_file()
           for key in ("technomarket", "phone", "byte_harbor", "mouse_store", "klava_shop")),
    reason="Для интеграционного теста нужны CSV и пять HTML-витрин из материалов команды",
)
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


def test_case_match_rejects_wrong_memory_battery_color_and_model(reversed_catalog):
    queries = {query.article: query for query in case_queries()}
    assert queries["CASE-2"].brand == "Huawei"
    assert queries["CASE-2"].product_name == "Тестовый товар 2"
    samsung = Listing("Samsung Galaxy S26 Ultra 12/256GB черный", "100", "10000", "", "test")
    assert fits_case(queries["CASE-5"], samsung)
    assert not fits_case(queries["CASE-5"], replace(samsung, product_name=samsung.product_name.replace("256", "512")))
    assert not fits_case(queries["CASE-5"], replace(samsung, product_name=samsung.product_name.replace("черный", "голубой")))
    assert not fits_case(queries["CASE-5"], replace(samsung, product_name=samsung.product_name.replace("S26", "S25")))
    tecno = replace(samsung, product_name="TECNO Camon 50 12/256Gb чёрный")
    assert not fits_case(queries["CASE-6"], replace(tecno, specifications={"Ёмкость аккумулятора, мАч": "6150"}))
    assert not fits_case(queries["CASE-6"], replace(tecno, product_name=tecno.product_name.replace("50", "50 Ultra")))


def test_failed_source_isolated_and_live_price_and_stock_history_persist(client, monkeypatch, reversed_catalog):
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
