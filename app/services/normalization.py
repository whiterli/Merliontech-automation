"""Приведение цен, названий и пустых значений к одному виду."""

import re
from decimal import Decimal, InvalidOperation

logger_name = "app.normalization"

_SPACE_RE = re.compile(r"\s+")
_PUNCT_RE = re.compile(r"[^\w\s]+", flags=re.UNICODE)
_THOUSANDS_DOT_RE = re.compile(r"^\d{1,3}(\.\d{3})+$")
_THOUSANDS_SPACE_RE = re.compile(r"^\d{1,3}(?: \d{3})+(?:[,.]\d{1,2})?$")

MAX_PRICE = Decimal("100000000")
MONEY = Decimal("0.01")

STORE_ALIASES: dict[str, tuple[str, str | None]] = {
    "wildberries": ("Wildberries", "https://www.wildberries.ru"),
    "wb": ("Wildberries", "https://www.wildberries.ru"),
    "вайлдберриз": ("Wildberries", "https://www.wildberries.ru"),
    "ozon": ("Ozon", "https://www.ozon.ru"),
    "озон": ("Ozon", "https://www.ozon.ru"),
    "citilink": ("Ситилинк", "https://www.citilink.ru"),
    "ситилинк": ("Ситилинк", "https://www.citilink.ru"),
    "dns": ("DNS", "https://www.dns-shop.ru"),
    "днс": ("DNS", "https://www.dns-shop.ru"),
    "mvideo": ("М.Видео", "https://www.mvideo.ru"),
    "мвидео": ("М.Видео", "https://www.mvideo.ru"),
    "eldorado": ("Эльдорадо", "https://www.eldorado.ru"),
    "эльдорадо": ("Эльдорадо", "https://www.eldorado.ru"),
    "яндексмаркет": ("Яндекс Маркет", "https://market.yandex.ru"),
    "yandexmarket": ("Яндекс Маркет", "https://market.yandex.ru"),
    "megamarket": ("Мегамаркет", "https://megamarket.ru"),
    "мегамаркет": ("Мегамаркет", "https://megamarket.ru"),
    "сбермегамаркет": ("Мегамаркет", "https://megamarket.ru"),
    "onlinetrade": ("ОнлайнТрейд", "https://www.onlinetrade.ru"),
    "онлайнтрейд": ("ОнлайнТрейд", "https://www.onlinetrade.ru"),
    "online-trade": ("ОнлайнТрейд", "https://www.onlinetrade.ru"),
    "compday": ("CompDay", "https://www.compday.ru"),
    "компдей": ("CompDay", "https://www.compday.ru"),
}

NAME_STOPWORDS = {
    "смартфон",
    "ноутбук",
    "монитор",
    "планшет",
    "наушники",
    "гарнитура",
    "мышь",
    "клавиатура",
    "робот",
    "пылесос",
    "оперативная",
    "память",
    "товар",
    "для",
    "и",
    "с",
    "на",
    "в",
}

MODEL_DISTINGUISHERS = {
    "pro",
    "plus",
    "max",
    "ultra",
    "mini",
    "lite",
    "fe",
    "se",
    "air",
    "super",
    "ti",
    "slim",
    "neo",
    "promax",
}

COLOR_TOKENS = {
    "black",
    "white",
    "gray",
    "grey",
    "graphite",
    "silver",
    "blue",
    "red",
    "green",
    "gold",
    "purple",
    "pink",
    "violet",
    "черный",
    "белый",
    "серый",
    "синий",
    "красный",
    "зеленый",
    "золотой",
    "фиолетовый",
    "розовый",
    "графит",
    "графитовый",
}

_STORAGE_RE = re.compile(r"^\d+(gb|tb|гб|тб)$|^\d+/\d+$")
_TRUE = {"true", "1", "yes", "y", "да", "вналичии", "instock"}
_FALSE = {"false", "0", "no", "n", "нет", "нетвналичии", "outofstock"}


class DataValidationError(ValueError):
    """Входные данные нельзя записать в базу."""


def is_blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def clean_text(value: str | None, limit: int | None = None) -> str | None:
    if is_blank(value):
        return None
    text = _SPACE_RE.sub(" ", str(value).replace("\xa0", " ")).strip()
    if limit is not None:
        text = text[:limit]
    return text or None


def normalize_text(value: str | None) -> str:
    text = clean_text(value) or ""
    text = text.lower().replace("ё", "е")
    text = _PUNCT_RE.sub(" ", text)
    return _SPACE_RE.sub(" ", text).strip()


def normalize_article(value: str | None) -> str:
    text = normalize_text(value).upper()
    return re.sub(r"[\s_\-]+", "", text)


