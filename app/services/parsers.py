"""HTTP-сбор и разбор структурированных карточек Schema.org."""

import json
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from html.parser import HTMLParser

import httpx

from app.parsers.http import retry_after_seconds
from app.services.normalization import (
    DataValidationError,
    clean_text,
    is_blank,
    normalize_article,
    parse_availability,
    parse_price,
)


@dataclass(frozen=True)
class ProductTarget:
    url: str
    article: str | None = None


@dataclass(frozen=True)
class CollectionSource:
    name: str
    products: tuple[ProductTarget, ...]


@dataclass(frozen=True)
class ProductCollection:
    status: str
    code: str | None = None
    message: str | None = None
    payload: dict | None = None
    abort_source: bool = False


class ProductParser:
    def __init__(
        self,
        client: httpx.Client,
        *,
        timeout: float = 10.0,
        max_attempts: int = 3,
        backoff_base: float = 0.5,
        max_delay: float = 10.0,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if not (timeout > 0 and max_attempts >= 1 and 0 <= backoff_base <= max_delay):
            raise ValueError("некорректные настройки HTTP-сбора")
        self.client = client
        self.timeout = timeout
        self.max_attempts = max_attempts
        self.backoff_base = backoff_base
        self.max_delay = max_delay
        self.sleep = sleep

    def collect(self, source: str, target: ProductTarget) -> ProductCollection:
        response = self._fetch(target.url)
        if isinstance(response, ProductCollection):
            return response
        if response.status_code == 206:
            return ProductCollection("parse_error", "partial_response", "сайт вернул неполную карточку (HTTP 206)")
        return _parse_product(response, source, target)

    def _fetch(self, url: str) -> httpx.Response | ProductCollection:
        backoff = self.backoff_base
        for attempt in range(1, self.max_attempts + 1):
            retry_after = 0.0
            try:
                response = self.client.get(url, timeout=self.timeout)
            except httpx.TimeoutException:
                code, message = "timeout", "истекло время ожидания сайта"
                retryable, abort_source = True, True
            except (httpx.NetworkError, httpx.RemoteProtocolError, httpx.ProxyError):
                code, message = "unreachable", "нет соединения с сайтом или сервер оборвал ответ"
                retryable, abort_source = True, True
            except (httpx.RequestError, httpx.InvalidURL):
                code, message = "request_error", "не удалось выполнить HTTP-запрос"
                retryable, abort_source = False, False
            else:
                status = response.status_code
                if 200 <= status < 300:
                    return response
                if status in {404, 410}:
                    return ProductCollection("not_found", f"http_{status}", f"товар не найден (HTTP {status})")
                code, message = f"http_{status}", f"сайт вернул HTTP {status}"
                server_unavailable = 500 <= status < 600 and status not in {501, 505}
                retryable = status in {408, 429} or server_unavailable
                abort_source = status in {401, 403, 429} or server_unavailable
                if retryable:
                    retry_after = retry_after_seconds(response.headers.get("Retry-After"))

            if not retryable or attempt == self.max_attempts or retry_after > self.max_delay:
                if retry_after > self.max_delay:
                    message += ". Retry-After превышает допустимое ожидание"
                    abort_source = True
                return ProductCollection(
                    "site_error", code, f"{message}. Попыток: {attempt}", abort_source=abort_source
                )
            self.sleep(max(backoff, retry_after))
            backoff = min(backoff * 2, self.max_delay)
        raise AssertionError("число HTTP-попыток должно быть положительным")


_VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
}


@dataclass
class _Element:
    tag: str
    item: dict | None
    properties: tuple[str, ...] = ()
    script: bool = False
    text: list[str] = field(default_factory=list)


