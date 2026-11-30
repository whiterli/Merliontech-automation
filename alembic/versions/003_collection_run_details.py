"""Добавляет в журнал сбора источник, длительность и исходы запросов.

Revision ID: 003_collection_run_details
Revises: 002_schema_align
"""

import sqlalchemy as sa
from alembic import op

revision = "003_collection_run_details"
down_revision = "002_schema_align"
branch_labels = None
depends_on = None


def _columns(table: str) -> set[str]:
    if not sa.inspect(op.get_bind()).has_table(table):
        return set()
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def _add(table: str, column: sa.Column) -> None:
    if column.name not in _columns(table):
        op.add_column(table, column)


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("collection_logs"):
        return
    _add("collection_logs", sa.Column("source", sa.String(length=255), nullable=True))
    _add("collection_logs", sa.Column("checked_count", sa.Integer(), nullable=False, server_default="0"))
    _add("collection_logs", sa.Column("found_count", sa.Integer(), nullable=False, server_default="0"))
    _add("collection_logs", sa.Column("error_count", sa.Integer(), nullable=False, server_default="0"))
    _add("collection_logs", sa.Column("error_text", sa.Text(), nullable=True))
    _add("collection_logs", sa.Column("duration_ms", sa.Integer(), nullable=True))
    _add("collection_logs", sa.Column("outcome_counts", sa.JSON(), nullable=False, server_default=sa.text("'{}'")))
    op.execute(
        """
        UPDATE collection_logs
        SET source = (
            SELECT stores.name FROM stores WHERE stores.id = collection_logs.store_id
        )
        WHERE source IS NULL AND store_id IS NOT NULL
        """
    )
    op.execute("UPDATE collection_logs SET outcome_counts = '{}' WHERE outcome_counts IS NULL")
    store_id = next(column for column in sa.inspect(op.get_bind()).get_columns("collection_logs") if column["name"] == "store_id")
    if not store_id["nullable"]:
        if op.get_bind().dialect.name == "sqlite":
            with op.batch_alter_table("collection_logs") as batch:
                batch.alter_column("store_id", existing_type=sa.Integer(), nullable=True)
        else:
            op.alter_column("collection_logs", "store_id", existing_type=sa.Integer(), nullable=True)
    indexes = {index["name"] for index in sa.inspect(op.get_bind()).get_indexes("collection_logs")}
    if "ix_collection_logs_source_started_at" not in indexes:
        op.create_index("ix_collection_logs_source_started_at", "collection_logs", ["source", "started_at"])


def downgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("collection_logs"):
        return
    indexes = {index["name"] for index in sa.inspect(op.get_bind()).get_indexes("collection_logs")}
    if "ix_collection_logs_source_started_at" in indexes:
        op.drop_index("ix_collection_logs_source_started_at", table_name="collection_logs")
    for name in ("outcome_counts", "duration_ms", "error_text", "error_count", "found_count", "checked_count", "source"):
        if name in _columns("collection_logs"):
            op.drop_column("collection_logs", name)
