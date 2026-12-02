from app.services.seed import load_citilink_payloads, seed_citilink, seed_competitors
from app.database import SessionLocal
from app.models import CompetitorOffer, PriceHistory, Product


OFFER = {
    "product_name": "Смартфон Apple iPhone 15 128GB Black",
    "brand": "Apple",
    "model": "iPhone 15 128GB",
    "article": "APL-IP15-128-BLK",
    "store": "Wildberries",
    "current_price": "78 990",
    "old_price": "89 990",
    "discount": 16.67,
    "availability": True,
    "promotion": "Скидка",
    "specifications": {"память": "128 ГБ"},
}


def test_seed_has_14_citilink_products():
    assert len(load_citilink_payloads()) == 14


def test_seed_writes_products_offers_and_history(client):
    db = SessionLocal()
    try:
        created = seed_citilink(db)
        db.commit()
        assert created == 14
        assert db.query(Product).count() == 14
        assert db.query(CompetitorOffer).count() == 14
        assert db.query(PriceHistory).count() == 14 * 3
    finally:
        db.close()

    response = client.get("/api/products")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 14
    assert len(body["items"]) == 14


def test_competitor_offers_join_the_same_products(client):
    db = SessionLocal()
    try:
        seed_citilink(db)
        created = seed_competitors(db)
        db.commit()
        assert created == 14 * 6
        assert db.query(Product).count() == 14
        assert db.query(CompetitorOffer).count() == 14 * 7
    finally:
        db.close()

    offers = client.get("/api/products/1/offers")
    assert offers.status_code == 200
    names = {item["store"]["name"] for item in offers.json()}
    assert names == {"Ситилинк", "Wildberries", "Ozon", "DNS", "Яндекс Маркет", "М.Видео", "ОнлайнТрейд"}
    db = SessionLocal()
    try:
        assert seed_competitors(db) == 0
    finally:
        db.close()


def test_invalid_price_is_not_stored(client):
    response = client.post("/api/offers", json={**OFFER, "current_price": 0, "store": "Ozon"})
    assert response.status_code == 422
    assert client.get("/api/products").json()["total"] == 0


def test_parser_offer_matches_by_article_and_keeps_history(client):
    db = SessionLocal()
    try:
        seed_citilink(db)
        db.commit()
    finally:
        db.close()

    created = client.post("/api/offers", json=OFFER)
    assert created.status_code == 200
    body = created.json()
    assert body["match_status"] == "matched"
    assert body["created_product"] is False

    offers = client.get(f"/api/products/{body['product_id']}/offers")
    assert offers.status_code == 200
    assert len(offers.json()) == 2
    prices = {item["store"]["name"]: item["current_price"] for item in offers.json()}
    assert prices["Wildberries"] == 78990
    assert prices["Ситилинк"] == 79990

    updated = client.post("/api/offers", json={**OFFER, "current_price": 76990, "old_price": 89990})
    assert updated.status_code == 200
    assert updated.json()["price_changed"] is True

    history = client.get(f"/api/products/{body['product_id']}/history").json()
    wb_points = [item["price"] for item in history if item["store_name"] == "Wildberries"]
    assert wb_points == [78990, 76990]

    dashboard = client.get(f"/api/dashboard/{body['product_id']}")
    assert dashboard.status_code == 200
    analytics = dashboard.json()["analytics"]
    assert analytics["offers_count"] == 2
    assert analytics["min_price"] == 76990
    assert analytics["best_store"] == "Wildberries"


def test_different_models_stay_separate(client):
    first = client.post(
        "/api/offers",
        json={
            "product_name": "Смартфон Samsung Galaxy S24",
            "brand": "Samsung",
            "model": "Galaxy S24",
            "article": "SM-S921",
            "store": "Ozon",
            "current_price": 69990,
            "availability": True,
            "specifications": {},
        },
    )
    second = client.post(
        "/api/offers",
        json={
            "product_name": "Смартфон Samsung Galaxy S24 Ultra",
            "brand": "Samsung",
            "model": "Galaxy S24 Ultra",
            "article": "SM-S928",
            "store": "Ozon",
            "current_price": 109990,
            "availability": True,
            "specifications": {},
        },
    )
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["product_id"] != second.json()["product_id"]
    assert client.get("/api/products").json()["total"] == 2


def test_search_and_stores(client):
    db = SessionLocal()
    try:
        seed_citilink(db)
        db.commit()
    finally:
        db.close()
    found = client.get("/api/products", params={"q": "iphone"})
    assert found.status_code == 200
    assert found.json()["total"] == 1
    stores = client.get("/api/stores")
    assert stores.status_code == 200
    assert stores.json()[0]["name"] == "Ситилинк"
    assert client.get("/health").json()["status"] == "ok"


def test_catalog_filters_match_complete_labels_and_keep_pagination(client):
    with SessionLocal() as db:
        seed_citilink(db)
        db.commit()

    response = client.get("/api/products", params={"brand": "apple", "category": "СМАРТФОНЫ", "store": "ситилинк"})
    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["brand"] == "Apple"

    response = client.get("/api/products", params={"category": "смартфоны", "limit": 1})
    assert response.status_code == 200
    assert response.json()["total"] > 1
    assert len(response.json()["items"]) == 1

    assert client.get("/api/products", params={"brand": "App"}).json()["total"] == 0
def test_market_feed_matches_db_and_overview_uses_last_price_of_business_day(client):
    from datetime import datetime, time, timedelta, timezone

    from sqlalchemy import select

    initial = client.post("/api/offers", json={**OFFER, "current_price": 1000, "old_price": 1500})
    assert initial.status_code == 200
    updated = client.post("/api/offers", json={**OFFER, "current_price": 1250, "old_price": 1500})
    assert updated.status_code == 200
    with SessionLocal() as db, db.begin():
        last_day = datetime.now(timezone.utc).date() - timedelta(days=2)
        midnight_msk = datetime.combine(last_day, time(21), timezone.utc)
        for index, row in enumerate(db.scalars(select(PriceHistory).order_by(PriceHistory.id))):
            row.recorded_at = midnight_msk + timedelta(minutes=index)

    feed = client.get("/api/market-feed").json()
    assert [offer["current_price"] for offer in feed["offers"]] == [1250]
    assert [point["price"] for point in feed["history"]] == [1250, 1000]
    overview = client.get("/api/overview").json()
    assert overview["trend"] == [{"day": str(last_day + timedelta(days=1)), "price": 1250}]


def test_review_api_exposes_reasons_and_persists_rejection(client):
    base = {"brand": "Acme", "model": "Orion", "current_price": 500}
    for color, store in [("Black", "Ситилинк"), ("White", "Test store")]:
        response = client.post("/api/offers", json={**base, "product_name": f"Acme Orion {color}",
                                                  "article": f"ORI-{color}", "store": store})
        assert response.status_code == 200
    pending = client.get("/api/product-matches", params={"status": "pending"}).json()
    row, = pending
    assert row["product_name"] == "Acme Orion Black"
    assert row["competitor_name"] == "Acme Orion White"
    assert row["reasons"] == ["различается цвет"]
    response = client.post(f"/api/product-matches/{row['id']}/reject")
    assert response.status_code == 200
    assert response.json()["match_status"] == "rejected"
    assert client.get("/api/product-matches", params={"status": "pending"}).json() == []
    assert client.get("/api/products").json()["total"] == 2
