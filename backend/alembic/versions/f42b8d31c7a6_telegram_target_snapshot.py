"""Фиксация фактического адресата Telegram в согласовании/задаче.

Исторические значения остаются NULL: их нельзя достоверно восстановить из
текущих настроек. При новой отправке требуется повторное согласование.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "f42b8d31c7a6"
down_revision = "f31a9c5e0b42"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("approvals", sa.Column("telegram_target", sa.Text(), nullable=True))
    op.add_column(
        "telegram_approval_messages", sa.Column("telegram_target", sa.Text(), nullable=True)
    )
    op.add_column("publish_jobs", sa.Column("telegram_target", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("publish_jobs", "telegram_target")
    op.drop_column("telegram_approval_messages", "telegram_target")
    op.drop_column("approvals", "telegram_target")
