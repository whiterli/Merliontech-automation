"""Общий результат сбора. Парсер не пишет в базу и не подменяет цену."""

from dataclasses import dataclass, field
from datetime import datetime


class SourceError(Exception):
    """Источник или отдельная карточка недоступны."""

    def __init__(self, message: str, *, abort_source: bool = True):
        super().__init__(message)
        self.abort_source = abort_source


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
    current_price: str | None
    product_url: str
    store: str
    old_price: str | None = None
    discount: str | None = None
    availability: bool | None = None
    promotion: str | None = None
    specifications: dict = field(default_factory=dict)
    image_url: str | None = None
    description: str | None = None
    is_demo: bool = False
    promotion_description: str | None = None
    observed_at: datetime | None = None


@dataclass(frozen=True)
class SourceLimitation:
    key: str
    store_name: str
    website: str
    reason: str
