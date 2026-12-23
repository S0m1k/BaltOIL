"""Продавцы (наши организации): нумерация, выбор продавца заявки, права.

08.12.2026, Ирина: вторая наша организация, отдельная нумерация, договоры
номер-год (005-26). Заявка выбирает, от какой организации она; счета и договоры
новой организации нумеруются с нуля. Номера основного продавца (СЗТК) не
сдвигаются: «0145» у счетов, «058/06» у договоров.

БД не поднимаем: счётчики эмулируются заглушкой сессии (как в test_ttn_number).
Запуск из папки order_service:  pytest tests/test_sellers.py
"""
import os
import sys
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/test")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")
os.environ.setdefault("INTERNAL_API_SECRET", "test-internal-secret")

import pytest  # noqa: E402
from sqlalchemy.dialects import postgresql  # noqa: E402

from app.core.dependencies import TokenUser  # noqa: E402
from app.core.exceptions import ForbiddenError, ValidationError  # noqa: E402
from app.models.document import DocumentType  # noqa: E402
from app.models.order import Order, OrderKind, OrderStatus, PaymentType  # noqa: E402
from app.models.seller import Seller  # noqa: E402
from app.schemas.order import OrderCreateRequest, OrderUpdateRequest  # noqa: E402
from app.services import (  # noqa: E402
    contract_service, document_service, order_service, seller_media,
    seller_numbering, seller_service, ttn_number,
)
from app.services.client_context import ClientContext  # noqa: E402
from app.services.ttn_number import TtnKind, counter_key, generate_ttn_number  # noqa: E402

DEFAULT_ID, SECOND_ID = uuid.uuid4(), uuid.uuid4()


def _seller(code, *, id=None, default=False, active=True, style="seq_slash_month"):
    return Seller(
        id=id or uuid.uuid4(), code=code, title=f"Орг {code}", is_default=default,
        is_active=active, contract_number_style=style,
    )


DEFAULT = _seller("LIDER", id=DEFAULT_ID, default=True)
SECOND = _seller("SECOND", id=SECOND_ID, style="seq_dash_year")


class _Res:
    def __init__(self, v):
        self._v = v

    def scalar_one(self):
        return self._v


class CounterSession:
    """Эмулирует upsert-счётчики: ключ берётся из параметров INSERT ... ON CONFLICT."""

    def __init__(self, seed=None):
        self.counters = dict(seed or {})

    async def execute(self, stmt):
        params = stmt.compile(dialect=postgresql.dialect()).params
        key = next(params[k] for k in ("prefix_key", "month_key", "kind") if k in params)
        self.counters[key] = self.counters.get(key, 0) + 1
        return _Res(self.counters[key])


# ── Чистые правила нумерации ──────────────────────────────────────────────────

def test_default_seller_keeps_legacy_counter_keys():
    assert seller_numbering.invoice_counter_key("LIDER", 2026) == "INV"
    assert seller_numbering.doc_counter_key("LIDER", "TTN", 2026) == "TTN-2026"
    assert seller_numbering.contract_counter_key("LIDER") == "GLOBAL"
    assert counter_key(TtnKind.COMPANY, 2026, "LIDER") == "ttn-2026"
    assert counter_key(TtnKind.COMPANY, 2026) == "ttn-2026"  # без продавца — как раньше
    assert counter_key(TtnKind.INDIVIDUAL, 2026, "LIDER") == "ttn-2026-individual"


def test_second_seller_gets_prefixed_keys():
    assert seller_numbering.invoice_counter_key("SECOND", 2026) == "SECOND:INV-2026"
    assert seller_numbering.doc_counter_key("SECOND", "UPD", 2026) == "SECOND:UPD-2026"
    assert seller_numbering.contract_counter_key("SECOND") == "SECOND:GLOBAL"
    assert counter_key(TtnKind.COMPANY, 2026, "SECOND") == "SECOND:ttn-2026"


