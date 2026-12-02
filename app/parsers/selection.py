"""Отбор карточки магазина к товару Ситилинка. Сомнение не становится предложением."""

import re

from app.parsers.base import CatalogQuery, Listing
from app.services.normalization import COLOR_TOKENS, MODEL_DISTINGUISHERS, DataValidationError, normalize_text, parse_price

_REJECTED_CONDITIONS = ("восстановлен", "уценен", "витрин")
_STORAGE_SPACE = re.compile(r"(\d+)\s+(gb|tb)\b")
_STORAGE_UNIT = re.compile(r"(\d+)(?:gb|tb)\b")
_CAPACITY = re.compile(r"(\d+)\s*(gb|tb)")
_CAPACITY_COMBO = re.compile(r"(\d+)\s*/\s*(\d+)")
_DPI = re.compile(r"(\d+)\s*dpi")
# Хвост «S», «2C», «V2» после точного названия — другая модель, не цвет и не объём.
_VERSION_TAIL = re.compile(r"^(?:s|se|fe|\d|\d[a-z]{1,2}|[a-z]\d[a-z]?)$")


def fold_text(value: str | None) -> str:
    text = normalize_text(value)
    text = text.replace("гб", "gb").replace("тб", "tb")
    text = _STORAGE_SPACE.sub(r"\1\2", text)
    return _STORAGE_UNIT.sub(r"\1", text)


def _model_tokens(query: CatalogQuery) -> list[str]:
    brand_tokens = set(fold_text(query.brand).split())
    return [token for token in fold_text(query.model).split() if token not in brand_tokens]


def _sequence_indexes(name_tokens: list[str], model_tokens: list[str]) -> list[int]:
    if not model_tokens or len(model_tokens) > len(name_tokens):
        return []
    width = len(model_tokens)
    return [
        index
        for index in range(len(name_tokens) - width + 1)
        if name_tokens[index : index + width] == model_tokens
    ]


def _clean_model_hit(name_tokens: list[str], model_tokens: list[str]) -> bool:
    """Есть вхождение модели, после которого не идёт суффикс другой версии."""
    width = len(model_tokens)
    for index in _sequence_indexes(name_tokens, model_tokens):
        if index + width >= len(name_tokens):
            return True
        nxt = name_tokens[index + width]
        if nxt in MODEL_DISTINGUISHERS or _VERSION_TAIL.match(nxt):
            continue
        return True
    return False


def _capacity_tokens(text: str | None) -> set[str]:
    raw = (text or "").lower().replace("гб", "gb").replace("тб", "tb")
    found = {f"{number}{unit}" for number, unit in _CAPACITY.findall(raw)}
    for left, right in _CAPACITY_COMBO.findall(raw):
        found.add(f"{left}gb")
        found.add(f"{right}gb")
    return found


def _dpi_conflict(query: CatalogQuery, listing: Listing) -> bool:
    spec_text = " ".join(str(value) for value in (query.specifications or {}).values()).lower()
    wanted = {int(item) for item in _DPI.findall(spec_text)}
    seen = {int(item) for item in _DPI.findall(listing.product_name.lower())}
    if not wanted or not seen:
        return False
    return wanted.isdisjoint(seen)


def _capacity_conflict(query: CatalogQuery, listing: Listing) -> bool:
    spec_text = " ".join(str(value) for value in (query.specifications or {}).values())
    wanted = _capacity_tokens(f"{query.model or ''} {spec_text}")
    seen = _capacity_tokens(listing.product_name)
    if not wanted or not seen:
        return False
    return not seen <= wanted


def listing_fits(query: CatalogQuery, listing: Listing) -> bool:
    """Название на витрине содержит модель целиком и не относится к другой модификации."""
    name = fold_text(listing.product_name)
    if not name:
        return False
    brand = fold_text(query.brand)
    if brand and brand not in name:
        return False
    if any(marker in name for marker in _REJECTED_CONDITIONS):
        return False
    model_tokens = _model_tokens(query)
    name_tokens = name.split()
    if not _clean_model_hit(name_tokens, model_tokens):
        return False
    if _capacity_conflict(query, listing) or _dpi_conflict(query, listing):
        return False
    allowed = set(model_tokens)
    extra = [token for token in name_tokens if token in MODEL_DISTINGUISHERS and token not in allowed]
    return not extra


def _query_colors(query: CatalogQuery) -> set[str]:
    parts = " ".join(
        item
        for item in (
            query.product_name,
            query.model,
            str((query.specifications or {}).get("цвет") or ""),
        )
        if item
    )
    return {token for token in fold_text(parts).split() if token in COLOR_TOKENS}


def listing_rank(query: CatalogQuery, listing: Listing) -> tuple:
    """Сначала совпавший цвет и наличие, затем меньшая цена."""
    colors = _query_colors(query)
    name_tokens = set(fold_text(listing.product_name).split())
    color_penalty = 0 if not colors or colors & name_tokens else 1
    stock_penalty = 0 if listing.availability is True else 1
    try:
        price = parse_price(listing.current_price)
    except DataValidationError:
        price = None
    return color_penalty, price is None, stock_penalty, price or 0


def choose_listing(query: CatalogQuery, listings: list[Listing]) -> Listing | None:
    matched = [item for item in listings if listing_fits(query, item)]
    if not matched:
        return None
    return min(matched, key=lambda item: listing_rank(query, item))
