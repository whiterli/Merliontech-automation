import json
import logging
from decimal import Decimal

import httpx
from pydantic import AnyHttpUrl
from sqlalchemy import event, select
from sqlalchemy.exc import OperationalError

from app.config import get_settings
from app.database import SessionLocal, engine
from app.models import CompetitorOffer, PriceHistory, Store
from app.services.collection import collect_sources
from app.services.offers import upsert_offer
from app.services.parsers import CollectionSource, ProductParser, ProductTarget


ARTICLE = "COLLECTION-TEST-1"
PRODUCT_NAME = "Смартфон Example One"


def _source(name, host, *paths):
    return CollectionSource(
        name, tuple(ProductTarget(f"https://{host}/{path}", ARTICLE) for path in paths)
    )


def _product_page(price, *, availability="InStock"):
    product = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": PRODUCT_NAME,
        "sku": ARTICLE,
        "offers": {
            "@type": "Offer",
            "price": price,
            "priceCurrency": "RUB",
            "availability": f"https://schema.org/{availability}",
        },
    }
    return f'<script type="application/ld+json">{json.dumps(product)}</script>'


def _seed_offer(store="Ozon"):
    with SessionLocal.begin() as db:
        upsert_offer(
            db,
            {
                "store": store,
                "product_name": PRODUCT_NAME,
                "article": ARTICLE,
                "current_price": 990,
                "old_price": 1200,
                "promotion": "Распродажа",
                "availability": True,
            },
        )


def _offers_and_history():
    with SessionLocal() as db:
        offers = db.execute(select(Store.name, CompetitorOffer).join(CompetitorOffer)).all()
        return {
            name: (
                offer.current_price,
                offer.old_price,
                offer.discount,
                offer.promotion,
                list(
                    db.scalars(
                        select(PriceHistory.price)
                        .where(PriceHistory.offer_id == offer.id)
                        .order_by(PriceHistory.id)
                    )
                ),
            )
            for name, offer in offers
        }


def test_blocked_source_keeps_previous_price_and_next_source_is_collected(client, monkeypatch):
    monkeypatch.setattr(
        get_settings(), "collection_sources", {"DNS": [AnyHttpUrl("https://configured.example/product")]}
    )
    _seed_offer()
    calls = []

    def request_handler(request):
        calls.append((request.url.host, request.url.path))
        if request.url.host == "blocked.example":
            return httpx.Response(403)
        return httpx.Response(200, text=_product_page(1100))

    with httpx.Client(transport=httpx.MockTransport(request_handler)) as http_client:
        blocked, healthy = collect_sources(
            [
                _source("Ozon", "blocked.example", "blocked", "skipped"),
                _source("Wildberries", "healthy.example", "product"),
            ],
            ProductParser(http_client),
        )

    assert calls == [("blocked.example", "/blocked"), ("healthy.example", "/product")]
    assert (blocked.status, blocked.checked_count, blocked.found_count, blocked.error_count) == (
        "failed", 1, 0, 1
    )
    assert blocked.outcome_counts["site_error"] == 1
    assert blocked.error_text
    assert (healthy.status, healthy.checked_count, healthy.found_count, healthy.error_count) == (
        "success", 1, 1, 0
    )
    assert healthy.outcome_counts["success"] == 1
    assert _offers_and_history() == {
        "Ozon": (990, 1200, Decimal("17.50"), "Распродажа", [990]),
        "Wildberries": (1100, None, None, None, [1100]),
    }

    history = client.get("/api/collection/history", params={"limit": 1})
    assert history.status_code == 200
    page = history.json()
    assert (page["total"], page["limit"], page["offset"]) == (2, 1, 0)
    assert page["items"][0]["id"] == healthy.id

    filtered = client.get("/api/collection/history", params={"source": "Ozon"})
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    record = filtered.json()["items"][0]
    assert record["id"] == blocked.id
    assert record["status"] == "failed"
    assert record["checked_count"] == 1
    assert record["found_count"] == 0
    assert record["error_count"] == 1
    assert record["outcome_counts"]["site_error"] == 1
    assert record["error_text"] == blocked.error_text
    assert record["started_at"] <= record["finished_at"]
    assert record["duration_ms"] >= 0

    statuses = client.get("/api/collection/sources")
    assert statuses.status_code == 200
    by_source = {item["source"]: item for item in statuses.json()}
    assert by_source["Ozon"]["status"] == "failed"
    assert by_source["Ozon"]["last_run"]["id"] == blocked.id
    assert by_source["Wildberries"]["status"] == "success"
    assert by_source["Wildberries"]["last_run"]["id"] == healthy.id
    assert by_source["DNS"] == {"source": "DNS", "status": "never_run", "last_run": None}


def test_missing_price_does_not_replace_previously_saved_offer(client):
    _seed_offer()
    with httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, text=_product_page("")))
    ) as http_client:
        run, = collect_sources([_source("Ozon", "shop.example", "product")], ProductParser(http_client))

    assert run.status == "failed"
    assert run.found_count == 0
    assert run.error_count == 1
    assert run.outcome_counts["parse_error"] == 1
    assert _offers_and_history()["Ozon"] == (990, 1200, Decimal("17.50"), "Распродажа", [990])


