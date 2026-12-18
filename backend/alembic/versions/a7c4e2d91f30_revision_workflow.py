"""Доработка публикаций: REVISION, комментарий ревьюера, история запросов.

Revision ID: a7c4e2d91f30
Revises: f2a1c9d7b3e4
Create Date: 2026-12-17
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a7c4e2d91f30"
down_revision: str | None = "f2a1c9d7b3e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("posts", sa.Column("revision_comment", sa.Text(), nullable=True))
    op.add_column(
        "posts", sa.Column("revision_requested_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("posts", sa.Column("revision_requested_by_id", sa.UUID(), nullable=True))
    op.add_column(
        "posts",
        sa.Column("revision_round", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_foreign_key(
        "posts_revision_requested_by_id_fkey",
        "posts",
        "users",
        ["revision_requested_by_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_table(
        "post_revisions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("post_id", sa.UUID(), nullable=False),
        sa.Column("post_version_id", sa.UUID(), nullable=False),
        sa.Column("requested_by_id", sa.UUID(), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="open"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("addressed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("addressed_version_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["post_id"], ["posts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["post_version_id"], ["post_versions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requested_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["addressed_version_id"], ["post_versions.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_post_revisions_post", "post_revisions", ["post_id"], unique=False)
    op.create_index("ix_post_revisions_status", "post_revisions", ["status"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_post_revisions_status", table_name="post_revisions")
    op.drop_index("ix_post_revisions_post", table_name="post_revisions")
    op.drop_table("post_revisions")
    op.drop_constraint("posts_revision_requested_by_id_fkey", "posts", type_="foreignkey")
    op.drop_column("posts", "revision_round")
    op.drop_column("posts", "revision_requested_by_id")
    op.drop_column("posts", "revision_requested_at")
    op.drop_column("posts", "revision_comment")