class _ProductMarkup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.json_ld: list[str] = []
        self.microdata: list[dict] = []
        self._elements: list[_Element] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        item = self._elements[-1].item if self._elements else None
        properties = tuple((attributes.get("itemprop") or "").split())
        script = tag == "script" and (attributes.get("type") or "").lower().strip() == "application/ld+json"

        if "itemscope" in attributes:
            nested = {"@type": (attributes.get("itemtype") or "").split()}
            if item is not None:
                _set_properties(item, properties, nested)
            item = nested
            properties = ()
            if _has_type(item, "Product"):
                self.microdata.append(item)
        elif item is not None and properties:
            value = next((attributes[key] for key in ("content", "href", "datetime", "value") if key in attributes), None)
            if value is not None:
                _set_properties(item, properties, value)
                properties = ()

        if tag not in _VOID_TAGS:
            self._elements.append(_Element(tag, item, properties, script))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in _VOID_TAGS:
            self.handle_endtag(tag)

    def handle_data(self, data: str) -> None:
        if self._elements and self._elements[-1].script:
            self._elements[-1].text.append(data)
            return
        for element in self._elements:
            if element.properties:
                element.text.append(data)

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self._elements) - 1, -1, -1):
            if self._elements[index].tag != tag:
                continue
            for element in reversed(self._elements[index:]):
                text = "".join(element.text)
                if element.script:
                    self.json_ld.append(text)
                elif element.item is not None:
                    _set_properties(element.item, element.properties, text)
            del self._elements[index:]
            return


def _set_properties(item: dict, properties: tuple[str, ...], value: str | dict) -> None:
    for prop in properties:
        current = item.get(prop)
        if current is None:
            item[prop] = value
        elif isinstance(current, list):
            current.append(value)
        else:
            item[prop] = [current, value]


def _schema_term(value: str) -> str:
    return re.split(r"[/#:]", value.strip().rstrip("/"))[-1].lower()


def _has_type(item: dict, kind: str) -> bool:
    types = item.get("@type", [])
    if isinstance(types, str):
        types = [types]
    return isinstance(types, list) and any(
        isinstance(entry, str) and _schema_term(entry) == kind.lower() for entry in types
    )


def _graph(value) -> Iterator[dict]:
    if isinstance(value, list):
        for item in value:
            yield from _graph(item)
    elif isinstance(value, dict):
        yield value
        yield from _graph(value.get("@graph"))
        yield from _graph(value.get("mainEntity"))


