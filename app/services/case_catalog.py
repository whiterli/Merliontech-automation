"""Официальный набор организатора и правила идентификации его модификаций."""
import csv
import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Product
from app.parsers.base import CatalogQuery, Listing
from app.services.crud import ensure_category
from app.services.normalization import build_search_text, normalize_article, normalize_text

DATA = Path(__file__).resolve().parents[1] / "data"
# Код производителя используется там, где он есть в книге. Для остальных
# обязательны точная линейка и отличительные признаки выбранной комплектации.
IDENTITIES = (
    ("ASUS", "Vivobook Go 15 E1504TA-BQ403", "E1504TA BQ403", "", ""),
    ("Huawei", "MateBook D 16 MCLG-X", "MCLG X", "", ""),
    ("Acer", "Aspire Go AG14-I71M-53GM", "AG14 I71M 53GM", "", ""),
    ("Apple", "iPhone 18 Pro 1TB", "iPhone 18 Pro", r"\b1\s*(?:тб|tb)\b", r"бургунди|burgundy"),
    ("Samsung", "Galaxy S26 Ultra 12/256GB", "Galaxy S26 Ultra", r"\b12\s*/\s*256(?=\s*(?:gb|гб)\b|\b)", r"черн|black"),
    ("TECNO", "Camon 50 12/256GB", "Camon 50", r"\b12\s*/\s*256(?=\s*(?:gb|гб)\b|\b)", r"черн|black"),
    ("Toshiba", "Canvio Basics HDTB510EK3AA", "HDTB510EK3AA", "", ""),
    ("Seagate", "Expansion Portable STKM5000400", "STKM5000400", "", ""),
    ("Logitech", "M240 Silent", "M240 Silent", "", r"графит|graphite"),
    ("Genius", "NX-9000BT V2", "NX 9000BT V2", "", ""),
    ("HYPERX", "Pulsefire Fuse", "Pulsefire Fuse", "", r"черн|black"),
    ("NUPHY", "AIR75-TW1-F", "AIR75 TW1 F", "", ""),
    ("A4TECH", "Bloody MS98 PLUS", "Bloody MS98 PLUS", "", ""),
    ("A4TECH", "Bloody S98 Naraka", "Bloody S98 Naraka", "", ""),
)


def case_queries() -> list[CatalogQuery]:
    with (DATA / "case_catalog.csv").open(encoding="utf-8-sig", newline="") as stream:
        return [
            CatalogQuery(row["reference_name"], brand, model, f"CASE-{row['case_id']}",
                         row["category"], {"номер в книге": row["case_id"]})
            for row, (brand, model, *_rest) in zip(csv.DictReader(stream, delimiter=";"), IDENTITIES, strict=True)
        ]


def evaluate_case(query: CatalogQuery, listing: Listing) -> tuple[bool, list[str]]:
    """Модель и конфигурация должны совпасть. Спорные характеристики идут на проверку."""
    _, _, anchor, configuration, color = IDENTITIES[int(query.article.split("-")[1]) - 1]
    title = normalize_text(listing.product_name)
    if any(value in title for value in ("восстановлен", "уценен", "витринный", "refurbished")):
        return False, []
    hit = re.search(rf"\b{re.escape(normalize_text(anchor))}\b(?:\s+(\w+))?", title)
    brand = normalize_text(query.brand)
    # CompDay публикует линейку A4TECH Bloody под её самостоятельным названием.
    if brand == "a4tech" and title.startswith("bloody "):
        brand = "bloody"
    if not hit or not re.search(rf"\b{re.escape(brand)}\b", title):
        return False, []
    if hit.group(1) in {"pro", "plus", "max", "ultra", "fe", "se", "v2", "v3"}:
        return False, []
    variant = f"{listing.product_name} {' '.join(map(str, listing.specifications.values()))}".lower().replace("ё", "е")
    if configuration and not re.search(configuration, variant, re.I):
        return False, []
    if color and not re.search(color, variant, re.I):
        return False, []

    if query.article == "CASE-4" and not listing.is_demo:
        if not re.search(r"nano[\s-]*sim", variant, re.I):
            return False, ["В эталоне nano-SIM + eSIM. Тип физической SIM в карточке не подтверждён."]
    if query.article == "CASE-2" and not listing.is_demo:
        if not re.search(r"i7[\s-]*13700h|53014hyk", variant, re.I):
            return False, ["В эталоне Core i7-13700H. Точный процессор в карточке не подтверждён."]
    if query.article == "CASE-6":
        battery = str(listing.specifications.get("Ёмкость аккумулятора, мАч") or listing.specifications.get("battery") or "")
        if battery and not re.search(r"6\s*500", battery):
            return False, [f"Аккумулятор в книге: 6 500 мА·ч. В карточке магазина: {battery}."]
    return True, []


def fits_case(query: CatalogQuery, listing: Listing) -> bool:
    return evaluate_case(query, listing)[0]


def seed_case_catalog(db: Session) -> None:
    known = set(db.scalars(select(Product.article)).all())
    for item in case_queries():
        if item.article in known:
            continue
        category = ensure_category(db, item.category)
        db.add(Product(
            name=item.product_name, brand=item.brand, model=item.model, article=item.article,
            normalized_article=normalize_article(item.article),
            category=category.name, category_id=category.id, origin="citilink",
            specifications=item.specifications,
            search_text=build_search_text(item.product_name, item.brand, item.model, item.article, item.category),
        ))
    db.flush()
