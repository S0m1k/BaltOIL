"""Глазик в тарифах убран: скрываем только в справочнике топлива.

09.12.2026, Ирина: глазик в тарифах убран, скрываем только в справочнике топлива.
Колонка tariff_fuel_prices.is_hidden осталась в БД, но не влияет на цены: «забытая»
скрытая строка не должна прятать цену (иначе заявка уходила бы без суммы).
Скрытая в справочнике марка (fuel_types.is_active=false) недоступна заказу —
fuel_type_service.validate_active вызывается в create_order и update_order.

Запуск из папки order_service:  pytest tests/test_tariff_eye_removed.py
"""
import os
import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/test")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")
os.environ.setdefault("INTERNAL_API_SECRET", "test-internal-secret")

import pytest  # noqa: E402

from app.core.exceptions import ValidationError  # noqa: E402
from app.services import fuel_type_service, tariff_formula  # noqa: E402


def test_is_hidden_on_tariff_rows_is_ignored():
    rows = [
        {"fuel_type": "diesel_summer", "price_per_liter": Decimal("60"), "is_hidden": True},
        SimpleNamespace(fuel_type="petrol_95", price_per_liter=Decimal("70"), is_hidden=True),
    ]
    assert tariff_formula.visible_prices(rows) == {
        "DIESEL_SUMMER": Decimal("60"), "PETROL_95": Decimal("70"),
    }


def test_formula_tariff_ignores_hidden_flags_on_base_and_own_rows():
    base = [{"fuel_type": "diesel_summer", "price_per_liter": Decimal("100"), "is_hidden": True}]
    own = [{"fuel_type": "diesel_summer", "price_per_liter": None, "is_hidden": True}]
    rows = tariff_formula.derive_price_rows(base, own, "percent", Decimal("-10"))
    assert tariff_formula.visible_prices(rows) == {"DIESEL_SUMMER": Decimal("90")}


@pytest.mark.asyncio
async def test_fuel_hidden_in_catalog_is_not_orderable(monkeypatch):
    async def get_by_code(db, code):
        return SimpleNamespace(label="ДТ-Е", is_active=False)

    monkeypatch.setattr(fuel_type_service, "get_by_code", get_by_code)
    with pytest.raises(ValidationError):
        await fuel_type_service.validate_active(None, "dt_e")
