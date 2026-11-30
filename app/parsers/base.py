"""Общий результат сбора. Парсер не пишет в базу и не подменяет цену."""

from dataclasses import dataclass, field


class SourceError(Exception):
    """Источник не отдал каталог. Предложение из этого не собирается."""


@dataclass(frozen=True)
class CatalogQuery:
    product_name: str
    brand: str | None
    model: str | None
    article: str | None
    category: str | None
    specifications: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Listing:
    """Карточка, прочитанная со страницы магазина."""

    product_name: str
    article: str
    current_price: str
    product_url: str
    store: str
    old_price: str | None = None
    discount: str | None = None
    availability: bool | None = None
    promotion: str | None = None
    specifications: dict = field(default_factory=dict)
    image_url: str | None = None
    description: str | None = None


@dataclass(frozen=True)
class SourceLimitation:
    key: str
    store_name: str
    website: str
    reason: str