def test_contract_number_formats():
    assert seller_numbering.format_contract_number("seq_slash_month", 58, month=6, year=2026) == "058/06"
    assert seller_numbering.format_contract_number("seq_dash_year", 5, month=12, year=2026) == "005-26"
    assert seller_numbering.format_contract_number("seq_dash_year", 1, month=1, year=2027) == "001-27"


# ── Счета / ТТН-документы по продавцу ─────────────────────────────────────────

@pytest.mark.asyncio
async def test_default_seller_invoice_continues_existing_series():
    db = CounterSession({"INV": 144})
    assert await document_service._next_doc_number(db, DocumentType.INVOICE, "LIDER") == "0145"
    assert await document_service._next_doc_number(db, DocumentType.INVOICE_FINAL) == "0146"
    assert db.counters["INV"] == 146


@pytest.mark.asyncio
async def test_second_seller_invoice_starts_from_zero_and_does_not_touch_default():
    db = CounterSession({"INV": 144})
    assert await document_service._next_doc_number(db, DocumentType.INVOICE, "SECOND") == "001"
    assert await document_service._next_doc_number(db, DocumentType.INVOICE, "SECOND") == "002"
    assert db.counters["INV"] == 144  # счётчик основного продавца не сдвинулся


@pytest.mark.asyncio
async def test_ttn_upd_poa_documents_are_per_seller():
    year = datetime.now(timezone.utc).year
    db = CounterSession({f"TTN-{year}": 41})
    assert await document_service._next_doc_number(db, DocumentType.TTN, "LIDER") == f"TTN-{year}-000042"
    assert await document_service._next_doc_number(db, DocumentType.TTN, "SECOND") == f"TTN-{year}-000001"
    assert await document_service._next_doc_number(db, DocumentType.UPD, "SECOND") == f"UPD-{year}-000001"
    assert db.counters[f"TTN-{year}"] == 42


@pytest.mark.asyncio
async def test_order_ttn_number_per_seller():
    now = datetime(2026, 6, 1, tzinfo=timezone.utc)
    db = CounterSession({"ttn-2026": 41})
    assert await generate_ttn_number(db, TtnKind.COMPANY, now=now) == "ТТН-2026-Ю000042"
    assert await generate_ttn_number(db, TtnKind.COMPANY, now=now, seller_code="SECOND") == "ТТН-2026-Ю000001"
    assert db.counters["ttn-2026"] == 42


# ── Договоры по продавцу ──────────────────────────────────────────────────────

class _FrozenDT(datetime):
    frozen = datetime(2026, 12, 8, tzinfo=timezone.utc)

    @classmethod
    def now(cls, tz=None):
        return cls.frozen


@pytest.mark.asyncio
async def test_default_seller_contract_number_unchanged(monkeypatch):
    monkeypatch.setattr(contract_service, "datetime", _FrozenDT)
    db = CounterSession({"GLOBAL": 57})
    assert await contract_service._next_contract_number(db, DEFAULT) == "058/12"