def _parse_product(response: httpx.Response, source: str, target: ProductTarget) -> ProductCollection:
    markup = _ProductMarkup()
    try:
        markup.feed(response.text)
        markup.close()
        nodes = []
        for script in markup.json_ld:
            try:
                nodes.extend(_graph(json.loads(script)))
            except (ValueError, RecursionError):
                continue
    except (ValueError, RecursionError):
        return ProductCollection("parse_error", "invalid_html", "не удалось разобрать HTML карточки")

    products = [node for node in nodes if _has_type(node, "Product")] or markup.microdata
    if not products:
        return ProductCollection("parse_error", "html_structure", "в HTML отсутствует карточка Schema.org Product")

    expected_article = normalize_article(target.article)
    if expected_article:
        exact = [product for product in products if expected_article in _articles(product)]
        products = exact or [product for product in products if not _articles(product)]
        if not products:
            return ProductCollection("parse_error", "article_mismatch", "артикул карточки отличается от ожидаемого")
    if len(products) != 1:
        return ProductCollection("parse_error", "ambiguous_product", "на странице несколько подходящих карточек")

    product = products[0]
    name = _text_value(product.get("name"))
    article = target.article or _text_value(product.get("sku")) or _text_value(product.get("mpn"))
    payload = {"store": source, "product_url": str(response.url)}
    if name:
        payload["product_name"] = name
    if article:
        payload["article"] = article
    for key in ("brand", "model", "category"):
        value = _text_value(product.get(key))
        if value:
            payload[key] = value
    properties = product.get("additionalProperty", [])
    if isinstance(properties, dict):
        properties = [properties]
    if isinstance(properties, list):
        specs = {}
        for item in properties:
            if not isinstance(item, dict):
                continue
            key, value = _text_value(item.get("name")), item.get("value")
            if key and isinstance(value, (str, int, float, bool)):
                unit = _text_value(item.get("unitText"))
                specs[key] = f"{value} {unit}" if unit else value
        if specs:
            payload["specifications"] = specs

    offers = product.get("offers")
    if isinstance(offers, list) and len(offers) == 1:
        offers = offers[0]
    if isinstance(offers, list):
        return ProductCollection("parse_error", "ambiguous_offer", "на странице несколько предложений")
    offer = offers if isinstance(offers, dict) else {}
    if set(offer) == {"@id"}:
        offer = next(
            (node for node in nodes if node.get("@id") == offer["@id"] and _has_type(node, "Offer")), {}
        )
    if _has_type(offer, "AggregateOffer"):
        return ProductCollection("parse_error", "ambiguous_offer", "сайт указал диапазон цен вместо цены товара")
    if offer.get("@type") and not _has_type(offer, "Offer"):
        return ProductCollection("parse_error", "partial_data", "карточка содержит цену без предложения товара")

    try:
        availability = _availability(offer.get("availability", product.get("availability")))
    except DataValidationError:
        return ProductCollection("parse_error", "invalid_availability", "некорректное наличие в карточке")
    if availability is False:
        payload["availability"] = False
        return ProductCollection("unavailable", "out_of_stock", "товара нет в наличии", payload)
    if not name:
        return ProductCollection("parse_error", "partial_data", "карточка товара не содержит названия")

    price = offer.get("price")
    if is_blank(price):
        return ProductCollection("parse_error", "missing_price", "в карточке отсутствует цена")
    currency = offer.get("priceCurrency")
    if currency is not None and (_text_value(currency) or "").upper() != "RUB":
        return ProductCollection("parse_error", "invalid_price_currency", "карточка содержит цену в валюте, отличной от RUB")
    try:
        payload["current_price"] = _collection_price(price)
    except DataValidationError:
        return ProductCollection("parse_error", "invalid_price", "некорректная цена в карточке")
    specifications = offer.get("priceSpecification", [])
    if isinstance(specifications, dict):
        specifications = [specifications]
    if isinstance(specifications, list):
        for item in specifications:
            if not isinstance(item, dict) or _schema_term(str(item.get("priceType"))) != "strikethroughprice":
                continue
            item_currency = _text_value(item.get("priceCurrency")) or "RUB"
            if item_currency.upper() != "RUB" or is_blank(item.get("price")):
                continue
            try:
                old_price = _collection_price(item["price"])
            except DataValidationError:
                continue
            if old_price > payload["current_price"]:
                payload["old_price"] = old_price
                break

    if availability is True:
        payload["availability"] = True
    return ProductCollection("success", payload=payload)


def _text_value(value) -> str | None:
    if isinstance(value, dict):
        value = value.get("name")
    return clean_text(value) if isinstance(value, str) else None


def _articles(product: dict) -> set[str]:
    return {
        normalize_article(value)
        for key in ("sku", "mpn")
        if (value := _text_value(product.get(key)))
    }


def _availability(value) -> bool | None:
    if isinstance(value, dict) and "@id" in value:
        value = value["@id"]
    if isinstance(value, str):
        term = _schema_term(value)
        if term in {"instock", "limitedavailability", "onlineonly", "instoreonly"}:
            return True
        if term in {"outofstock", "discontinued", "soldout", "backorder", "preorder", "presale"}:
            return False
    return parse_availability(value)


_PRICE_PATTERN = re.compile(
    r"(?:[0-9]+(?:[,.][0-9]{1,2})?"
    r"|[0-9]{1,3}(?: [0-9]{3})+(?:[,.][0-9]{1,2})?"
    r"|[0-9]{1,3}(?:\.[0-9]{3})+(?:,[0-9]{1,2})?"
    r"|[0-9]{1,3}(?:,[0-9]{3})+\.[0-9]{1,2})"
    r"(?: ?(?:₽|руб\.?|RUB))?",
    re.IGNORECASE,
)
_CURRENCY_SUFFIX = re.compile(r" ?(?:₽|руб\.?|RUB)$", re.IGNORECASE)


def _collection_price(value):
    if isinstance(value, str):
        value = clean_text(value)
        if not value or not _PRICE_PATTERN.fullmatch(value):
            raise DataValidationError("некорректный формат цены")
        value = _CURRENCY_SUFFIX.sub("", value)
    return parse_price(value, required=True)
