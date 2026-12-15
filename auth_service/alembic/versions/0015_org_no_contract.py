"""Организация работает без договора (14.12.2026, Ирина).

Revision ID: 0015
Revises: 0014

organizations.no_contract — галочка «Без договора» в карточке организации: договор
не формируется, в счёте основанием указывается заявка. Аддитивно и идемпотентно,
все существующие организации остаются «с договором».
"""
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE organizations ADD COLUMN IF NOT EXISTS "
        "no_contract BOOLEAN NOT NULL DEFAULT FALSE"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE organizations DROP COLUMN IF EXISTS no_contract")
