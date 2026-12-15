"""Просьбы Ирины от 14.12.2026 — регрессионные тесты.

* «почему в счетах «договор о поставке»??» — в основании счёта название договора;
* «добавь в счета наверху строчку «счет действителен в течение 3 рабочих дней…»»;
* «чтобы текущие заявки можно было перенести на новую организацию»;
* «комментарий для бухгалтерии. Его должны видеть только админы»;
* «не все организации работали по договору» — галочка «без договора»;
* «с какого счета пойдет нумерация, я уже начала вручную счета выставлять»;
* «скачать эти реквизиты файлом».

Запуск из папки order_service:  pytest tests/test_requests_2026_12_14.py
"""
import io
import os
import sys
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/test")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")
os.environ.setdefault("INTERNAL_API_SECRET", "test-internal-secret")

from app.core.dependencies import TokenUser  # noqa: E402
from app.core.exceptions import ForbiddenError, ValidationError  # noqa: E402
from app.models.document import DocumentStatus, DocumentType  # noqa: E402
from app.models.order import OrderStatus  # noqa: E402
from app.services import (  # noqa: E402
    contract_service, document_export, document_service, order_service, seller_service,
)

ADMIN = TokenUser(id=uuid.uuid4(), role="admin")
MANAGER = TokenUser(id=uuid.uuid4(), role="manager")


def _order(**over):
    base = dict(
        id=uuid.uuid4(), client_id=uuid.uuid4(), organization_id=uuid.uuid4(),
        seller_id=uuid.uuid4(), order_number="ю194", status=OrderStatus.NEW,
        created_at=datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc),
    )
    return SimpleNamespace(**{**base, **over})


def _with_contract(monkeypatch, contract):
    async def active(*_a, **_kw):
        return contract
    monkeypatch.setattr(contract_service, "get_active_contract", active)


# ── Основание счёта ───────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_invoice_basis_uses_contract_title(monkeypatch):
    _with_contract(monkeypatch, SimpleNamespace(contract_number="005-26", signed_at=date(2026, 12, 1)))
    basis = await document_service._invoice_basis(None, _order(), DocumentType.INVOICE, buyer={})
    assert basis == "Договор поставки нефтепродуктов № 005-26 от «01.12.2026»"


@pytest.mark.asyncio
async def test_invoice_basis_without_number_never_says_contract_about_supply(monkeypatch):
    _with_contract(monkeypatch, None)
    basis = await document_service._invoice_basis(None, _order(), DocumentType.INVOICE)
    assert basis == "Договор поставки нефтепродуктов от «14.12.2026»"


@pytest.mark.asyncio
async def test_no_contract_organization_invoice_refers_to_order(monkeypatch):
    # Договор с прежних времён мог остаться — при галочке на него не ссылаемся
    _with_contract(monkeypatch, SimpleNamespace(contract_number="058/06", signed_at=date(2026, 6, 1)))
    basis = await document_service._invoice_basis(
        None, _order(), DocumentType.INVOICE, buyer={"no_contract": True}
    )
    assert basis == "Заявка № ю194 от «14.12.2026»"


# ── Срок действия счёта ───────────────────────────────────────────────────────

NOTE = "Счёт действителен в течение 3 рабочих дней с даты его выставления."


def _invoice_ctx():
    return dict(
        doc_number="0016", issued_at="14.12.2026", seller={"name": "ООО Проба"},
        buyer={"name": "ООО Покупатель"}, basis="", items=[], subtotal=0, vat_rate=22,
        vat_amount=0, total=0, amount_in_words="Ноль рублей 00 копеек",
        validity_note=document_service.INVOICE_VALIDITY_NOTE,
    )


def test_validity_note_is_above_invoice_title():
    html = document_service._get_jinja_env().get_template("invoice.html").render(**_invoice_ctx())
    assert NOTE in html
    assert html.index(NOTE) < html.index("<h1>Счёт на оплату")


def test_validity_note_in_excel():
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(document_export.invoice_xlsx(_invoice_ctx()))).active
    assert ws["A2"].value == NOTE
    assert "0016" in ws["A1"].value


# ── Перенос заявки на другую нашу организацию ─────────────────────────────────

class _DocsDb:
    def __init__(self, docs):
        self._docs = docs

    async def execute(self, _stmt):
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: self._docs))

    async def flush(self):
        pass


def _doc(kind, status=DocumentStatus.SENT, number="0145"):
    return SimpleNamespace(doc_type=kind, status=status, doc_number=number, seller_id=uuid.uuid4())


@pytest.mark.asyncio
async def test_transfer_annuls_invoice_and_asks_to_reissue():
    invoice, poa = _doc(DocumentType.INVOICE), _doc(DocumentType.POA, DocumentStatus.READY)
    assert await order_service._prepare_seller_change(_DocsDb([invoice, poa]), _order()) is True
    assert invoice.status == poa.status == DocumentStatus.CANCELLED


