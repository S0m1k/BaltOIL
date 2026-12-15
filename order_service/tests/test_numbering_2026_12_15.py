"""Нумерация новой организации (15.12.2026, Ирина).

«Номер договора следующий 003-26, номер счёта следующий 004. С нового года
нумерация по счетам обнуляется, по договорам продолжается».
"""
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from app.core.dependencies import TokenUser
from app.core.exceptions import ForbiddenError, ValidationError
from app.models.document import Document, DocumentType
from app.services import document_service, seller_numbering, seller_service

ADMIN = TokenUser(id=uuid.uuid4(), role="admin")


class _Counters:
    """Счётчики-upsert: и «+1», и установка заданного значения."""

    def __init__(self, last_issued=None):
        self.values, self.last_issued = {}, last_issued

    async def execute(self, stmt):
        if not stmt.is_insert:
            return SimpleNamespace(scalar_one_or_none=lambda: self.last_issued)
        sql = stmt.compile(dialect=postgresql.dialect())
        key = sql.params.get("prefix_key") or sql.params.get("month_key")
        bump = "RETURNING" in str(sql)
        self.values[key] = self.values.get(key, 0) + 1 if bump else sql.params["last_seq"]
        return SimpleNamespace(scalar_one=lambda: self.values[key])


@pytest.fixture
def newco(monkeypatch):
    async def require(_db, sid):
        return SimpleNamespace(id=sid, code="SZTK", contract_number_style="seq_dash_year")
    monkeypatch.setattr(seller_service, "require", require)


@pytest.mark.asyncio
async def test_starts_from_numbers_irina_gave_and_restarts_invoices_in_january(newco):
    db = _Counters()
    await seller_service.set_numbering(db, uuid.uuid4(), ADMIN, next_invoice=4, next_contract=3)
    year = next(int(k[-4:]) for k in db.values if ":INV-" in k)

    async def invoice(y):
        return await document_service._next_doc_number(db, DocumentType.INVOICE, "SZTK", year=y)

    assert [await invoice(year), await invoice(year)] == ["004", "005"]
    assert await invoice(year + 1) == "001"
    assert db.values["SZTK:GLOBAL"] == 2  # следующий договор — третий


@pytest.mark.asyncio
async def test_old_organisation_restarts_only_from_2027():
    """«Счета с нового года (с 1.1.2027) с 001» — и у «Лидер Диз»; 2026 год не трогаем."""
    db = _Counters()
    db.values.update({"INV": 288, "INV-2026": 72})

    async def invoice(y):
        return await document_service._next_doc_number(db, DocumentType.INVOICE, "LIDER", year=y)

    assert [await invoice(2026), await invoice(2026)] == ["0289", "0290"]
    assert [await invoice(2027), await invoice(2027)] == ["001", "002"]
    assert await invoice(2028) == "001"
    assert [seller_numbering.invoice_numbering_year("LIDER", y) for y in (2026, 2027)] == [0, 2027]


def test_same_invoice_number_allowed_in_another_year():
    uniques = [tuple(c.name for c in u.columns) for u in Document.__table__.constraints
               if type(u).__name__ == "UniqueConstraint"]
    assert uniques == [("seller_id", "numbering_year", "doc_number")]


@pytest.mark.asyncio
async def test_contract_number_cannot_repeat_and_is_admin_only(newco):
    with pytest.raises(ValidationError, match="005"):
        await seller_service.set_next_contract_number(_Counters(5), uuid.uuid4(), 5, ADMIN)
    manager = TokenUser(id=uuid.uuid4(), role="manager")
    with pytest.raises(ForbiddenError):
        await seller_service.set_next_contract_number(_Counters(), uuid.uuid4(), 9, manager)
