"""Схема мониторинга цен.

Колонки, которые читает текущий API, сохранены как атрибуты Python
(`specifications`, `current_price`, `discount`, `promotion`). В PostgreSQL
они называются так, как в модели данных: `characteristics`, `price`,
`discount_percent`, `promotion_name`.
"""

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import JSON

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def json_document():
    """JSON в SQLite и JSONB в PostgreSQL."""
    return JSON().with_variant(JSONB, "postgresql")


def status_from_availability(value: bool | None) -> str:
    if value is True:
        return "in_stock"
    if value is False:
        return "out_of_stock"
    return "unknown"


def availability_from_status(value: str | None) -> bool | None:
    if value == "in_stock":
        return True
    if value == "out_of_stock":
        return False
    return None


MATCH_AUTO = "auto"
MATCH_PENDING = "pending"
MATCH_CONFIRMED = "confirmed"
MATCH_REJECTED = "rejected"
LOCKED_MATCH_STATUSES = (MATCH_CONFIRMED, MATCH_REJECTED)


class Category(Base):
    """Категория каталога. Новая категория — новая строка, не изменение схемы."""

    __tablename__ = "categories"
    __table_args__ = (UniqueConstraint("name", name="uq_categories_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)

    products: Mapped[list["Product"]] = relationship(back_populates="category_ref")


class Product(Base):
    """Товар каталога Ситилинка или карточка, открытая из предложения без уверенного совпадения."""

    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("origin IN ('citilink', 'discovered')", name="ck_products_origin"),
        Index("ix_products_brand_model", "brand", "model"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(500), index=True)
    brand: Mapped[str | None] = mapped_column(String(255), index=True)
    model: Mapped[str | None] = mapped_column(String(255), index=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="RESTRICT"), index=True)
    # Имя категории для текущего API и поиска. Пишется вместе с category_id.
    category: Mapped[str | None] = mapped_column(String(255), index=True)
    article: Mapped[str | None] = mapped_column(String(255), index=True)
    description: Mapped[str | None] = mapped_column(Text)
    specifications: Mapped[dict | None] = mapped_column("characteristics", json_document(), default=dict)
    image_url: Mapped[str | None] = mapped_column(String(1000))
    search_text: Mapped[str] = mapped_column(Text, default="")
    normalized_article: Mapped[str] = mapped_column(String(255), default="", index=True)
    origin: Mapped[str] = mapped_column(String(32), default="discovered")
    is_demo: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        comment="Демонстрационная карточка: цены в связанных строках не рыночные",
    )
    merged_into_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    category_ref: Mapped[Category | None] = relationship(back_populates="products")
    offers: Mapped[list["CompetitorOffer"]] = relationship(back_populates="product")
    matches: Mapped[list["ProductMatch"]] = relationship(back_populates="product")


class Store(Base):
    """Магазин. Ситилинк тоже здесь: его цена — точка сравнения, is_own = true."""

    __tablename__ = "stores"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True)
    website: Mapped[str | None] = mapped_column(String(500))
    logo_url: Mapped[str | None] = mapped_column(String(1000))
    normalized_name: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_own: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    offers: Mapped[list["CompetitorOffer"]] = relationship(back_populates="store")
    listings: Mapped[list["CompetitorProduct"]] = relationship(back_populates="store")
    collection_logs: Mapped[list["CollectionLog"]] = relationship(back_populates="store")


