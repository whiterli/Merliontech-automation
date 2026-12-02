"""Сохраняет причины решений о сопоставлении.

Revision ID: 004_match_reasons
Revises: 003_collection_run_details
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "004_match_reasons"
down_revision = "003_collection_run_details"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = sa.inspect(op.get_bind()).get_columns("product_matches")
    if not any(item["name"] == "reasons" for item in columns):
        document = sa.JSON().with_variant(JSONB(), "postgresql")
        op.add_column("product_matches", sa.Column("reasons", document, nullable=False, server_default="[]"))


def downgrade() -> None:
    op.drop_column("product_matches", "reasons")