def test_source_checks_other_products_after_multiple_parsing_errors(client):
    responses = {
        "/changed-html": httpx.Response(200, text="<html><h1>Новая разметка</h1></html>"),
        "/empty-price": httpx.Response(200, text=_product_page("")),
        "/not-found": httpx.Response(404),
        "/available": httpx.Response(200, text=_product_page(1100)),
    }
    calls = []

    def request_handler(request):
        calls.append(request.url.path)
        return responses[request.url.path]

    source = _source("Ozon", "shop.example", "changed-html", "empty-price", "not-found", "available")
    with httpx.Client(transport=httpx.MockTransport(request_handler)) as http_client:
        run, = collect_sources([source], ProductParser(http_client))

    assert calls == list(responses)
    assert (run.status, run.checked_count, run.found_count, run.error_count) == ("partial", 4, 1, 2)
    assert run.outcome_counts["parse_error"] == 2
    assert run.outcome_counts["not_found"] == 1
    assert run.outcome_counts["success"] == 1
    assert "html_structure" in run.error_text
    assert "missing_price" in run.error_text
    assert run.id is not None
    assert _offers_and_history()["Ozon"] == (1100, None, None, None, [1100])


def test_out_of_stock_updates_availability_and_preserves_known_prices(client):
    _seed_offer()
    response = httpx.Response(200, text=_product_page(None, availability="OutOfStock"))
    with httpx.Client(transport=httpx.MockTransport(lambda request: response)) as http_client:
        run, = collect_sources([_source("Ozon", "shop.example", "product")], ProductParser(http_client))

    assert (run.status, run.checked_count, run.found_count, run.error_count) == ("success", 1, 0, 0)
    assert run.outcome_counts["unavailable"] == 1
    with SessionLocal() as db:
        assert db.scalar(select(CompetitorOffer.availability_status)) == "out_of_stock"
        assert db.scalars(select(PriceHistory.availability_status).order_by(PriceHistory.id)).all()[-1] == "out_of_stock"
    assert _offers_and_history()["Ozon"] == (990, 1200, Decimal("17.50"), "Распродажа", [990, 990])


def test_collection_preserves_optional_offer_fields_when_only_current_price_is_received(client):
    _seed_offer()
    with httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, text=_product_page(960)))
    ) as http_client:
        run, = collect_sources([_source("Ozon", "shop.example", "product")], ProductParser(http_client))

    assert run.status == "success"
    assert _offers_and_history()["Ozon"] == (960, 1200, 20, "Распродажа", [990, 960])


def test_schema_offer_reads_reference_price_and_variant_properties():
    markup = """<script type="application/ld+json">{
      "@type": "Product", "name": "Тестовая модель", "sku": "A1", "brand": {"name": "Acme"},
      "model": "Orion", "additionalProperty": {"name": "Память", "value": 256, "unitText": "ГБ"},
      "offers": {"@type": "Offer", "price": 800, "priceCurrency": "RUB", "availability": "InStock",
        "priceSpecification": {"priceType": "https://schema.org/StrikethroughPrice", "price": 1000}}
    }</script>"""
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, text=markup))) as http_client:
        result = ProductParser(http_client).collect("Test", ProductTarget("https://example.test/a1"))
    assert result.status == "success"
    assert result.payload == {"store": "Test", "product_url": "https://example.test/a1", "product_name": "Тестовая модель",
                              "article": "A1", "brand": "Acme", "model": "Orion", "specifications": {"Память": "256 ГБ"},
                              "current_price": 800, "old_price": 1000, "availability": True}


def test_save_failure_rolls_back_offer_and_next_source_is_collected(client):
    _seed_offer()

    def fail_after_offer_update(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("UPDATE competitor_offers"):
            raise OperationalError(statement, parameters, ConnectionError("database connection lost"))

    event.listen(engine, "after_cursor_execute", fail_after_offer_update)
    try:
        with httpx.Client(
            transport=httpx.MockTransport(lambda request: httpx.Response(200, text=_product_page(1100)))
        ) as http_client:
            failed, recovered = collect_sources(
                [_source("Ozon", "first.example", "product"), _source("Wildberries", "second.example", "product")],
                ProductParser(http_client),
            )
    finally:
        event.remove(engine, "after_cursor_execute", fail_after_offer_update)

    assert (failed.status, failed.found_count, failed.error_count) == ("failed", 1, 1)
    assert failed.outcome_counts["save_error"] == 1
    assert failed.id is not None
    assert recovered.status == "success"
    assert recovered.id is not None
    assert _offers_and_history() == {
        "Ozon": (990, 1200, Decimal("17.50"), "Распродажа", [990]),
        "Wildberries": (1100, None, None, None, [1100]),
    }


def test_total_db_outage_returns_source_results_even_when_journal_is_unavailable(client, caplog):
    requested_hosts = []

    def unavailable_db():
        raise OperationalError(None, None, ConnectionError("database unavailable"))

    def request_handler(request):
        requested_hosts.append(request.url.host)
        return httpx.Response(200, text=_product_page(1100))

    with httpx.Client(transport=httpx.MockTransport(request_handler)) as http_client:
        with caplog.at_level(logging.ERROR, logger="app.services.collection"):
            collection_logger = logging.getLogger("app.services.collection")
            collection_logger.disabled = False
            logging.disable(logging.NOTSET)
            collection_logger._cache.clear()
            runs = collect_sources(
                [_source("Ozon", "first.example", "product"), _source("Wildberries", "second.example", "product")],
                ProductParser(http_client),
                session_factory=unavailable_db,
            )

    assert requested_hosts == ["first.example", "second.example"]
    assert [run.source for run in runs] == ["Ozon", "Wildberries"]
    assert all(run.status == "failed" and run.id is None for run in runs)
    assert all(run.outcome_counts["save_error"] == 1 for run in runs)
    assert all(run.error_text for run in runs)
    assert all(run.log_error for run in runs)
    assert any(record.levelno >= logging.ERROR for record in caplog.records)
    assert _offers_and_history() == {}