class CompetitorProduct(Base):
    """Карточка товара на витрине магазина. Одна и та же модель в разных магазинах — разные строки."""

    __tablename__ = "competitor_products"
    __table_args__ = (
        UniqueConstraint("store_id", "article", name="uq_competitor_product_store_article"),
        Index("ix_competitor_products_brand_model", "brand", "model"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id", ondelete="RESTRICT"), index=True)
    name: Mapped[str] = mapped_column(String(500), index=True)
    brand: Mapped[str | None] = mapped_column(String(255), index=True)
    model: Mapped[str | None] = mapped_column(String(255), index=True)
    article: Mapped[str] = mapped_column(String(255), index=True)
    product_url: Mapped[str | None] = mapped_column(String(1000))
    image_url: Mapped[str | None] = mapped_column(String(1000))
    characteristics: Mapped[dict | None] = mapped_column(json_document(), default=dict)
    normalized_article: Mapped[str] = mapped_column(String(255), default="", index=True)
    search_text: Mapped[str] = mapped_column(Text, default="")
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    store: Mapped[Store] = relationship(back_populates="listings")
    offers: Mapped[list["CompetitorOffer"]] = relationship(back_populates="competitor_product")
    matches: Mapped[list["ProductMatch"]] = relationship(back_populates="competitor_product")


class ProductMatch(Base):
    """Связь товара Ситилинка с карточкой магазина. Низкая уверенность не получает статус auto."""

    __tablename__ = "product_matches"
    __table_args__ = (
        UniqueConstraint("product_id", "competitor_product_id", name="uq_product_match_pair"),
        CheckConstraint("match_score >= 0 AND match_score <= 1", name="ck_product_matches_score"),
        CheckConstraint(
            "match_status IN ('auto', 'pending', 'confirmed', 'rejected')",
            name="ck_product_matches_status",
        ),
        Index("ix_product_matches_status", "match_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"), index=True)
    competitor_product_id: Mapped[int] = mapped_column(
        ForeignKey("competitor_products.id", ondelete="RESTRICT"),
        index=True,
    )
    match_score: Mapped[Decimal] = mapped_column(Numeric(5, 4))
    match_method: Mapped[str] = mapped_column(String(32))
    match_status: Mapped[str] = mapped_column(String(32), default=MATCH_PENDING)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    review_evidence: Mapped[dict | None] = mapped_column(json_document(), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    product: Mapped[Product] = relationship(back_populates="matches")
    competitor_product: Mapped[CompetitorProduct] = relationship(back_populates="matches")


class CompetitorOffer(Base):
    """Актуальное предложение. Предыдущая цена остаётся в price_history и здесь не перезаписывается."""

    __tablename__ = "competitor_offers"
    __table_args__ = (
        UniqueConstraint("product_id", "store_id", name="uq_offer_product_store"),
        UniqueConstraint("store_id", "external_article", name="uq_offer_store_article"),
        CheckConstraint("price > 0", name="ck_offers_price_positive"),
        CheckConstraint("old_price IS NULL OR old_price > 0", name="ck_offers_old_price_positive"),
        CheckConstraint(
            "discount_percent IS NULL OR (discount_percent >= 0 AND discount_percent <= 100)",
            name="ck_offers_discount_range",
        ),
        CheckConstraint(
            "stock_quantity IS NULL OR stock_quantity >= 0",
            name="ck_offers_stock_non_negative",
        ),
        CheckConstraint(
            "availability_status IN ('in_stock', 'out_of_stock', 'unknown')",
            name="ck_offers_availability_status",
        ),
        Index("ix_offers_store_collected", "store_id", "collected_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"), index=True)
    competitor_product_id: Mapped[int | None] = mapped_column(
        ForeignKey("competitor_products.id", ondelete="RESTRICT"),
        index=True,
    )
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id", ondelete="RESTRICT"), index=True)
    external_article: Mapped[str] = mapped_column(String(255))
    current_price: Mapped[Decimal] = mapped_column("price", Numeric(12, 2))
    old_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    discount: Mapped[Decimal | None] = mapped_column("discount_percent", Numeric(5, 2))
    availability_status: Mapped[str] = mapped_column(String(32), default="unknown")
    stock_quantity: Mapped[int | None] = mapped_column(Integer)
    promotion: Mapped[str | None] = mapped_column("promotion_name", String(500))
    promotion_description: Mapped[str | None] = mapped_column(Text)
    product_url: Mapped[str | None] = mapped_column(String(1000))
    is_demo: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        comment="Демонстрационная цена, не рыночные данные",
    )
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    product: Mapped[Product] = relationship(back_populates="offers")
    competitor_product: Mapped[CompetitorProduct | None] = relationship(back_populates="offers")
    store: Mapped[Store] = relationship(back_populates="offers")
    history: Mapped[list["PriceHistory"]] = relationship(back_populates="offer")


class PriceHistory(Base):
    """Точка наблюдения. Строка не обновляется следующим сбором."""

    __tablename__ = "price_history"
    __table_args__ = (
        CheckConstraint("price > 0", name="ck_price_history_price_positive"),
        CheckConstraint("old_price IS NULL OR old_price > 0", name="ck_price_history_old_price_positive"),
        CheckConstraint(
            "discount_percent IS NULL OR (discount_percent >= 0 AND discount_percent <= 100)",
            name="ck_price_history_discount_range",
        ),
        CheckConstraint(
            "availability_status IS NULL OR availability_status IN ('in_stock', 'out_of_stock', 'unknown')",
            name="ck_price_history_availability_status",
        ),
        Index("ix_price_history_offer_recorded", "offer_id", "recorded_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    offer_id: Mapped[int] = mapped_column(
        ForeignKey("competitor_offers.id", ondelete="RESTRICT"),
        index=True,
    )
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    old_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    discount_percent: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    availability_status: Mapped[str | None] = mapped_column(String(32))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    offer: Mapped[CompetitorOffer] = relationship(back_populates="history")


class MatchReview(Base):
    """Пара канонических карточек, которые нельзя слить автоматически."""

    __tablename__ = "match_reviews"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"), index=True)
    candidate_product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"), index=True)
    confidence: Mapped[Decimal] = mapped_column(Numeric(5, 4))
    reasons: Mapped[list] = mapped_column(json_document(), default=list)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CollectionLog(Base):
    """Один запуск сбора по магазину."""

    __tablename__ = "collection_logs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'success', 'failed', 'partial')",
            name="ck_collection_logs_status",
        ),
        CheckConstraint("products_found >= 0 AND products_updated >= 0 AND errors_count >= 0", name="ck_collection_logs_counts"),
        Index("ix_collection_logs_store_started", "store_id", "started_at"),
        Index("ix_collection_logs_source_started_at", "source", "started_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int | None] = mapped_column(ForeignKey("stores.id", ondelete="RESTRICT"), index=True)
    source: Mapped[str | None] = mapped_column(String(255), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(32), default="running")
    products_found: Mapped[int] = mapped_column(Integer, default=0)
    products_updated: Mapped[int] = mapped_column(Integer, default=0)
    errors_count: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text)
    checked_count: Mapped[int] = mapped_column(Integer, default=0)
    found_count: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    error_text: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    outcome_counts: Mapped[dict] = mapped_column(json_document(), default=dict)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    store: Mapped[Store | None] = relationship(back_populates="collection_logs")


class User(Base):
    """Пользователь системы. Пароль хранится только как хеш."""

    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role IN ('admin', 'analyst', 'viewer')", name="ck_users_role"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(32), default="viewer")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class SystemSetting(Base):
    """Пара ключ/значение. Новая настройка не требует миграции."""

    __tablename__ = "system_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    setting_key: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    setting_value: Mapped[dict | list | str | int | float | bool | None] = mapped_column(json_document())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
