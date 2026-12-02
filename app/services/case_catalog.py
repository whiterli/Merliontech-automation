"""Официальный набор организатора и правила идентификации его модификаций."""
import csv
import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Product
from app.parsers.base import CatalogQuery, Listing
from app.services.crud import ensure_category
from app.services.normalization import build_search_text, normalize_article, normalize_brand, normalize_text

DATA = Path(__file__).resolve().parents[1] / "data"
# Код производителя используется там, где он есть в книге. Для остальных
# обязательны точная линейка и отличительные признаки выбранной комплектации.
IDENTITIES = {
    "1": ("ASUS", "Vivobook Go 15 E1504TA-BQ403", "E1504TA BQ403", "", ""),
    "2": ("Huawei", "MateBook D 16 MCLG-X", "MCLG X", "", ""),
    "3": ("Acer", "Aspire Go AG14-I71M-53GM", "AG14 I71M 53GM", "", ""),
    "4": ("Apple", "iPhone 18 Pro 1TB", "iPhone 18 Pro", r"\b1\s*(?:тб|tb)\b", r"бургунди|burgundy"),
    "5": ("Samsung", "Galaxy S26 Ultra 12/256GB", "Galaxy S26 Ultra", r"\b12\s*/\s*256(?=\s*(?:gb|гб)\b|\b)", r"черн|black"),
    "6": ("TECNO", "Camon 50 12/256GB", "Camon 50", r"\b12\s*/\s*256(?=\s*(?:gb|гб)\b|\b)", r"черн|black"),
    "7": ("Toshiba", "Canvio Basics HDTB510EK3AA", "HDTB510EK3AA", "", ""),
    "8": ("Seagate", "Expansion Portable STKM5000400", "STKM5000400", "", ""),
    "9": ("Logitech", "M240 Silent", "M240 Silent", "", r"графит|graphite"),
    "10": ("Genius", "NX-9000BT V2", "NX 9000BT V2", "", ""),
    "11": ("HYPERX", "Pulsefire Fuse", "Pulsefire Fuse", "", r"черн|black"),
    "12": ("NUPHY", "AIR75-TW1-F", "AIR75 TW1 F", "", ""),
    "13": ("A4TECH", "Bloody MS98 PLUS", "Bloody MS98 PLUS", "", ""),
    "14": ("A4TECH", "Bloody S98 Naraka", "Bloody S98 Naraka", "", ""),
}


class InvalidCaseCatalog(ValueError):
    """Каталог кейса не соответствует формату эталонной книги."""


def case_queries() -> list[CatalogQuery]:
    catalog = DATA / "case_catalog.csv"
    try:
        with catalog.open(encoding="utf-8-sig", newline="") as stream:
            records = list(csv.DictReader(stream, delimiter=";"))
            rows = {(row.get("case_id") or "").strip(): row for row in records}
    except FileNotFoundError as exc:
        raise FileNotFoundError("Добавьте app/data/case_catalog.csv из материалов команды. См. README.") from exc
    except (UnicodeError, csv.Error) as exc:
        raise InvalidCaseCatalog("Каталог кейса должен быть CSV в UTF-8 с разделителем «;»") from exc
    if len(records) != len(IDENTITIES) or rows.keys() != IDENTITIES.keys():
        raise InvalidCaseCatalog("Каталог кейса должен содержать case_id от 1 до 14")
    queries = []
    for case_id, (brand, model, *_rest) in IDENTITIES.items():
        row = rows[case_id]
        name, category = ((row.get(column) or "").strip() for column in ("reference_name", "category"))
        if not name or not category:
            raise InvalidCaseCatalog(f"Строка {case_id}: заполните reference_name и category")
        queries.append(CatalogQuery(name, brand, model, f"CASE-{case_id}", category, {"номер в книге": case_id}))
    return queries


def case_mismatch(query: CatalogQuery, listing: Listing) -> str | None:
    _, _, anchor, configuration, color = IDENTITIES[query.article.removeprefix("CASE-")]
    title = normalize_text(listing.product_name)
    if any(value in title for value in ("восстановлен", "уценен", "витринный", "refurbished")):
        return "восстановленный, уценённый или витринный товар"
    hit = re.search(rf"\b{re.escape(normalize_text(anchor))}\b(?:\s+(\w+))?", title)
    brand = normalize_text(query.brand)
    declared_brand = normalize_brand(listing.brand)
    if declared_brand and declared_brand != brand:
        return "разные производители"
    if not declared_brand and not re.search(rf"\b{re.escape(brand)}\b", title):
        return "производитель не подтверждён"
    if not hit or hit.group(1) in {"pro", "plus", "max", "ultra", "fe", "se", "v2", "v3"}:
        return "модель или модификация не совпадает"
    variant = f"{listing.product_name} {' '.join(map(str, listing.specifications.values()))}".lower().replace("ё", "е")
    if configuration and not re.search(configuration, variant, re.I):
        return "объём памяти не совпадает или не указан"
    if color and not re.search(color, variant, re.I):
        return "цвет не совпадает или не указан"
    # В книге у TECNO 6500 мА·ч. Явное расхождение требует отдельной проверки.
    if query.article == "CASE-6":
        battery = str(listing.specifications.get("Ёмкость аккумулятора, мАч") or listing.specifications.get("battery") or "")
        if battery and not re.search(r"6\s*500", battery):
            return f"аккумулятор {battery}, в каталоге 6500 мА·ч"
    return None


def fits_case(query: CatalogQuery, listing: Listing) -> bool:
    return case_mismatch(query, listing) is None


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