@pytest.mark.asyncio
async def test_second_seller_contracts_continue_into_new_year(monkeypatch):
    """15.12.2026, Ирина: «по договорам нумерация продолжается»."""
    monkeypatch.setattr(contract_service, "datetime", _FrozenDT)
    db = CounterSession({"GLOBAL": 57})
    assert await contract_service._next_contract_number(db, SECOND) == "001-26"
    assert await contract_service._next_contract_number(db, SECOND) == "002-26"
    assert db.counters["GLOBAL"] == 57
    _FrozenDT.frozen = datetime(2027, 1, 15, tzinfo=timezone.utc)
    try:
        assert await contract_service._next_contract_number(db, SECOND) == "003-27"
    finally:
        _FrozenDT.frozen = datetime(2026, 12, 8, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_contract_number_uniqueness_is_scoped_to_seller():
    captured = {}

    class Db:
        async def execute(self, stmt):
            captured["sql"] = str(stmt.compile(dialect=postgresql.dialect()))
            return SimpleNamespace(first=lambda: None)

    await contract_service._ensure_number_free(Db(), SECOND_ID, "001-26")
    assert "seller_id" in captured["sql"]


# ── Факсимиле по продавцу ─────────────────────────────────────────────────────

def test_signature_paths_default_falls_back_to_global_file(tmp_path):
    (tmp_path / "legal").mkdir()
    (tmp_path / "legal" / "signature.png").write_bytes(b"x")
    # исторический продавец без своего файла — прежний глобальный файл
    assert seller_media.find_existing(tmp_path, DEFAULT_ID, "LIDER", "signature.png") == (
        tmp_path / "legal" / "signature.png"
    )
    # вторая организация чужую подпись НЕ получает
    assert seller_media.find_existing(tmp_path, SECOND_ID, "SECOND", "signature.png") is None
    own = seller_media.write_path(tmp_path, SECOND_ID, "signature.png")
    own.parent.mkdir(parents=True)
    own.write_bytes(b"y")
    assert seller_media.find_existing(tmp_path, SECOND_ID, "SECOND", "signature.png") == own


# ── Выбор продавца при создании заявки ────────────────────────────────────────

def test_choose_staff_explicit_wins():
    assert seller_service.choose_order_seller_id(
        is_staff=True, requested_id=SECOND_ID, default_id=DEFAULT_ID,
    ) == SECOND_ID


def test_choose_client_requested_seller_is_ignored():
    assert seller_service.choose_order_seller_id(
        is_staff=False, requested_id=SECOND_ID, default_id=DEFAULT_ID,
    ) == DEFAULT_ID


MANAGER = TokenUser(id=uuid.uuid4(), role="manager")
CLIENT_USER = TokenUser(id=uuid.uuid4(), role="client")


def _patch_sellers(monkeypatch, *, default=DEFAULT, registry=None):
    registry = registry or {DEFAULT_ID: DEFAULT, SECOND_ID: SECOND}

    async def get_default(db):
        return default

    async def get_by_id(db, sid):
        return registry.get(sid)

    monkeypatch.setattr(seller_service, "get_default", get_default)
    monkeypatch.setattr(seller_service, "get_by_id", get_by_id)


@pytest.mark.asyncio
async def test_resolve_staff_explicit_seller(monkeypatch):
    _patch_sellers(monkeypatch)
    s = await seller_service.resolve_order_seller(None, MANAGER, SECOND_ID)
    assert s.id == SECOND_ID


@pytest.mark.asyncio
async def test_resolve_client_cannot_choose_seller(monkeypatch):
    _patch_sellers(monkeypatch)
    s = await seller_service.resolve_order_seller(None, CLIENT_USER, SECOND_ID)
    assert s.id == DEFAULT_ID


@pytest.mark.asyncio
async def test_new_default_seller_is_used_for_every_order_without_explicit_choice(monkeypatch):
    """13.12.2026, Ирина: «по умолчанию новая организация».

    Раньше без выбора брался продавец из единственного договора клиента — у всех
    старых клиентов это СЗТК, и новая организация до их заявок не дошла бы.
    """
    new_default = _seller("NEWCO", default=True)
    _patch_sellers(monkeypatch, default=new_default,
                   registry={DEFAULT_ID: DEFAULT, new_default.id: new_default})
    for actor in (MANAGER, CLIENT_USER):
        assert (await seller_service.resolve_order_seller(None, actor, None)).id == new_default.id
    # старую организацию сотрудник по-прежнему может выбрать явно
    assert (await seller_service.resolve_order_seller(None, MANAGER, DEFAULT_ID)).id == DEFAULT_ID


@pytest.mark.asyncio
async def test_resolve_inactive_or_unknown_seller_is_422(monkeypatch):
    inactive = _seller("OFF", active=False)
    _patch_sellers(monkeypatch, registry={DEFAULT_ID: DEFAULT, inactive.id: inactive})
    with pytest.raises(ValidationError):
        await seller_service.resolve_order_seller(None, MANAGER, inactive.id)
    with pytest.raises(ValidationError):
        await seller_service.resolve_order_seller(None, MANAGER, uuid.uuid4())


# ── Права на смену продавца у существующей заявки ─────────────────────────────

def _order_stub(**kw):
    base = dict(status=order_service.OrderStatus.NEW, client_id=CLIENT_USER.id, driver_id=None)
    base.update(kw)
    return SimpleNamespace(**base)


def test_client_and_driver_cannot_change_seller():
    with pytest.raises(ForbiddenError):
        order_service._check_edit_permissions(_order_stub(), CLIENT_USER, {"seller_id"})
    driver = TokenUser(id=uuid.uuid4(), role="driver")
    with pytest.raises(ForbiddenError):
        order_service._check_edit_permissions(_order_stub(driver_id=driver.id), driver, {"seller_id"})


def test_manager_can_change_seller():
    order_service._check_edit_permissions(_order_stub(), MANAGER, {"seller_id"})
    assert "seller_id" in OrderUpdateRequest(seller_id=SECOND_ID).model_dump(exclude_none=True)


# ── create_order: CRM-36 и Д3 не ломаются при втором продавце ─────────────────

class FakeDb:
    def __init__(self):
        self.added = []

    def add(self, obj):
        self.added.append(obj)

    @asynccontextmanager
    async def begin_nested(self):
        yield

    async def flush(self):
        for o in self.added:
            if isinstance(o, Order) and o.id is None:
                o.id = uuid.uuid4()
                o.status_logs = []

    async def execute(self, stmt):
        order = next(o for o in self.added if isinstance(o, Order))
        return SimpleNamespace(scalar_one=lambda: order)


def _patch_create_order(monkeypatch, vat_calls):
    async def noop(*a, **k):
        return None

    async def ctx(client_id, org_id):
        return ClientContext(
            user_id=client_id, client_type="company", credit_allowed=True,
            tariff_id=None, credit_limit=None,
        )

    async def vat(db, seller_id=None):
        vat_calls.append(seller_id)
        return 22

    async def expected(*a, **k):
        return Decimal("100000")

    async def order_number(db, kind):
        return "ю1"

    monkeypatch.setattr(order_service, "get_client_context", ctx)
    monkeypatch.setattr(order_service.fuel_type_service, "validate_active", noop)
    monkeypatch.setattr(order_service, "generate_order_number", order_number)
    monkeypatch.setattr(order_service, "compute_expected_amount", expected)
    monkeypatch.setattr(order_service, "get_seller_vat_rate", vat)
    monkeypatch.setattr(order_service.client_object_service, "remember_from_order", noop)
    monkeypatch.setattr(order_service.document_service, "generate_invoice", noop)
    monkeypatch.setattr(order_service.document_service, "send_document_to_chat", noop)
    monkeypatch.setattr(order_service.document_service, "send_document_by_email", noop)
    monkeypatch.setattr(order_service.contract_service, "get_active_contract", noop)
    monkeypatch.setattr(order_service, "publish_order_event", noop)
    monkeypatch.setattr(order_service, "attach_payment_totals_one", noop)
    monkeypatch.setattr(order_service, "attach_buyer_name_one", noop)


def _create_req(**over):
    base = {"fuel_type": "DIESEL_SUMMER", "volume_requested": 1000,
            "delivery_address": "СПб, Невский 1", "organization_id": uuid.uuid4()}
    base.update(over)
    return OrderCreateRequest(**base)


@pytest.mark.asyncio
async def test_crm36_credit_org_second_seller_is_debt_not_waiting_payment(monkeypatch):
    """CRM-36 (жалоба 19.11.2026): у кредитной организации заявка — «в долг», не «ждём
    оплату». 08.12.2026, Ирина: вторая наша организация — выбор продавца на это не влияет."""
    _patch_sellers(monkeypatch)
    vat_calls = []
    _patch_create_order(monkeypatch, vat_calls)
    contract_calls = []

    async def create_contract(db, client_id, actor, org_id, **kw):
        contract_calls.append(kw)

    monkeypatch.setattr(order_service.contract_service, "create_contract", create_contract)

    db = FakeDb()
    req = _create_req(seller_id=SECOND_ID)
    assert "payment_type" not in req.model_fields_set
    order = await order_service.create_order(db, req, MANAGER)

    assert order.payment_type == PaymentType.DEBT
    assert order.shipment_override is None
    assert order.seller_id == SECOND_ID and order.seller.code == "SECOND"
    assert vat_calls and all(v == SECOND_ID for v in vat_calls)  # НДС — второго продавца
    assert contract_calls == [{"seller_id": SECOND_ID}]  # авто-договор — с ним же


@pytest.mark.asyncio
async def test_create_order_client_seller_id_ignored_uses_default(monkeypatch):
    _patch_sellers(monkeypatch)
    _patch_create_order(monkeypatch, [])

    async def create_contract(*a, **k):
        return None

    monkeypatch.setattr(order_service.contract_service, "create_contract", create_contract)
    order = await order_service.create_order(FakeDb(), _create_req(seller_id=SECOND_ID), CLIENT_USER)
    assert order.seller_id == DEFAULT_ID
    assert order.payment_type == PaymentType.DEBT  # CRM-36


@pytest.mark.asyncio
@pytest.mark.parametrize("volume, status, invoiced", [
    (3000, OrderStatus.NEW, True),
    (3001, OrderStatus.AWAITING_MANAGER, False),
])
async def test_approval_threshold_is_strictly_above_3000(monkeypatch, volume, status, invoiced):
    """Ровно 3000 л: без согласования и с автоматическим счётом; больше — к менеджеру."""
    _patch_sellers(monkeypatch)
    _patch_create_order(monkeypatch, [])
    invoices, notified = [], []

    async def noop(*a, **k):
        return None

    async def zone(lat, lon):
        return {"zone_id": str(uuid.uuid4()), "name": "Зона 1", "delivery_price": 1000}

    async def invoice(db, order, actor):
        invoices.append(order)

    async def notify(order, body=None):
        notified.append(order)

    monkeypatch.setattr(order_service.contract_service, "create_contract", noop)
    monkeypatch.setattr(order_service.document_service, "generate_invoice", invoice)
    monkeypatch.setattr(order_service, "_notify_large_volume", notify)
    monkeypatch.setattr(order_service, "resolve_zone", zone)
    order = await order_service.create_order(
        FakeDb(), _create_req(volume_requested=volume, delivery_lat=59.9, delivery_lon=30.3),
        CLIENT_USER)
    assert order.status == status
    assert bool(invoices) is invoiced
    assert bool(notified) is not invoiced


@pytest.mark.asyncio
async def test_create_order_inactive_seller_is_422_before_numbering(monkeypatch):
    off = _seller("OFF", active=False)
    _patch_sellers(monkeypatch, registry={DEFAULT_ID: DEFAULT, off.id: off})
    _patch_create_order(monkeypatch, [])

    async def boom(db, kind):
        raise AssertionError("номер заявки не должен расходоваться")

    monkeypatch.setattr(order_service, "generate_order_number", boom)
    with pytest.raises(ValidationError):
        await order_service.create_order(FakeDb(), _create_req(seller_id=off.id), MANAGER)


def test_d3_invoice_single_line_for_second_seller():
    """Д3: доставка не отдельной строкой — и у второго продавца тоже."""
    order = SimpleNamespace(
        order_number="ю257", fuel_type="diesel_summer", delivery_cost=Decimal("4880"),
        manual_price_per_liter=None, delivery_address="СПб", seller=SECOND,
    )
    ctx = document_service._build_invoice_ctx(
        doc_number="0001", issued_at="08.12.2026", seller={"vat_rate": 22, "director_name": "И И И"},
        buyer={"name": "ООО Тест"}, order=order, volume=3000.0, total_amount=259890.0,
        seller_row=SECOND,
    )
    assert len(ctx["items"]) == 1
    assert all("оставк" not in it["name"] for it in ctx["items"])


# ── Правила управления продавцами ─────────────────────────────────────────────

class AdminDb:
    def __init__(self, sellers):
        self.sellers = sellers
        self.executed = 0

    async def get(self, model, sid):
        return self.sellers.get(sid)

    async def execute(self, stmt):
        self.executed += 1
        return SimpleNamespace(first=lambda: None)

    async def flush(self):
        pass


ADMIN = TokenUser(id=uuid.uuid4(), role="admin")


@pytest.mark.asyncio
async def test_only_admin_edits_sellers_and_default_cannot_be_disabled():
    d, s2 = _seller("LIDER", default=True), _seller("SECOND")
    db = AdminDb({d.id: d, s2.id: s2})
    with pytest.raises(ForbiddenError):
        await seller_service.update_seller(db, s2.id, fields={"title": "x"}, actor=MANAGER)
    with pytest.raises(ValidationError):
        await seller_service.update_seller(db, d.id, fields={"is_active": False}, actor=ADMIN)
    with pytest.raises(ValidationError):
        await seller_service.update_seller(db, d.id, fields={"is_default": False}, actor=ADMIN)
    with pytest.raises(ValidationError):
        await seller_service.update_seller(db, s2.id, fields={"contract_number_style": "bogus"}, actor=ADMIN)


@pytest.mark.asyncio
async def test_default_can_be_moved_to_active_seller():
    d, s2 = _seller("LIDER", default=True), _seller("SECOND")
    db = AdminDb({d.id: d, s2.id: s2})
    await seller_service.update_seller(db, s2.id, fields={"is_default": True}, actor=ADMIN)
    assert s2.is_default is True and db.executed == 1


@pytest.mark.asyncio
async def test_old_seller_goes_to_archive_after_default_moved_and_comes_back():
    """13.12.2026, Ирина: «возможность архивирования организаций и ими не пользоваться»."""
    old, new = _seller("LIDER", default=True), _seller("NEWCO")
    db = AdminDb({old.id: old, new.id: new})
    with pytest.raises(ValidationError):  # основную — нельзя
        await seller_service.update_seller(db, old.id, fields={"is_active": False}, actor=ADMIN)
    await seller_service.update_seller(db, new.id, fields={"is_default": True}, actor=ADMIN)
    old.is_default = False  # в БД это делает UPDATE внутри update_seller
    await seller_service.update_seller(db, old.id, fields={"is_active": False}, actor=ADMIN)
    with pytest.raises(ValidationError):
        await seller_service.require_active(db, old.id)
    # документы и ТТН по прежним заявкам берут продавца через require — архив не мешает
    assert (await seller_service.require(db, old.id)) is old
    await seller_service.update_seller(db, old.id, fields={"is_active": True}, actor=ADMIN)
    assert (await seller_service.require_active(db, old.id)) is old


@pytest.mark.asyncio
@pytest.mark.parametrize("make_default", [True, False])
async def test_create_seller_route_can_make_it_default(monkeypatch, make_default):
    from app.routers import sellers as sellers_router

    calls = []
    created = _seller("NEWCO")

    async def create(db, **kw):
        return created

    async def version(db, data, actor, seller_id):
        calls.append("requisites")

    async def upd(db, sid, *, fields, actor):
        calls.append((sid, fields))

    class Db:
        async def commit(self):
            calls.append("commit")

        async def refresh(self, obj):
            pass

    monkeypatch.setattr(sellers_router.seller_service, "create_seller", create)
    monkeypatch.setattr(sellers_router.seller_service, "update_seller", upd)
    monkeypatch.setattr(sellers_router.legal_entity_service, "create_version", version)
    data = SimpleNamespace(code="NEWCO", title="Новая", contract_number_style="seq_dash_year",
                           is_default=make_default, legal_entity=object(),
                           next_invoice=None, next_contract=None)
    await sellers_router.create_seller(data, ADMIN, None, Db())
    moved = [(created.id, {"is_default": True})] if make_default else []
    assert calls == ["requisites", *moved, "commit"]


def test_seller_code_validation():
    assert seller_service.validate_code(" szt2 ") == "SZT2"
    for bad in ("1AB", "a", "TOO_LONG_CODE_X", "ab-c", "аб"):
        with pytest.raises(ValidationError):
            seller_service.validate_code(bad)


# ── Правки по ревью 11.12.2026 ────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_patch_reactivate_and_make_default_in_one_request():
    # 11.12.2026: PATCH {"is_active": true, "is_default": true} для отключённого
    # продавца ложно давал 422 — проверялась старая активность, а не итоговая.
    d, off = _seller("LIDER", default=True), _seller("OFF", active=False)
    db = AdminDb({d.id: d, off.id: off})
    await seller_service.update_seller(db, off.id, fields={"is_active": True, "is_default": True}, actor=ADMIN)
    assert off.is_active is True and off.is_default is True
    # без включения отключённый по-прежнему не может стать основным
    d2, off2 = _seller("LIDER", default=True), _seller("OFF", active=False)
    with pytest.raises(ValidationError):
        await seller_service.update_seller(
            AdminDb({d2.id: d2, off2.id: off2}), off2.id, fields={"is_default": True}, actor=ADMIN)


@pytest.mark.asyncio
async def test_attach_organizations_batch_limit_and_per_org_commit(monkeypatch):
    # 11.12.2026: attach-organizations шёл одной транзакцией на 200 организаций
    # (таймаут nginx, долгие блокировки). Теперь ≤30 за запрос, коммит после каждой.
    from app.routers import sellers as sellers_router
    from app.schemas.seller import AttachOrganizationsRequest, AttachResult

    class Db:
        commits = rollbacks = 0

        async def commit(self):
            Db.commits += 1

        async def rollback(self):
            Db.rollbacks += 1

    async def require_active(db, sid):
        return SECOND

    bad = uuid.uuid4()

    async def attach_one(db, actor, seller_id, org_id):
        if org_id == bad:
            raise RuntimeError("boom")
        return AttachResult(organization_id=org_id, status="created")

    monkeypatch.setattr(sellers_router.seller_service, "require_active", require_active)
    monkeypatch.setattr(sellers_router, "_attach_one", attach_one)

    too_many = AttachOrganizationsRequest(organization_ids=[uuid.uuid4() for _ in range(31)])
    with pytest.raises(ValidationError, match="30"):
        await sellers_router.attach_organizations(SECOND_ID, too_many, MANAGER, None, Db())

    ids = [uuid.uuid4(), bad, uuid.uuid4()]
    resp = await sellers_router.attach_organizations(
        SECOND_ID, AttachOrganizationsRequest(organization_ids=ids), MANAGER, None, Db())
    assert [r.status for r in resp.results] == ["created", "error", "created"]
    assert Db.commits == 2 and Db.rollbacks == 1


def test_tariff_rows_is_hidden_dropped_or_reset_on_write():
    # 11.12.2026: старый клиент (кэш SPA/мобилка) шлёт is_hidden=true; глазик убран 09.12.
    # Без цены — строка «не продаём» отбрасывается, с ценой — сохраняется видимой;
    # иначе «видимая без цены» дала бы заявку с expected_amount=None.
    from app.services import tariff_service

    rows = tariff_service._normalize_fuel_prices([
        {"fuel_type": "A", "price_per_liter": None, "is_hidden": True},
        {"fuel_type": "B", "price_per_liter": 70, "is_hidden": True},
        {"fuel_type": "C", "price_per_liter": 60},
    ])
    assert [r["fuel_type"] for r in rows] == ["B", "C"]
    assert all(r["is_hidden"] is False for r in rows)
    tariff_service._validate_fuel_prices(rows)  # не падает: у всех есть цена
    # строка без цены и без is_hidden — по-прежнему 422
    with pytest.raises(ValidationError):
        tariff_service._validate_fuel_prices(
            tariff_service._normalize_fuel_prices([{"fuel_type": "A", "price_per_liter": None}]))
    # формульный тариф: строки не отбрасываются, флаг сбрасывается
    f = tariff_service._normalize_fuel_prices(
        [{"fuel_type": "A", "price_per_liter": None, "is_hidden": True}], is_formula=True)
    assert f == [{"fuel_type": "A", "price_per_liter": None, "is_hidden": False}]
