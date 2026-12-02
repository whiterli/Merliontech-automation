from decimal import Decimal

import pytest

from app.services.matching import ProductIdentity, score_products
from app.services.normalization import DataValidationError, canonical_store, parse_price


def test_price_parses_russian_formats():
    assert parse_price("50 000") == Decimal("50000.00")
    assert parse_price("50 000,50") == Decimal("50000.50")
    assert parse_price("1.299,00") == Decimal("1299.00")
    assert parse_price(79990) == Decimal("79990.00")


def test_price_rejects_invalid_values():
    with pytest.raises(DataValidationError):
        parse_price(0, required=True)
    with pytest.raises(DataValidationError):
        parse_price(-10, required=True)
    with pytest.raises(DataValidationError):
        parse_price("бесплатно", required=True)
    with pytest.raises(DataValidationError):
        parse_price(None, required=True)


def test_store_aliases():
    assert canonical_store("wildberries")[0] == "Wildberries"
    assert canonical_store("Озон")[0] == "Ozon"
    assert canonical_store("ситилинк")[0] == "Ситилинк"
    assert canonical_store("WB")[0] == "Wildberries"


def test_article_match_wins():
    left = ProductIdentity("Другое имя", "Apple", "iPhone 15", "APL-IP15-128")
    right = ProductIdentity("Смартфон Apple", "Apple", "iPhone 15 128GB", "apl ip15-128")
    result = score_products(left, right)
    assert result.decision == "match"
    assert result.confidence >= 0.9


def test_brand_and_model_match():
    left = ProductIdentity("Ноутбук Apple MacBook Air 13 M3", "Apple", "MacBook Air 13 M3", "A")
    right = ProductIdentity("MacBook Air 13 M3", "Apple", "MacBook Air 13 M3", "B")
    result = score_products(left, right)
    assert result.decision == "match"


def test_different_models_of_same_brand_are_blocked():
    left = ProductIdentity("Смартфон Samsung Galaxy S24", "Samsung", "Galaxy S24", "SM-S921")
    right = ProductIdentity("Смартфон Samsung Galaxy S24 Ultra", "Samsung", "Galaxy S24 Ultra", "SM-S928")
    result = score_products(left, right)
    assert result.blocked is True
    assert result.decision == "none"
    assert result.confidence == 0


def test_color_variant_goes_to_review():
    left = ProductIdentity("Мышь Logitech MX Master 3S", "Logitech", "MX Master 3S", "A-1")
    right = ProductIdentity("Мышь Logitech MX Master 3S Graphite", "Logitech", "MX Master 3S Graphite", "A-2")
    result = score_products(left, right)
    assert result.decision == "review"
    assert result.blocked is False


@pytest.mark.parametrize(
    ("left", "right", "decision"),
    [
        (ProductIdentity("Phone", "A", "X", "123"), ProductIdentity("Phone", "B", "X", "123"), "none"),
        (ProductIdentity("Phone 128GB", "A", "X"), ProductIdentity("Phone 256GB", "A", "X"), "none"),
        (ProductIdentity("CPU", "A", "M2", "123"), ProductIdentity("CPU", "A", "M3", "123"), "none"),
        (ProductIdentity("Mouse Black", "A", "X"), ProductIdentity("Mouse White", "A", "X"), "review"),
        (
            ProductIdentity("PC", "A", "X", specifications={"память": "16 ГБ"}),
            ProductIdentity("PC", "A", "X"),
            "match",
        ),
        (ProductIdentity("Mouse", "A", "X"), ProductIdentity("Mouse", "A", "X"), "match"),
    ],
)
def test_identity_conflicts(left, right, decision):
    result = score_products(left, right)
    assert result.decision == decision
    assert result.reasons
def test_batch_matching_cannot_merge_incompatible_variants_through_a_shared_model(client):
    from sqlalchemy import select

    from app.database import SessionLocal
    from app.models import Product
    from app.services.offers import match_all

    with SessionLocal() as db, db.begin():
        db.add_all([
            Product(name="Acme X Black", brand="Acme", model="X", origin="citilink"),
            Product(name="Acme X", brand="Acme", model="X", origin="discovered"),
            Product(name="Acme X White", brand="Acme", model="X", origin="discovered"),
        ])
        db.flush()
        first = match_all(db)
        second = match_all(db)
        active = db.scalars(select(Product).where(Product.merged_into_id.is_(None))).all()
        assert len(first["merged"]) == 1
        assert len(active) == 2 and second["merged"] == []