@pytest.mark.asyncio
async def test_transfer_without_documents_does_not_issue_invoice():
    assert await order_service._prepare_seller_change(_DocsDb([]), _order()) is False


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", [DocumentType.TTN, DocumentType.UPD])
async def test_transfer_refused_after_shipping_documents(kind):
    invoice, shipped = _doc(DocumentType.INVOICE), _doc(kind, number="TTN-2026-000001")
    with pytest.raises(ValidationError, match="TTN-2026-000001"):
        await order_service._prepare_seller_change(_DocsDb([invoice, shipped]), _order())
    assert invoice.status == DocumentStatus.SENT  # отказ ничего не тронул


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [OrderStatus.DELIVERED, OrderStatus.CANCELLED])
async def test_transfer_refused_for_closed_order(status):
    with pytest.raises(ValidationError, match="Нельзя сменить организацию"):
        await order_service._prepare_seller_change(_DocsDb([]), _order(status=status))


@pytest.mark.asyncio
async def test_annulled_invoice_cannot_be_sent():
    doc = _doc(DocumentType.INVOICE, DocumentStatus.CANCELLED)
    with pytest.raises(ValidationError, match="аннулирован"):
        await document_service.send_document_to_chat(None, _order(), doc, "t")
    with pytest.raises(ValidationError, match="аннулирован"):
        await document_service.send_document_by_email(None, _order(), doc)


# ── Комментарий для бухгалтерии ───────────────────────────────────────────────

def test_only_admin_edits_accounting_comment():
    order = _order()
    order_service._check_edit_permissions(order, ADMIN, {"accounting_comment"})
    order_service._check_edit_permissions(
        _order(status=OrderStatus.DELIVERED), ADMIN, {"accounting_comment"}
    )
    for actor in (MANAGER, TokenUser(id=order.client_id, role="client"),
                  TokenUser(id=uuid.uuid4(), role="driver")):
        with pytest.raises(ForbiddenError):
            order_service._check_edit_permissions(order, actor, {"accounting_comment"})


# ── Организация без договора ──────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_contract_is_not_created_for_no_contract_organization(monkeypatch):
    seller = SimpleNamespace(id=uuid.uuid4(), code="NEWCO")
    numbers = []

    async def ret(value):
        return value

    async def number(*_a):
        numbers.append(1)
        return "001-26"

    monkeypatch.setattr(contract_service.seller_service, "require_active", lambda *_a: ret(seller))
    monkeypatch.setattr(contract_service, "get_seller_snapshot", lambda *_a: ret({"name": "ООО"}))
    monkeypatch.setattr(contract_service, "_fetch_buyer_legal_profile",
                        lambda *_a, **_kw: ret({"name": "ООО", "no_contract": True}))
    monkeypatch.setattr(contract_service, "_next_contract_number", number)
    _with_contract(monkeypatch, None)

    class Db:
        async def execute(self, *_a):
            pass

    with pytest.raises(contract_service.ContractNotNeeded):
        await contract_service.create_contract(
            Db(), uuid.uuid4(), ADMIN, uuid.uuid4(), seller_id=seller.id
        )
    assert numbers == []  # номер договора не сгорел


# ── С какого номера продолжать счета ──────────────────────────────────────────

class _CounterDb:
    """Сессия-заглушка: запоминает значение счётчика, отдаёт последний выпущенный счёт."""

    def __init__(self, last_issued):
        self.last_issued, self.counter = last_issued, None

    async def execute(self, stmt):
        if stmt.is_insert:
            self.counter = stmt.compile().params
        return SimpleNamespace(scalar_one_or_none=lambda: self.last_issued)


def _patch_seller(monkeypatch, code="NEWCO"):
    async def require(_db, sid):
        return SimpleNamespace(id=sid, code=code, contract_number_style="seq_dash_year")
    monkeypatch.setattr(seller_service, "require", require)


@pytest.mark.asyncio
async def test_invoice_numbering_continues_after_manual_invoices(monkeypatch):
    _patch_seller(monkeypatch)
    db = _CounterDb(last_issued=None)
    await seller_service.set_next_invoice_number(db, uuid.uuid4(), 16, ADMIN)
    year = datetime.now(timezone.utc).year
    assert db.counter["prefix_key"] == f"NEWCO:INV-{year}" and db.counter["last_seq"] == 15


@pytest.mark.asyncio
async def test_invoice_number_cannot_repeat_issued(monkeypatch):
    _patch_seller(monkeypatch)
    with pytest.raises(ValidationError, match="020"):
        await seller_service.set_next_invoice_number(_CounterDb(20), uuid.uuid4(), 20, ADMIN)
    await seller_service.set_next_invoice_number(_CounterDb(20), uuid.uuid4(), 21, ADMIN)


@pytest.mark.asyncio
async def test_invoice_number_admin_only(monkeypatch):
    _patch_seller(monkeypatch)
    with pytest.raises(ForbiddenError):
        await seller_service.set_next_invoice_number(_CounterDb(None), uuid.uuid4(), 5, MANAGER)


# ── Реквизиты файлом ──────────────────────────────────────────────────────────

def test_requisites_file_has_filled_fields_only():
    from docx import Document as Docx
    content = document_export.requisites_docx({
        "name": "ООО «Проба»", "inn": "7800000003", "kpp": None, "bik": "044000002",
        "checking_account": "40702810000000000000",
    })
    rows = [[c.text for c in r.cells] for r in Docx(io.BytesIO(content)).tables[0].rows]
    assert rows == [
        ["Наименование", "ООО «Проба»"], ["ИНН", "7800000003"], ["БИК", "044000002"],
        ["Расчётный счёт", "40702810000000000000"],
    ]
