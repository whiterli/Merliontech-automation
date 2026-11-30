"""Поиск Эльдорадо по публичной HTML-выдаче. Карточки уже есть в ответе сервера."""

import re
from urllib.parse import quote_plus

from app.parsers.base import CatalogQuery, Listing, SourceError
from app.parsers.htmlutil import page_is_challenge, visible_text

SEARCH_URL = "https://www.eldorado.ru/search?q={query}"
HOME = "https://www.eldorado.ru"
STORE = "Эльдорадо"
_CARD_RE = re.compile(
    r'<article\b[^>]*data-testid="dti-listing-feed-card-\d+"[^>]*>(.*?)(?=<article\b[^>]*data-testid="dti-listing-feed-card-|$)',
    re.DOTALL,
)
_PRICE_RE = re.compile(
    r'data-testid="dti-listing-feed-card-\d+-price"[^>]*>\s*<span[^>]*>(.*?)</span>',
    re.DOTALL,
)
_OLD_PRICE_RE = re.compile(r'_priceOld_[^"]*"[^>]*>(.*?)</span>', re.DOTALL)


class EldoradoParser:
    key = "eldorado"
    store_name = STORE
    website = HOME

    def __init__(self, fetcher) -> None:
        self.fetcher = fetcher

    def search(self, query: CatalogQuery) -> list[Listing]:
        text = " ".join(part for part in (query.brand, query.model) if part) or query.product_name
        page = self.fetcher.get_text(SEARCH_URL.format(query=quote_plus(text)))
        if 'data-testid="dti-listing-feed-card-' not in page:
            if page_is_challenge(page):
                raise SourceError("Эльдорадо отдал страницу проверки вместо выдачи")
            return []
        listings: list[Listing] = []
        for chunk in _CARD_RE.findall(page):
            listing = _parse_card(chunk)
            if listing is not None:
                listings.append(listing)
        return listings


def _parse_card(chunk: str) -> Listing | None:
    name_match = re.search(r'<img\b[^>]*\balt="([^"]+)"', chunk)
    link_match = re.search(r'href="(/products/\d+)"', chunk)
    price_match = _PRICE_RE.search(chunk)
    if name_match is None or link_match is None or price_match is None:
        return None
    name = visible_text(name_match.group(1))
    price = visible_text(price_match.group(1))
    if not name or not price:
        return None
    old_match = _OLD_PRICE_RE.search(chunk)
    old_price = visible_text(old_match.group(1)) if old_match else None
    image_match = re.search(r'<img\b[^>]*\bsrc="(https://[^"]+)"', chunk)
    product_id = link_match.group(1).rsplit("/", 1)[-1]
    plain = visible_text(chunk).lower()
    if "нет в наличии" in plain:
        availability = False
    elif "в корзину" in plain:
        availability = True
    else:
        availability = None
    return Listing(
        product_name=name,
        article=product_id,
        current_price=price,
        old_price=old_price or None,
        availability=availability,
        promotion="Скидка" if old_price else None,
        product_url=HOME + link_match.group(1),
        image_url=image_match.group(1) if image_match else None,
        store=STORE,
        specifications={"артикул магазина": product_id},
    )
