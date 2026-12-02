"""Read product literals embedded in the five supplied HTML documents."""
import re
from pathlib import Path

from app.parsers.base import Listing, SourceError
from app.parsers.json5lite import Json5Error, parse_array

SOURCES = {
    'technomarket': ('ТехноМаркет', 'Ноутбуки'),
    'phone': ('HYPERPOCKET', 'Смартфоны'),
    'byte_harbor': ('BYTEHARBOR', 'Внешние накопители'),
    'mouse_store': ('INPUT//LAB', 'Компьютерные мыши'),
    'klava_shop': ('TAKTIL // LAB', 'Клавиатуры'),
}

SPEC_KEYS = {
    'technomarket': 'model diagonalLabel screenType cpu ram ssd gpu os color',
    'phone': 'config colorName',
    'byte_harbor': 'model type capacity interface color',
    'mouse_store': 'deviceTypeText connection sensor dpiText color weight buttons battery polling shape',
    'klava_shop': 'typeLabel connectionText switchType format color features',
}


def read_storefront(path: Path):
    key = path.stem
    shop, category = SOURCES[key]
    page = path.read_text(encoding='utf-8')
    if key == 'technomarket':
        # The bundled variable name can change when the site is built again,
        # so the array is located by its first product object rather than by
        # the identifier it is assigned to.
        marker = r'\[\{id:\d+,brand:"[^"]+",model:'
    else:
        marker = r'\bconst\s+(?:PRODUCTS|PHONES)\s*=\s*(?P<array>\[)'
    match = re.search(marker, page)
    if not match:
        raise ValueError(f'{path.name}: массив товаров не найден')
    start = match.start('array') if match.lastgroup else match.start()
    data = page[start:]
    if key == 'byte_harbor':
        # Two references to illustrations are variables, not product attributes.
        data = re.sub(r'\b(?:toshiba|seagate)FallbackSvg\b(?=\s*[,}\]])', 'null', data)
    try:
        products = parse_array(data)
    except Json5Error as exc:
        raise ValueError(f'{path.name}: ошибка чтения массива: {exc}') from exc
    if not isinstance(products, list) or not products:
        raise ValueError(f'{path.name}: массив товаров пуст или имеет неверный тип')
    offers = []
    for item in products:
        if not isinstance(item, dict) or (key == 'mouse_store' and item.get('category') != 'mouse'):
            continue
        name = item.get('fullName') or item.get('name')
        if not name or item.get('id') is None:
            continue
        specs = item.get('specs')
        specs = dict(specs) if isinstance(specs, dict) else {}
        specs.update({k: item[k] for k in SPEC_KEYS[key].split() if k in item})
        promotion = item.get('promotion') or item.get('promo')
        if key == 'phone':
            promotion = {'title': item.get('promoName'), 'terms': item.get('promoPerk')}
        if key == 'klava_shop':
            promotion = {'title': item.get('promoBadge'), 'terms': item.get('offerText')}
        if key == 'byte_harbor':
            promotion = {'title': item.get('dealName'), 'terms': item.get('dealItems')}
        if isinstance(promotion, str):
            promotion = {'title': promotion}
        available = next((item[k] for k in ('inStock', 'available', 'availability') if isinstance(item.get(k), bool)), None)
        offers.append(dict(
            source=shop, source_kind='case_storefront', source_ref=path.name,
            sku=str(item['id']), name=name, model=item.get('model'),
            category=category, brand=item.get('brand') or item.get('manufacturer'),
            description=next((item[k] for k in ('description','shortDesc','summary','detailedDesc') if item.get(k)), None),
            current=item.get('price', item.get('promoPrice')),
            old=item.get('oldPrice', item.get('regularPrice')),
            displayed_discount=item.get('discountPercent', item.get('discount')),
            availability=available, promo=promotion if isinstance(promotion, dict) else None,
            specs=specs, seller=None, region=None,
        ))
    return offers


def _promotion_terms(promo):
    if not promo:
        return None
    terms = promo.get("terms") or promo.get("description") or promo.get("items")
    return " · ".join(str(term) for term in terms) if isinstance(terms, list) else terms


class CaseStorefront:
    def __init__(self, directory: Path, key: str):
        self.key = key
        self.store_name, self.category = SOURCES[key]
        self.path = directory / (key + ".html")
        self._listings = None
        self.is_demo = True

    def search(self, query):
        if query.category != self.category:
            return []
        if self._listings is None:
            try:
                rows = read_storefront(self.path)
            except (OSError, KeyError, ValueError, TypeError) as exc:
                raise SourceError(f"{self.path.name}: {exc}") from exc
            self._listings = [
                Listing(
                    product_name=row["name"], article=row["sku"],
                    current_price=str(row["current"]) if row["current"] is not None else None,
                    old_price=str(row["old"]) if row["old"] is not None else None,
                    discount=str(row["displayed_discount"]) if row["displayed_discount"] is not None else None,
                    product_url="", store=self.store_name, is_demo=True,
                    availability=row["availability"], brand=row["brand"], model=row["model"],
                    description=row["description"], specifications={
                        **row["specs"], "витрина кейса": row["source_ref"],
                    },
                    promotion=(row["promo"] or {}).get("title"),
                    promotion_description=_promotion_terms(row["promo"]),
                )
                for row in rows
            ]
        return self._listings
