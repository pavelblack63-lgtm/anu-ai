"""Хранение отзывов access-токенов в PostgreSQL."""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "f31a9c5e0b42"
down_revision = "d6e9f2a4b7c1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "revoked_access_tokens",
        sa.Column("jti", sa.Text(), primary_key=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_revoked_access_tokens_expires_at", "revoked_access_tokens", ["expires_at"])


def downgrade() -> None:
    op.drop_table("revoked_access_tokens")
