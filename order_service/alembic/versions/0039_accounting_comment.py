"""Комментарий для бухгалтерии в заявке (14.12.2026, Ирина).

Revision ID: 0039_accounting_comment
Revises: 0038_sellers

Виден и правится только администратором; у доставленной заявки показывается крупно.
Аддитивно и идемпотентно.
"""
from alembic import op

revision = "0039_accounting_comment"
down_revision = "0038_sellers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS accounting_comment TEXT")


def downgrade() -> None:
    op.execute("ALTER TABLE orders DROP COLUMN IF EXISTS accounting_comment")
