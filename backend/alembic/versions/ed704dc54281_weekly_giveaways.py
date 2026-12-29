"""Еженедельные розыгрыши и подписанные кнопки."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "ed704dc54281"
down_revision = "f31a9c5e0b42"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("post_versions", sa.Column("giveaway", JSONB))
    op.create_table(
        "giveaways",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "channel_id",
            sa.Uuid(),
            sa.ForeignKey("channels.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("week_of", sa.Date(), nullable=False),
        sa.Column("variants", JSONB, nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column(
            "announcement_id", sa.Uuid(), sa.ForeignKey("posts.id", ondelete="CASCADE"), unique=True
        ),
        sa.Column(
            "result_id", sa.Uuid(), sa.ForeignKey("posts.id", ondelete="RESTRICT"), unique=True
        ),
        sa.Column("prize", sa.Text()),
        sa.Column("closes_at", sa.DateTime(timezone=True)),
        sa.Column("chat_id", sa.BigInteger()),
        sa.Column("channel_username", sa.String(64)),
        sa.Column("bot_username", sa.String(64)),
        sa.Column("contact", sa.String(64)),
        sa.Column("drawn_at", sa.DateTime(timezone=True)),
        sa.Column("winner_ticket", sa.String(12)),
        sa.Column("claim_code", sa.String(24)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("channel_id", "week_of", name="uq_giveaways_channel_week"),
    )
    op.create_table(
        "giveaway_entries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "giveaway_id",
            sa.Uuid(),
            sa.ForeignKey("giveaways.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("telegram_id", sa.BigInteger(), nullable=False),
        sa.Column("ticket", sa.String(12), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("giveaway_id", "telegram_id", name="uq_giveaway_user"),
        sa.UniqueConstraint("giveaway_id", "ticket", name="uq_giveaway_ticket"),
    )


def downgrade() -> None:
    op.drop_table("giveaway_entries")
    op.drop_table("giveaways")
    op.drop_column("post_versions", "giveaway")
