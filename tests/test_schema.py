import shutil
from datetime import datetime, timezone
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import CompetitorOffer, PriceHistory
from app.services.normalization import DataValidationError
from app.services.offers import upsert_offer
from app.services.reports import (
    collection_outcomes,
    max_discount_by_product,
    min_price_by_product,
    offer_counts,
    price_dynamics,
    prices_by_store,
    products_without_offers,
)
from app.services.seed import seed_citilink


def _config(url: str) -> Config:
    configuration = Config("alembic.ini")
    configuration.set_main_option("sqlalchemy.url", url)
    return configuration


def test_upgrade_head_on_empty_database(tmp_path):
    url = f"sqlite:///{tmp_path / 'empty.db'}"
    command.upgrade(_config(url), "head")
    engine = sa.create_engine(url)
    inspector = sa.inspect(engine)
    tables = set(inspector.get_table_names())
    assert {"products", "stores", "competitor_offers", "price_history", "match_reviews", "collection_logs"} <= tables
    product_columns = {column["name"] for column in inspector.get_columns("products")}
    offer_columns = {column["name"] for column in inspector.get_columns("competitor_offers")}
    assert "characteristics" in product_columns
    assert "price" in offer_columns
    assert "discount_percent" in offer_columns
    assert "collected_at" in offer_columns
    history_fk = next(
        item for item in inspector.get_foreign_keys("price_history") if "offer_id" in item["constrained_columns"]
    )
    assert str((history_fk.get("options") or {}).get("ondelete") or "").upper() == "RESTRICT"
    command.upgrade(_config(url), "head")


def test_upgrade_keeps_legacy_rows_and_history(tmp_path):
    url = f"sqlite:///{tmp_path / 'legacy.db'}"
    command.upgrade(_config(url), "001_initial")
    engine = sa.create_engine(url)
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                """
                INSERT INTO products (
                    name, brand, model, article, category, specifications, search_text,
                    normalized_article, created_at, updated_at
                ) VALUES (
                    'Мышь', 'Logitech', 'MX Master 3S', '910-006560', 'Мыши', '{"цвет": "Graphite"}',
                    'мышь logitech', '910006560', :now, :now
                )
                """
            ),
            {"now": datetime.now(timezone.utc)},
        )
        connection.execute(
            sa.text(
                """
                INSERT INTO stores (name, website, normalized_name)
                VALUES ('Ситилинк', 'https://www.citilink.ru', 'ситилинк')
                """
            )
        )
        connection.execute(
            sa.text(
                """
                INSERT INTO competitor_offers (
                    product_id, store_id, external_article, current_price, old_price, discount,
                    availability, promotion, updated_at
                ) VALUES (1, 1, '910-006560', 9990, 12990, 23.09, 1, 'Скидка', :now)
                """
            ),
            {"now": datetime.now(timezone.utc)},
        )
        connection.execute(
            sa.text(
                """
                INSERT INTO price_history (offer_id, price, old_price, recorded_at)
                VALUES (1, 12990, NULL, :first), (1, 9990, 12990, :second)
                """
            ),
            {
                "first": datetime(2026, 11, 1, tzinfo=timezone.utc),
                "second": datetime(2026, 11, 20, tzinfo=timezone.utc),
            },
        )
    command.upgrade(_config(url), "head")
    with engine.connect() as connection:
        product = connection.execute(
            sa.text("SELECT characteristics, origin, category_id FROM products WHERE id = 1")
        ).one()
        offer = connection.execute(
            sa.text(
                "SELECT price, discount_percent, availability_status, collected_at FROM competitor_offers WHERE id = 1"
            )
        ).one()
        history = connection.execute(sa.text("SELECT COUNT(*) FROM price_history WHERE offer_id = 1")).scalar()
        own = connection.execute(sa.text("SELECT is_own FROM stores WHERE id = 1")).scalar()
    assert "Graphite" in str(product.characteristics)
    assert product.origin == "citilink"
    assert product.category_id is not None
    assert float(offer.price) == 9990
    assert offer.availability_status == "in_stock"
    assert offer.collected_at is not None
    assert history == 2
    assert own in (1, True)


