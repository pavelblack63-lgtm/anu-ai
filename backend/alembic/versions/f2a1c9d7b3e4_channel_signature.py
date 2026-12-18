"""Подпись автора канала.

Revision ID: f2a1c9d7b3e4
Revises: e1b7c4a92d05
Create Date: 2026-12-04
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "f2a1c9d7b3e4"
down_revision = "e1b7c4a92d05"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("channels", sa.Column("signature", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("channels", "signature")