def normalize_brand(value: str | None) -> str:
    brand = normalize_text(value)
    return {"a4tech bloody": "a4tech"}.get(brand, brand)


def normalize_store_key(value: str | None) -> str:
    return normalize_text(value).replace(" ", "")


def canonical_store(raw_name: str) -> tuple[str, str | None, str]:
    cleaned = clean_text(raw_name, limit=255)
    if cleaned is None:
        raise DataValidationError("не указан магазин")
    key = normalize_store_key(cleaned)
    if key in STORE_ALIASES:
        name, website = STORE_ALIASES[key]
        return name, website, normalize_store_key(name)
    return cleaned, None, key


def build_search_text(*parts: str | None) -> str:
    tokens: list[str] = []
    for part in parts:
        normalized = normalize_text(part)
        if normalized:
            tokens.append(normalized)
    return " ".join(tokens)


def name_tokens(value: str | None, brand: str | None = None) -> list[str]:
    tokens = normalize_text(value).split()
    brand_tokens = set(normalize_text(brand).split())
    result = []
    for token in tokens:
        if token in NAME_STOPWORDS or token in brand_tokens:
            continue
        result.append(token)
    return result


def _strip_currency(raw: str) -> str:
    return (
        raw.replace("₽", "")
        .replace("руб.", "")
        .replace("руб", "")
        .replace("\xa0", " ")
        .strip()
    )


def parse_price(value, *, required: bool = False) -> Decimal | None:
    if is_blank(value):
        if required:
            raise DataValidationError("не указана текущая цена")
        return None
    if isinstance(value, bool):
        raise DataValidationError("цена должна быть числом")
    if isinstance(value, (int, float, Decimal)):
        amount = Decimal(str(value))
    else:
        text = _strip_currency(str(value))
        text = text.replace(" ", "")
        if _THOUSANDS_DOT_RE.match(text):
            text = text.replace(".", "")
        elif "," in text and "." in text:
            if text.rfind(",") > text.rfind("."):
                text = text.replace(".", "").replace(",", ".")
            else:
                text = text.replace(",", "")
        elif "," in text:
            text = text.replace(",", ".")
        elif _THOUSANDS_SPACE_RE.match(_strip_currency(str(value))):
            text = _strip_currency(str(value)).replace(" ", "").replace(",", ".")
        try:
            amount = Decimal(text)
        except (InvalidOperation, ValueError) as exc:
            raise DataValidationError(f"не удалось разобрать цену: {value}") from exc

    if not amount.is_finite() or amount <= 0 or amount > MAX_PRICE:
        raise DataValidationError(f"некорректная цена: {value}")
    amount = amount.quantize(MONEY)
    if amount == 0:
        raise DataValidationError(f"цена округляется до нуля: {value}")
    return amount


def parse_discount(value) -> Decimal | None:
    if is_blank(value):
        return None
    if isinstance(value, bool):
        raise DataValidationError("скидка должна быть числом")
    text = str(value).strip().replace("%", "").replace(",", ".")
    try:
        amount = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise DataValidationError(f"не удалось разобрать скидку: {value}") from exc
    if not amount.is_finite() or amount < 0 or amount > 100:
        raise DataValidationError(f"скидка вне диапазона 0..100: {value}")
    return amount.quantize(MONEY)


def displayed_discount(value):
    """Витрины показывают уменьшение цены меткой вида «−15%»."""
    if isinstance(value, str) and value.rstrip().endswith("%"):
        return value.lstrip().removeprefix("−").removeprefix("-")
    return value


def parse_stock(value) -> int | None:
    if is_blank(value):
        return None
    if isinstance(value, bool):
        raise DataValidationError("остаток должен быть целым числом")
    try:
        amount = Decimal(str(value).strip().replace(" ", ""))
    except (InvalidOperation, ValueError) as exc:
        raise DataValidationError(f"не удалось разобрать остаток: {value}") from exc
    if not amount.is_finite() or amount < 0 or amount != amount.to_integral_value():
        raise DataValidationError(f"некорректный остаток: {value}")
    return int(amount)


def parse_availability(value) -> bool | None:
    if is_blank(value):
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    key = normalize_text(str(value)).replace(" ", "")
    if key in _TRUE:
        return True
    if key in _FALSE:
        return False
    raise DataValidationError(f"некорректное наличие: {value}")


def parse_specifications(value) -> dict:
    if is_blank(value):
        return {}
    if not isinstance(value, dict):
        raise DataValidationError("specifications должен быть объектом")
    cleaned: dict = {}
    for key, item in value.items():
        name = clean_text(str(key), limit=120)
        if name is None:
            continue
        if item is None:
            continue
        cleaned[name] = item
    return cleaned
