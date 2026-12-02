from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StoreOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    website: str | None = None
    logo_url: str | None = None
    is_active: bool = True
    is_own: bool = False


class ProductOut(BaseModel):
    id: int
    name: str
    brand: str | None = None
    model: str | None = None
    article: str | None = None
    category_id: int | None = None
    category: str | None = None
    description: str | None = None
    image_url: str | None = None
    specifications: dict = Field(default_factory=dict)
    is_demo: bool = False
    offers_count: int = 0
    min_price: float | None = None
    max_discount: float | None = None


class ProductListOut(BaseModel):
    items: list[ProductOut]
    total: int
    limit: int
    offset: int
    prices_are_demonstrative: bool = False


class OfferOut(BaseModel):
    id: int
    product_id: int
    store: StoreOut
    external_article: str
    current_price: float
    old_price: float | None = None
    discount: float | None = None
    availability: bool | None = None
    availability_status: str | None = None
    stock_quantity: int | None = None
    promotion: str | None = None
    promotion_description: str | None = None
    product_url: str | None = None
    is_demo: bool = False
    updated_at: datetime


class HistoryPointOut(BaseModel):
    id: int
    offer_id: int
    store_name: str
    price: float
    old_price: float | None = None
    availability_status: str | None = None
    is_demo: bool = False
    recorded_at: datetime


class MarketFeedOut(BaseModel):
    offers: list[OfferOut]
    history: list[HistoryPointOut]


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
    description: str | None = None
    image_url: str | None = None
    product_url: str | None = None
    stock_quantity: int | None = None
    promotion_description: str | None = None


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


class ProductMatchOut(BaseModel):
    id: int
    product_id: int
    competitor_product_id: int
    store_name: str
    product_name: str
    competitor_name: str
    competitor_article: str
    match_score: float
    match_method: str
    match_status: str
    reasons: list[str] = Field(default_factory=list)
    created_at: datetime
    verified_at: datetime | None = None


class ProductPriceAnalyticsOut(BaseModel):
    product_id: int
    min_competitor_price: float | None = None
    max_competitor_price: float | None = None
    citilink_price: float | None = None
    price_gap: float | None = None
    deviation_percent: float | None = None
    best_store: str | None = None
    best_price: float | None = None
    in_stock_offers: int = 0
    out_of_stock_offers: int = 0
    unknown_availability_offers: int = 0
    period_days: int = 30
    period_price_change: float | None = None
    prices_are_demonstrative: bool = False


class DiscountRowOut(BaseModel):
    product_id: int
    product_name: str
    store: str
    discount_percent: float
    is_demo: bool = False


class PromotionRowOut(BaseModel):
    store: str
    promotions: int


class AvailabilitySummaryOut(BaseModel):
    offers: dict[str, int]
    products: dict[str, int]


class CollectedOfferOut(BaseModel):
    query_article: str | None = None
    product_name: str
    article: str
    price: float
    url: str | None = None
    offer_id: int
    product_id: int
    created_offer: bool
    match_status: str


class SourceRunOut(BaseModel):
    is_demo: bool = False
    key: str
    store: str
    status: str
    products_requested: int = 0
    products_found: int = 0
    offers_saved: int = 0
    offers_updated: int = 0
    not_found: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    limitation: str | None = None
    log_id: int | None = None
    offers: list[CollectedOfferOut] = Field(default_factory=list)


class CollectionRunOut(BaseModel):
    sources: list[SourceRunOut]


class CollectionLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    store_id: int | None = None
    source: str | None = None
    started_at: datetime
    finished_at: datetime | None = None
    status: str
    products_found: int
    products_updated: int
    errors_count: int
    error_message: str | None = None
    checked_count: int = 0
    found_count: int = 0
    error_count: int = 0
    error_text: str | None = None
    duration_ms: int | None = None
    outcome_counts: dict[str, int] = Field(default_factory=dict)
    is_demo: bool = False

    @field_validator("started_at", "finished_at")
    @classmethod
    def retain_utc_offset(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value


CollectionStatus = Literal["success", "partial", "failed"]


class CollectionHistoryOut(BaseModel):
    items: list[CollectionLogOut]
    total: int
    limit: int
    offset: int


class CollectionSourceOut(BaseModel):
    source: str
    status: CollectionStatus | Literal["never_run"]
    last_run: CollectionLogOut | None = None


class CurrentRunOut(BaseModel):
    started_at: datetime
    trigger: str
    sources: list[str] | None = None


class CatalogSourceOut(BaseModel):
    key: str
    name: str
    is_demo: bool = False


class SchedulerJobOut(BaseModel):
    id: str
    next_run_at: datetime | None = None


class CollectionStatusOut(BaseModel):
    running: bool
    current: CurrentRunOut | None = None
    scheduler_enabled: bool
    parsers_interval_minutes: int
    jobs: list[SchedulerJobOut] = Field(default_factory=list)
    last_run: CollectionLogOut | None = None
    catalog_sources: list[CatalogSourceOut] = Field(default_factory=list)


class TrendPointOut(BaseModel):
    day: str
    price: float | None = None


class AvailabilityBreakdownOut(BaseModel):
    in_stock: int = 0
    out_of_stock: int = 0
    unknown: int = 0


class CatalogOverviewOut(BaseModel):
    """KPI главной страницы. Считается на сервере одним проходом."""

    products_tracked: int = 0
    products_with_offers: int = 0
    stores_with_offers: int = 0
    offers_total: int = 0
    offers_in_stock: int = 0
    discount_offers: int = 0
    products_with_discount: int = 0
    best_discount: float | None = None
    min_competitor_price: float | None = None
    last_collected_at: datetime | None = None
    availability: AvailabilityBreakdownOut = Field(default_factory=AvailabilityBreakdownOut)
    trend_days: int = 30
    trend: list[TrendPointOut] = Field(default_factory=list)

    @field_validator("last_collected_at")
    @classmethod
    def retain_utc_offset(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value