def test_upgrade_of_real_database_copy_keeps_counts(tmp_path):
    source = Path("price_monitor.db")
    if not source.exists():
        return
    target = tmp_path / "copy.db"
    shutil.copy(source, target)
    engine = sa.create_engine(f"sqlite:///{target}")
    with engine.connect() as connection:
        before_products = connection.execute(sa.text("SELECT COUNT(*) FROM products")).scalar()
        before_offers = connection.execute(sa.text("SELECT COUNT(*) FROM competitor_offers")).scalar()
        before_history = connection.execute(sa.text("SELECT COUNT(*) FROM price_history")).scalar()
        before_price = connection.execute(sa.text("SELECT current_price FROM competitor_offers ORDER BY id LIMIT 1")).scalar()
    command.upgrade(_config(f"sqlite:///{target}"), "head")
    with engine.connect() as connection:
        assert connection.execute(sa.text("SELECT COUNT(*) FROM products")).scalar() == before_products
        assert connection.execute(sa.text("SELECT COUNT(*) FROM competitor_offers")).scalar() == before_offers
        assert connection.execute(sa.text("SELECT COUNT(*) FROM price_history")).scalar() == before_history
        assert connection.execute(sa.text("SELECT price FROM competitor_offers ORDER BY id LIMIT 1")).scalar() == before_price
        assert connection.execute(sa.text("SELECT version_num FROM alembic_version")).scalar() == "003_collection_run_details"


def test_create_all_then_upgrade_does_not_conflict(tmp_path):
    from app.database import Base
    import app.models  # noqa: F401

    url = f"sqlite:///{tmp_path / 'created.db'}"
    engine = sa.create_engine(url)
    Base.metadata.create_all(engine)
    command.upgrade(_config(url), "head")
    command.upgrade(_config(url), "head")
    inspector = sa.inspect(engine)
    assert "collection_logs" in inspector.get_table_names()


def test_failed_write_rolls_back(client):
    db = SessionLocal()
    try:
        upsert_offer(
            db,
            {
                "product_name": "Тестовый товар",
                "brand": "Test",
                "model": "One",
                "article": "T-1",
                "store": "DNS",
                "current_price": 1000,
            },
        )
        try:
            upsert_offer(
                db,
                {
                    "product_name": "Тестовый товар",
                    "brand": "Test",
                    "model": "One",
                    "article": "T-2",
                    "store": "Ozon",
                    "current_price": 0,
                },
            )
        except DataValidationError:
            db.rollback()
        else:
            raise AssertionError("нулевая цена должна отклоняться")
        assert db.query(CompetitorOffer).count() == 0
    finally:
        db.close()


def test_repeat_offer_updates_same_row_and_keeps_history(client):
    db = SessionLocal()
    try:
        first = upsert_offer(
            db,
            {
                "product_name": "Мышь Logitech MX Master 3S",
                "brand": "Logitech",
                "model": "MX Master 3S",
                "article": "910-1",
                "store": "Эльдорадо",
                "current_price": 7000,
            },
        )
        db.commit()
        second = upsert_offer(
            db,
            {
                "product_name": "Мышь Logitech MX Master 3S",
                "brand": "Logitech",
                "model": "MX Master 3S",
                "article": "910-1",
                "store": "Эльдорадо",
                "current_price": 6500,
            },
        )
        db.commit()
        assert second.offer_id == first.offer_id
        assert second.created_offer is False
        assert second.price_changed is True
        assert db.query(CompetitorOffer).filter(CompetitorOffer.store_id == first.store_id).count() == 1
        assert db.query(PriceHistory).filter(PriceHistory.offer_id == first.offer_id).count() == 2
    finally:
        db.close()


def test_report_queries(client):
    db = SessionLocal()
    try:
        seed_citilink(db)
        db.commit()
        minimums = min_price_by_product(db)
        discounts = max_discount_by_product(db)
        counts = offer_counts(db)
        assert len(minimums) == 14
        assert counts == {"offers": 14, "products_with_offers": 14}
        assert products_without_offers(db) == []
        assert discounts
        compared = prices_by_store(db, minimums[0]["product_id"])
        assert compared[0]["store"] == "Ситилинк"
        assert compared[0]["collected_at"] is not None
        dynamics = price_dynamics(db, minimums[0]["product_id"])
        assert len(dynamics) >= 2
        outcomes = collection_outcomes(db)
        assert outcomes["success"] >= 1
    finally:
        db.close()
