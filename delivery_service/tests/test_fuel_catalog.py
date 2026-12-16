"""Каталог топлива на складе: новые виды видны сразу, скрытые не теряют название.

Жалоба 16.12.2026: добавление/скрытие топлива должно «работать как надо». Раньше склад
обновлял каталог раз в 5 минут и получал только видимые виды: на новый вид отвечал
«Неизвестный вид топлива», а скрытый показывал в журнале сырым кодом (dt_e).
"""
import asyncio
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/test")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")
os.environ.setdefault("INTERNAL_API_SECRET", "test-internal-secret")

from app.core.exceptions import ValidationError  # noqa: E402
from app.services import fuel_catalog as fc  # noqa: E402

SUMMER = {"code": "diesel_summer", "label": "ДТ-Л-К5 -27", "is_active": True}
HIDDEN = {"code": "dt_e", "label": "ДТ-Е-К5, сорт F", "is_active": False}
NEW = {"code": "ai_98", "label": "АИ-98", "is_active": True}


@pytest.fixture
def catalog(monkeypatch):
    """Управляемый ответ order_service; calls считает обращения."""
    state = {"rows": [SUMMER, HIDDEN], "calls": 0}

    async def _fetch():
        state["calls"] += 1
        return state["rows"]

    monkeypatch.setattr(fc, "_fetch", _fetch)
    monkeypatch.setattr(fc, "_cache", dict(fc._cache))
    monkeypatch.setattr(fc, "_cache_ts", None)
    return state


def test_hidden_fuel_keeps_label_but_is_not_offered(catalog):
    labels = asyncio.run(fc.get_fuel_labels())
    assert labels["dt_e"] == "ДТ-Е-К5, сорт F"
    assert asyncio.run(fc.get_fuel_codes()) == ["diesel_summer"]


def test_just_added_fuel_is_accepted_without_waiting_for_cache(catalog):
    asyncio.run(fc.get_fuel_labels())
    catalog["rows"] = [SUMMER, HIDDEN, NEW]
    asyncio.run(fc.ensure_fuel_type("ai_98"))
    assert catalog["calls"] == 2


def test_just_unhidden_fuel_is_accepted(catalog):
    asyncio.run(fc.get_fuel_labels())
    catalog["rows"] = [SUMMER, {**HIDDEN, "is_active": True}]
    asyncio.run(fc.ensure_fuel_type("dt_e"))


def test_hidden_fuel_rejected_for_new_operations_with_readable_name(catalog):
    with pytest.raises(ValidationError, match="сорт F.*скрыт"):
        asyncio.run(fc.ensure_fuel_type("dt_e"))


def test_hidden_fuel_allowed_for_open_orders(catalog):
    # Вид скрыли, пока заявка в работе: ручной рейс по ней должен создаваться.
    asyncio.run(fc.ensure_fuel_type("dt_e", allow_hidden=True))


def test_unknown_fuel_rejected(catalog):
    with pytest.raises(ValidationError, match="Неизвестный вид топлива"):
        asyncio.run(fc.ensure_fuel_type("mystery", allow_hidden=True))


def test_order_service_down_keeps_last_labels(catalog, monkeypatch):
    asyncio.run(fc.get_fuel_labels())

    async def _down():
        raise RuntimeError("connection refused")

    monkeypatch.setattr(fc, "_fetch", _down)
    monkeypatch.setattr(fc, "_cache_ts", None)
    assert asyncio.run(fc.get_fuel_labels())["diesel_summer"] == "ДТ-Л-К5 -27"
