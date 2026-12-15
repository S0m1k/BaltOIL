"""13.12.2026, Ирина: у новой нашей организации ТТН нумеруются с нуля, номера двух
организаций могут совпасть — в отчётах должно быть видно, кто отгружал."""
import io
import uuid
from datetime import datetime

import pytest
from openpyxl import load_workbook

from app.services import ttn_lookup
from app.services.excel_service import driver_report_xlsx, inventory_report_xlsx

PERIOD = {"period_from": datetime(2026, 12, 1), "period_to": datetime(2026, 12, 31)}


def _column(data: bytes, header: str) -> list:
    """Значения под заголовком header, от шапки таблицы вниз."""
    ws = load_workbook(io.BytesIO(data)).active
    for row in ws.iter_rows():
        for cell in row:
            if cell.value == header:
                return [ws.cell(row=r, column=cell.column).value
                        for r in range(cell.row + 1, ws.max_row + 1)]
    raise AssertionError(f"нет колонки {header!r}")


def test_driver_report_shows_shipper():
    order = {"order_number": "ю1", "order_kind": "company", "ttn_number": "ТТН-2026-Ю000001",
             "fuel_type": "dt", "volume_delivered": 100, "delivery_address": "СПб",
             "delivered_at": datetime(2026, 12, 13)}
    data = driver_report_xlsx({
        **PERIOD, "total_orders": 2, "total_volume_delivered": 200,
        "orders": [{**order, "seller_title": "СЗТК"}, {**order, "seller_title": "ООО Новая"}],
    })
    values = _column(data, "Отгрузил")
    assert "СЗТК" in values and "ООО Новая" in values


def test_inventory_report_shows_shipper():
    data = inventory_report_xlsx({**PERIOD, "summary": [], "transactions": [{
        "type": "departure", "fuel_label": "ДТ", "volume": 100,
        "transaction_date": datetime(2026, 12, 13),
        "ttn_number": "ТТН-2026-Ю000001", "seller_title": "ООО Новая",
    }]})
    assert _column(data, "Отгрузил") == ["ООО Новая"]


@pytest.mark.asyncio
async def test_ttn_lookup_returns_number_and_shipper(monkeypatch):
    with_ttn, without = uuid.uuid4(), uuid.uuid4()

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return [
                {"order_id": str(with_ttn), "ttn_number": "ТТН-2026-Ю000001", "seller_title": "ООО Новая"},
                {"order_id": str(without), "ttn_number": None, "seller_title": "СЗТК"},
            ]

    class Client:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, *a, **kw):
            return Resp()

    monkeypatch.setattr(ttn_lookup.httpx, "AsyncClient", Client)
    out = await ttn_lookup.fetch_ttn_info([with_ttn, without])
    assert out == {with_ttn: ("ТТН-2026-Ю000001", "ООО Новая")}
