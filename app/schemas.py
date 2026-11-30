from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class StoreOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    website: str | None = None


class ProductOut(BaseModel):
    id: int
    name: str
    brand: str | None = None
    model: str | None = None
    article: str | None = None
    category: str | None = None
    specifications: dict = Field(default_factory=dict)
    offers_count: int = 0
    min_price: float | None = None
    max_discount: float | None = None


class ProductListOut(BaseModel):
    items: list[ProductOut]
    total: int
    limit: int
    offset: int


class OfferOut(BaseModel):
    id: int
    product_id: int
    store: StoreOut
    external_article: str
    current_price: float
    old_price: float | None = None
    discount: float | None = None
    availability: bool | None = None
    promotion: str | None = None
    updated_at: datetime


class HistoryPointOut(BaseModel):
    id: int
    offer_id: int
    store_name: str
    price: float
    old_price: float | None = None
    recorded_at: datetime


class OfferIn(BaseModel):
    """Контракт парсера. category — необязательное расширение."""

    model_config = ConfigDict(extra="ignore")

    product_name: str
    brand: str | None = None
    model: str | None = None
    article: str | None = None
    store: str
    current_price: int | float | str
    old_price: int | float | str | None = None
    discount: int | float | str | None = None
    availability: bool | int | str | None = None
    promotion: str | None = None
    specifications: dict | None = None
    category: str | None = None


class OfferWriteOut(BaseModel):
    offer_id: int
    product_id: int
    store_id: int
    created_product: bool
    created_offer: bool
    price_changed: bool
    match_status: str
    confidence: float | None = None
    candidate_product_id: int | None = None
    reasons: list[str] = Field(default_factory=list)


class ReviewOut(BaseModel):
    id: int
    product_id: int
    candidate_product_id: int
    confidence: float
    reasons: list
    status: str


class MatchingOut(BaseModel):
    checked: int
    merged: list[dict]
    pending: list[ReviewOut]


class AnalyticsOut(BaseModel):
    offers_count: int
    in_stock_count: int
    min_price: float | None = None
    max_price: float | None = None
    avg_price: float | None = None
    max_discount: float | None = None
    best_offer_id: int | None = None
    best_store: str | None = None
    price_change: float | None = None


class DashboardOut(BaseModel):
    product: ProductOut
    offers: list[OfferOut]
    history: list[HistoryPointOut]
    analytics: AnalyticsOut
