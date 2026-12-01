"""Хранит основание и наблюдение для ручной проверки предложения."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "004_match_evidence"
down_revision = "003_collection_run_details"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = sa.inspect(op.get_bind()).get_columns("product_matches")
    if not any(item["name"] == "review_evidence" for item in columns):
        op.add_column(
            "product_matches",
            sa.Column("review_evidence", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=True),
        )


def downgrade() -> None:
    op.drop_column("product_matches", "review_evidence")
