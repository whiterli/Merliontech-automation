"""Поиск CompDay по публичной HTML-выдаче."""

import re
from urllib.parse import quote_plus

from app.parsers.base import CatalogQuery, Listing, SourceError
from app.parsers.htmlutil import page_is_challenge, visible_text

SEARCH_URL = "https://www.compday.ru/search/?q={query}"
HOME = "https://www.compday.ru"
STORE = "CompDay"
_ITEM_RE = re.compile(
    r'<div class="(item[^"]*)"[^>]*\bid="catItem(\d+)"[^>]*>(.*?)</div>',
    re.DOTALL,
)
_ARTICLE_RE = re.compile(r"\(([A-Za-z0-9][A-Za-z0-9._\-]{2,})\)\s*$")


class CompdayParser:
    key = "compday"
    store_name = STORE
    website = HOME

    def __init__(self, fetcher) -> None:
        self.fetcher = fetcher

    def search(self, query: CatalogQuery) -> list[Listing]:
        text = " ".join(part for part in (query.brand, query.model) if part) or query.product_name
        page = self.fetcher.get_text(SEARCH_URL.format(query=quote_plus(text)))
        if 'id="catItem' not in page:
            if page_is_challenge(page):
                raise SourceError("CompDay отдал страницу проверки вместо выдачи")
            return []
        listings: list[Listing] = []
        for css_class, item_id, chunk in _ITEM_RE.findall(page):
            listing = _parse_item(css_class, item_id, chunk)
            if listing is not None:
                listings.append(listing)
        return listings


def _parse_item(css_class: str, item_id: str, chunk: str) -> Listing | None:
    name_match = re.search(r'class="name"[^>]*>(.*?)</a>', chunk, re.DOTALL)
    price_match = re.search(r'class="actual price"[^>]*>(.*?)</b>', chunk, re.DOTALL)
    link_match = re.search(r'href="(/[^"]+\.htm)"', chunk)
    if name_match is None or price_match is None or link_match is None:
        return None
    name = visible_text(name_match.group(1))
    price = visible_text(price_match.group(1))
    if not name or not price:
        return None
    old_match = re.search(r'class="[^"]*old[^"]*price[^"]*"[^>]*>(.*?)</', chunk, re.DOTALL)
    description_match = re.search(r'class="description"[^>]*>(.*?)</span>', chunk, re.DOTALL)
    image_match = re.search(r'<img\b[^>]*\bsrc="([^"]+)"', chunk)
    article_match = _ARTICLE_RE.search(name)
    article = article_match.group(1) if article_match else item_id
    description = visible_text(description_match.group(1)) if description_match else None
    specs = {"артикул магазина": item_id}
    if description:
        specs["краткое описание"] = description
    image = image_match.group(1) if image_match else None
    if image and image.startswith("/"):
        image = HOME + image
    available = "active" in css_class.split()
    return Listing(
        product_name=name,
        article=article,
        current_price=price,
        old_price=visible_text(old_match.group(1)) if old_match else None,
        availability=available,
        promotion="Скидка" if old_match else None,
        specifications=specs,
        description=description,
        product_url=HOME + link_match.group(1),
        image_url=image,
        store=STORE,
    )
