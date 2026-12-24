"""Version-bound fact-check result; no historical version is silently marked passed."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "d92f4b7c1e35"
down_revision = "c71e82fb93a4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("post_versions", sa.Column("fact_check_status", sa.String(16), nullable=True))
    op.add_column("post_versions", sa.Column("fact_check_hash", sa.String(64), nullable=True))
    op.add_column(
        "post_versions", sa.Column("fact_check_report", postgresql.JSONB(), nullable=True)
    )
    op.add_column(
        "post_versions", sa.Column("fact_check_advice", postgresql.JSONB(), nullable=True)
    )
    op.add_column(
        "post_versions", sa.Column("fact_checked_by_id", postgresql.UUID(), nullable=True)
    )
    op.create_foreign_key(
        "fk_post_versions_fact_checked_by", "post_versions", "users",
        ["fact_checked_by_id"], ["id"], ondelete="SET NULL",
    )
    op.add_column(
        "post_versions", sa.Column("fact_checked_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_constraint("fk_post_versions_fact_checked_by", "post_versions", type_="foreignkey")
    for field in (
        "fact_checked_at", "fact_checked_by_id", "fact_check_advice",
        "fact_check_report", "fact_check_hash", "fact_check_status",
    ):
        op.drop_column("post_versions", field)
