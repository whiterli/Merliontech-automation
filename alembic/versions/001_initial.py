"""Начальная схема мониторинга цен.

Revision ID: 001_initial
Revises:
Create Date: 2026-11-30

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "001_initial"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Повторный upgrade поверх уже созданных таблиц не пересоздаёт их.
    if sa.inspect(op.get_bind()).has_table("products"):
        return
    op.create_table(
        "products",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=500), nullable=False),
        sa.Column("brand", sa.String(length=255), nullable=True),
        sa.Column("model", sa.String(length=255), nullable=True),
        sa.Column("article", sa.String(length=255), nullable=True),
        sa.Column("category", sa.String(length=255), nullable=True),
        sa.Column("specifications", sa.JSON(), nullable=True),
        sa.Column("search_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("normalized_article", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("merged_into_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["merged_into_id"], ["products.id"]),
    )
    op.create_index("ix_products_brand", "products", ["brand"])
    op.create_index("ix_products_model", "products", ["model"])
    op.create_index("ix_products_article", "products", ["article"])
    op.create_index("ix_products_category", "products", ["category"])
    op.create_index("ix_products_normalized_article", "products", ["normalized_article"])

    op.create_table(
        "stores",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("website", sa.String(length=500), nullable=True),
        sa.Column("normalized_name", sa.String(length=255), nullable=False),
        sa.UniqueConstraint("name"),
        sa.UniqueConstraint("normalized_name"),
    )
    op.create_index("ix_stores_normalized_name", "stores", ["normalized_name"])

    op.create_table(
        "competitor_offers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("store_id", sa.Integer(), nullable=False),
        sa.Column("external_article", sa.String(length=255), nullable=False),
        sa.Column("current_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("old_price", sa.Numeric(12, 2), nullable=True),
        sa.Column("discount", sa.Numeric(5, 2), nullable=True),
        sa.Column("availability", sa.Boolean(), nullable=True),
        sa.Column("promotion", sa.String(length=255), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"]),
        sa.ForeignKeyConstraint(["store_id"], ["stores.id"]),
        sa.UniqueConstraint("product_id", "store_id", name="uq_offer_product_store"),
        sa.UniqueConstraint("store_id", "external_article", name="uq_offer_store_article"),
    )
    op.create_index("ix_competitor_offers_product_id", "competitor_offers", ["product_id"])
    op.create_index("ix_competitor_offers_store_id", "competitor_offers", ["store_id"])
    op.create_index("ix_competitor_offers_updated_at", "competitor_offers", ["updated_at"])

    op.create_table(
        "price_history",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("offer_id", sa.Integer(), nullable=False),
        sa.Column("price", sa.Numeric(12, 2), nullable=False),
        sa.Column("old_price", sa.Numeric(12, 2), nullable=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["offer_id"], ["competitor_offers.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_price_history_offer_id", "price_history", ["offer_id"])
    op.create_index("ix_price_history_recorded_at", "price_history", ["recorded_at"])

    op.create_table(
        "match_reviews",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("candidate_product_id", sa.Integer(), nullable=False),
        sa.Column("confidence", sa.Numeric(5, 4), nullable=False),
        sa.Column("reasons", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"]),
        sa.ForeignKeyConstraint(["candidate_product_id"], ["products.id"]),
    )
    op.create_index("ix_match_reviews_product_id", "match_reviews", ["product_id"])
    op.create_index("ix_match_reviews_candidate_product_id", "match_reviews", ["candidate_product_id"])
    op.create_index("ix_match_reviews_status", "match_reviews", ["status"])


def downgrade() -> None:
    op.drop_table("match_reviews")
    op.drop_table("price_history")
    op.drop_table("competitor_offers")
    op.drop_table("stores")
    op.drop_table("products")
