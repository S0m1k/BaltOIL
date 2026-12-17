"""Название топлива в документах: каталог главный, старые виды без переименования — как раньше."""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/test")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")
os.environ.setdefault("INTERNAL_API_SECRET", "test-internal-secret")

from app.schemas.fuel_type import FuelTypeCreate  # noqa: E402
from app.services import fuel_type_service as fts  # noqa: E402
from app.services.document_service import FUEL_LABELS, _fuel_name  # noqa: E402


@pytest.mark.parametrize("code, catalog_label, expected", [
    ("diesel_summer", "ДТ-Л-К5", "Дизельное топливо летнее (ДТ-Л-К5)"),
    # прежние написания того же названия (миграции 0013, 0017) — не переименование
    ("diesel_summer", "ДТ-Л К5", "Дизельное топливо летнее (ДТ-Л-К5)"),
    ("diesel_winter", "ДТ – З – К5", "Дизельное топливо зимнее (ДТ-З-К5)"),
    ("petrol_92", "АИ-92", "Бензин АИ-92"),
    ("petrol_95", "АИ-95", "Бензин АИ-95"),
    ("fuel_oil", "М-100", "Топочный мазут М-100"),
])
def test_untouched_legacy_code_keeps_old_document_name(monkeypatch, code, catalog_label, expected):
    monkeypatch.setattr(fts, "_catalog_labels", {code: catalog_label})
    assert fts.document_name(code, FUEL_LABELS) == expected


def test_legacy_name_survives_empty_catalog_cache(monkeypatch):
    monkeypatch.setattr(fts, "_catalog_labels", {})
    assert fts.document_name("petrol_92", FUEL_LABELS) == "Бензин АИ-92"


@pytest.mark.parametrize("code, catalog_label, expected", [
    # Жалоба 16.12.2026: «ДТ-Л-К5» переименовали в каталоге в «ДТ-Л-К5 -27», счёт 008
    # пересоздали дважды, а в нём осталось «Дизельное топливо летнее (ДТ-Л-К5)».
    ("diesel_summer", "ДТ-Л-К5 -27", "Дизельное топливо (ДТ-Л-К5) -27"),
    ("petrol_92", "АИ-92-К5", "Бензин АИ-92-К5"),
    ("fuel_oil", "Мазут М-40", "Мазут М-40"),
])
def test_renamed_legacy_code_reaches_documents(monkeypatch, code, catalog_label, expected):
    monkeypatch.setattr(fts, "_catalog_labels", {code: catalog_label})
    assert _fuel_name(SimpleNamespace(fuel_type=code)) == expected


@pytest.mark.parametrize("label, expected", [
    ("ДТ-Е-К5, сорт Е", "Дизельное топливо (ДТ-Е-К5, сорт Е)"),
    # 17.12.2026: температура — за скобками, сама марка с дефисами не разрывается
    ("ДТ-Л-К5 -27", "Дизельное топливо (ДТ-Л-К5) -27"),
    ("ДТ – З – К5 –32", "Дизельное топливо (ДТ – З – К5) –32"),
    ("ДТ-Л-К5", "Дизельное топливо (ДТ-Л-К5)"),
    ("АИ-98", "Бензин АИ-98"),          # подсказка формы добавления — именно «АИ-98»
    ("Бензин АИ-98", "Бензин АИ-98"),
    ("Керосин ТС-1", "Керосин ТС-1"),
])
def test_new_code_uses_catalog_label(monkeypatch, label, expected):
    monkeypatch.setattr(fts, "_catalog_labels", {"new_code": label})
    assert fts.document_name("new_code", FUEL_LABELS) == expected


def test_unknown_code_falls_back_to_code(monkeypatch):
    monkeypatch.setattr(fts, "_catalog_labels", {})
    assert fts.document_name("mystery", FUEL_LABELS) == "mystery"


def test_dt_e_grades_are_not_hardcoded_in_documents():
    # Сорта ДТ-Е живут в каталоге: переименование админом должно попадать в счета.
    assert "dt_e" not in FUEL_LABELS and "dt_e_c" not in FUEL_LABELS


class _FakeDb:
    """Сессия-заглушка: запоминает добавленную запись, отдаёт макс. sort_order."""

    def __init__(self, max_sort):
        self.max_sort, self.added = max_sort, None

    async def scalar(self, _query):
        return self.max_sort

    def add(self, entry):
        self.added = entry

    async def flush(self):
        pass


@pytest.mark.parametrize("max_sort, requested, expected", [
    (5, None, 6),       # форма порядок не шлёт — новый вид встаёт в конец списка
    (None, None, 1),    # пустой каталог
    (5, 2, 2),          # явный порядок уважаем
])
def test_new_fuel_goes_to_the_end_of_list(monkeypatch, max_sort, requested, expected):
    # 16.12.2026: с порядком 0 новый вид вставал первым и мог молча стать
    # топливом по умолчанию в форме заявки.
    import asyncio

    async def _missing(_db, _code):
        return None

    monkeypatch.setattr(fts, "get_by_code", _missing)
    db = _FakeDb(max_sort)
    extra = {} if requested is None else {"sort_order": requested}
    asyncio.run(fts.create_fuel_type(db, FuelTypeCreate(code="ai_98", label="АИ-98", **extra)))
    assert db.added.sort_order == expected
