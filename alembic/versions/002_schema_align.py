"""Приводит схему 001 к текущим моделям, не удаляя строки и историю цен.

Revision ID: 002_schema_align
Revises: 001_initial
Create Date: 2026-11-30

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "002_schema_align"
down_revision: Union[str, None] = "001_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSON_DOC = sa.JSON().with_variant(JSONB(), "postgresql")


def _inspect():
    return sa.inspect(op.get_bind())


def _columns(table: str) -> set[str]:
    if not _inspect().has_table(table):
        return set()
    return {column["name"] for column in _inspect().get_columns(table)}


def _indexes(table: str) -> set[str]:
    if not _inspect().has_table(table):
        return set()
    return {index["name"] for index in _inspect().get_indexes(table)}


def _checks(table: str) -> set[str]:
    if not _inspect().has_table(table):
        return set()
    return {item["name"] for item in _inspect().get_check_constraints(table) if item.get("name")}


def _rename(table: str, old: str, new: str) -> None:
    columns = _columns(table)
    if old in columns and new not in columns:
        op.alter_column(table, old, new_column_name=new)


def _add(table: str, column: sa.Column) -> None:
    if column.name not in _columns(table):
        op.add_column(table, column)


def _index(name: str, table: str, columns: list[str]) -> None:
    if _inspect().has_table(table) and name not in _indexes(table):
        op.create_index(name, table, columns)


def _sqlite() -> bool:
    return op.get_bind().dialect.name == "sqlite"


def _check(name: str, table: str, expression: str, *, guard: str) -> None:
    if name in _checks(table):
        return
    violations = op.get_bind().execute(sa.text(guard)).scalar() or 0
    if violations:
        return
    if _sqlite():
        with op.batch_alter_table(table) as batch:
            batch.create_check_constraint(name, expression)
        return
    op.create_check_constraint(name, table, expression)


def _foreign_key(name: str, source: str, referent: str, local: list[str], remote: list[str]) -> None:
    if _sqlite():
        with op.batch_alter_table(source) as batch:
            batch.create_foreign_key(name, referent, local, remote, ondelete="RESTRICT")
        return
    op.create_foreign_key(name, source, referent, local, remote, ondelete="RESTRICT")


def upgrade() -> None:
    _rename("products", "specifications", "characteristics")
    _add("products", sa.Column("description", sa.Text(), nullable=True))
    _add("products", sa.Column("image_url", sa.String(length=1000), nullable=True))
    _add("products", sa.Column("origin", sa.String(length=32), nullable=True, server_default="discovered"))
    _add("products", sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.false()))
    _add("stores", sa.Column("logo_url", sa.String(length=1000), nullable=True))
    _add("stores", sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()))
    _add("stores", sa.Column("is_own", sa.Boolean(), nullable=False, server_default=sa.false()))
    _add("stores", sa.Column("created_at", sa.DateTime(timezone=True), nullable=True))

    _rename("competitor_offers", "current_price", "price")
    _rename("competitor_offers", "discount", "discount_percent")
    _rename("competitor_offers", "promotion", "promotion_name")
    if "availability" in _columns("competitor_offers") and "availability_status" not in _columns("competitor_offers"):
        _add("competitor_offers", sa.Column("availability_status", sa.String(length=32), nullable=True))
        op.execute(
            """
            UPDATE competitor_offers
            SET availability_status = CASE
                WHEN availability IS TRUE THEN 'in_stock'
                WHEN availability IS FALSE THEN 'out_of_stock'
                ELSE 'unknown'
            END
            """
        )
        op.drop_column("competitor_offers", "availability")
    _add("competitor_offers", sa.Column("availability_status", sa.String(length=32), nullable=True))
    _add("competitor_offers", sa.Column("stock_quantity", sa.Integer(), nullable=True))
    _add("competitor_offers", sa.Column("promotion_description", sa.Text(), nullable=True))
    _add("competitor_offers", sa.Column("product_url", sa.String(length=1000), nullable=True))
    _add("competitor_offers", sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.false()))
    _add("competitor_offers", sa.Column("collected_at", sa.DateTime(timezone=True), nullable=True))
    _add("competitor_offers", sa.Column("competitor_product_id", sa.Integer(), nullable=True))
    if "collected_at" in _columns("competitor_offers"):
        op.execute(
            "UPDATE competitor_offers SET collected_at = updated_at WHERE collected_at IS NULL"
        )
        op.execute(
            "UPDATE competitor_offers SET availability_status = 'unknown' WHERE availability_status IS NULL"
        )
        op.execute(
            """
            UPDATE competitor_offers
            SET discount_percent = NULL
            WHERE discount_percent IS NOT NULL
              AND (discount_percent < 0 OR discount_percent > 100)
            """
        )

    _add("price_history", sa.Column("discount_percent", sa.Numeric(5, 2), nullable=True))
    _add("price_history", sa.Column("availability_status", sa.String(length=32), nullable=True))
    _add("price_history", sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.false()))

    if "is_own" in _columns("stores"):
        op.execute(
            """
            UPDATE stores
            SET is_own = TRUE
            WHERE normalized_name IN ('ситилинк', 'citilink') OR name = 'Ситилинк'
            """
        )
    if "created_at" in _columns("stores"):
        op.execute("UPDATE stores SET created_at = CURRENT_TIMESTAMP WHERE created_at IS NULL")
    if "origin" in _columns("products"):
        op.execute("UPDATE products SET origin = 'discovered' WHERE origin IS NULL")

    if not _inspect().has_table("categories"):
        op.create_table(
            "categories",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(length=255), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.UniqueConstraint("name", name="uq_categories_name"),
        )
    if "category_id" not in _columns("products"):
        op.add_column("products", sa.Column("category_id", sa.Integer(), nullable=True))
        _foreign_key("fk_products_category_id", "products", "categories", ["category_id"], ["id"])
    op.execute(
        """
        INSERT INTO categories (name)
        SELECT DISTINCT category FROM products
        WHERE category IS NOT NULL
          AND category NOT IN (SELECT name FROM categories)
        """
    )
    op.execute(
        """
        UPDATE products
        SET category_id = (
            SELECT categories.id FROM categories WHERE categories.name = products.category
        )
        WHERE category IS NOT NULL AND category_id IS NULL
        """
    )
    op.execute(
        """
        UPDATE products
        SET origin = 'citilink'
        WHERE id IN (
            SELECT competitor_offers.product_id
            FROM competitor_offers
            JOIN stores ON stores.id = competitor_offers.store_id
            WHERE stores.is_own IS TRUE
        )
        """
    )

    if not _inspect().has_table("competitor_products"):
        op.create_table(
            "competitor_products",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("store_id", sa.Integer(), sa.ForeignKey("stores.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("name", sa.String(length=500), nullable=False),
            sa.Column("brand", sa.String(length=255), nullable=True),
            sa.Column("model", sa.String(length=255), nullable=True),
            sa.Column("article", sa.String(length=255), nullable=False),
            sa.Column("product_url", sa.String(length=1000), nullable=True),
            sa.Column("image_url", sa.String(length=1000), nullable=True),
            sa.Column("characteristics", JSON_DOC, nullable=True),
            sa.Column("normalized_article", sa.String(length=255), nullable=False, server_default=""),
            sa.Column("search_text", sa.Text(), nullable=False, server_default=""),
            sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("store_id", "article", name="uq_competitor_product_store_article"),
        )
    if "competitor_product_id" in _columns("competitor_offers"):
        foreign_keys = _inspect().get_foreign_keys("competitor_offers")
        linked = any("competitor_product_id" in item["constrained_columns"] for item in foreign_keys)
        if not linked:
            _foreign_key(
                "fk_offers_competitor_product_id",
                "competitor_offers",
                "competitor_products",
                ["competitor_product_id"],
                ["id"],
            )

    if not _inspect().has_table("product_matches"):
        op.create_table(
            "product_matches",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id", ondelete="RESTRICT"), nullable=False),
            sa.Column(
                "competitor_product_id",
                sa.Integer(),
                sa.ForeignKey("competitor_products.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column("match_score", sa.Numeric(5, 4), nullable=False),
            sa.Column("match_method", sa.String(length=32), nullable=False),
            sa.Column("match_status", sa.String(length=32), nullable=False, server_default="pending"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint("product_id", "competitor_product_id", name="uq_product_match_pair"),
            sa.CheckConstraint("match_score >= 0 AND match_score <= 1", name="ck_product_matches_score"),
            sa.CheckConstraint(
                "match_status IN ('auto', 'pending', 'confirmed', 'rejected')",
                name="ck_product_matches_status",
            ),
        )
    if not _inspect().has_table("collection_logs"):
        op.create_table(
            "collection_logs",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("store_id", sa.Integer(), sa.ForeignKey("stores.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="running"),
            sa.Column("products_found", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("products_updated", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("errors_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.CheckConstraint(
                "status IN ('running', 'success', 'failed', 'partial')",
                name="ck_collection_logs_status",
            ),
            sa.CheckConstraint(
                "products_found >= 0 AND products_updated >= 0 AND errors_count >= 0",
                name="ck_collection_logs_counts",
            ),
        )
    if not _inspect().has_table("users"):
        op.create_table(
            "users",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("email", sa.String(length=255), nullable=False),
            sa.Column("password_hash", sa.String(length=255), nullable=False),
            sa.Column("role", sa.String(length=32), nullable=False, server_default="viewer"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.UniqueConstraint("email"),
            sa.CheckConstraint("role IN ('admin', 'analyst', 'viewer')", name="ck_users_role"),
        )
    if not _inspect().has_table("system_settings"):
        op.create_table(
            "system_settings",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("setting_key", sa.String(length=100), nullable=False),
            sa.Column("setting_value", JSON_DOC, nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("setting_key"),
        )

    _index("ix_products_name", "products", ["name"])
    _index("ix_products_brand_model", "products", ["brand", "model"])
    _index("ix_products_category_id", "products", ["category_id"])
    _index("ix_offers_store_collected", "competitor_offers", ["store_id", "collected_at"])
    _index("ix_competitor_offers_collected_at", "competitor_offers", ["collected_at"])
    _index("ix_competitor_offers_competitor_product_id", "competitor_offers", ["competitor_product_id"])
    _index("ix_price_history_offer_recorded", "price_history", ["offer_id", "recorded_at"])
    _index("ix_competitor_products_store_id", "competitor_products", ["store_id"])
    _index("ix_competitor_products_name", "competitor_products", ["name"])
    _index("ix_competitor_products_brand_model", "competitor_products", ["brand", "model"])
    _index("ix_competitor_products_article", "competitor_products", ["article"])
    _index("ix_competitor_products_normalized_article", "competitor_products", ["normalized_article"])
    _index("ix_product_matches_product_id", "product_matches", ["product_id"])
    _index("ix_product_matches_competitor_product_id", "product_matches", ["competitor_product_id"])
    _index("ix_product_matches_status", "product_matches", ["match_status"])
    _index("ix_collection_logs_store_id", "collection_logs", ["store_id"])
    _index("ix_collection_logs_store_started", "collection_logs", ["store_id", "started_at"])
    _index("ix_users_email", "users", ["email"])
    _index("ix_system_settings_setting_key", "system_settings", ["setting_key"])

    _check(
        "ck_products_origin",
        "products",
        "origin IN ('citilink', 'discovered')",
        guard="SELECT COUNT(*) FROM products WHERE origin IS NOT NULL AND origin NOT IN ('citilink', 'discovered')",
    )
    _check(
        "ck_offers_price_positive",
        "competitor_offers",
        "price > 0",
        guard="SELECT COUNT(*) FROM competitor_offers WHERE price <= 0",
    )
    _check(
        "ck_offers_old_price_positive",
        "competitor_offers",
        "old_price IS NULL OR old_price > 0",
        guard="SELECT COUNT(*) FROM competitor_offers WHERE old_price IS NOT NULL AND old_price <= 0",
    )
    _check(
        "ck_offers_discount_range",
        "competitor_offers",
        "discount_percent IS NULL OR (discount_percent >= 0 AND discount_percent <= 100)",
        guard="SELECT COUNT(*) FROM competitor_offers WHERE discount_percent IS NOT NULL AND (discount_percent < 0 OR discount_percent > 100)",
    )
    _check(
        "ck_offers_stock_non_negative",
        "competitor_offers",
        "stock_quantity IS NULL OR stock_quantity >= 0",
        guard="SELECT COUNT(*) FROM competitor_offers WHERE stock_quantity IS NOT NULL AND stock_quantity < 0",
    )
    _check(
        "ck_offers_availability_status",
        "competitor_offers",
        "availability_status IN ('in_stock', 'out_of_stock', 'unknown')",
        guard="SELECT COUNT(*) FROM competitor_offers WHERE availability_status IS NULL OR availability_status NOT IN ('in_stock', 'out_of_stock', 'unknown')",
    )
    _check(
        "ck_price_history_price_positive",
        "price_history",
        "price > 0",
        guard="SELECT COUNT(*) FROM price_history WHERE price <= 0",
    )
    _check(
        "ck_price_history_old_price_positive",
        "price_history",
        "old_price IS NULL OR old_price > 0",
        guard=        "SELECT COUNT(*) FROM price_history WHERE old_price IS NOT NULL AND old_price <= 0",
    )
    _replace_history_cascade()


def _replace_history_cascade() -> None:
    """История не должна исчезать вместе с предложением."""
    inspector = _inspect()
    for foreign_key in inspector.get_foreign_keys("price_history"):
        if "offer_id" not in foreign_key["constrained_columns"]:
            continue
        ondelete = str((foreign_key.get("options") or {}).get("ondelete") or "").upper()
        if ondelete != "CASCADE":
            continue
        name = foreign_key.get("name") or "fk_price_history_offer_id"
        if _sqlite():
            with op.batch_alter_table(
                "price_history",
                naming_convention={"fk": "fk_%(table_name)s_%(column_0_name)s"},
            ) as batch:
                batch.drop_constraint(name, type_="foreignkey")
                batch.create_foreign_key(
                    "fk_price_history_offer_id",
                    "competitor_offers",
                    ["offer_id"],
                    ["id"],
                    ondelete="RESTRICT",
                )
            return
        op.drop_constraint(name, "price_history", type_="foreignkey")
        op.create_foreign_key(
            "fk_price_history_offer_id",
            "price_history",
            "competitor_offers",
            ["offer_id"],
            ["id"],
            ondelete="RESTRICT",
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("products") and "category_id" in _columns("products"):
        op.drop_column("products", "category_id")
    for table in ("system_settings", "users", "collection_logs", "product_matches", "competitor_products", "categories"):
        if sa.inspect(op.get_bind()).has_table(table):
            op.drop_table(table)
    _rename("products", "characteristics", "specifications")
    _rename("competitor_offers", "price", "current_price")
    _rename("competitor_offers", "discount_percent", "discount")
    _rename("competitor_offers", "promotion_name", "promotion")
