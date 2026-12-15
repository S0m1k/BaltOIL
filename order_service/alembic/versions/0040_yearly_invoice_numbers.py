"""Счета новой организации нумеруются заново каждый год (15.12.2026, Ирина).

«С нового года нумерация по счетам обнуляется, по договорам продолжается».
Номер счёта был уникален в пределах организации навсегда, и второй «001» в
январе не создался бы. numbering_year — год ряда; 0 — ряд без сброса (все уже
выпущенные документы и прежняя организация), для них уникальность прежняя.

Revision ID: 0040_yearly_invoice_numbers
Revises: 0039_accounting_comment
"""
from alembic import op

revision = "0040_yearly_invoice_numbers"
down_revision = "0039_accounting_comment"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS numbering_year SMALLINT NOT NULL DEFAULT 0"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_documents_seller_year_doc_number "
        "ON documents (seller_id, numbering_year, doc_number)"
    )
    op.execute("DROP INDEX IF EXISTS uq_documents_seller_doc_number")


def downgrade() -> None:
    # Упадёт, если номера разных лет уже совпали: тихо терять счета нельзя.
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_documents_seller_doc_number "
        "ON documents (seller_id, doc_number)"
    )
    op.execute("DROP INDEX IF EXISTS uq_documents_seller_year_doc_number")
    op.execute("ALTER TABLE documents DROP COLUMN IF EXISTS numbering_year")
