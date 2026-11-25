"""Договор в Word: полное название ООО, имя файла «номер + название», единый шрифт.

Запуск из папки order_service:  pytest tests/test_contract_docx.py
"""
import io
import os
import sys
import zipfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/test")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")
os.environ.setdefault("INTERNAL_API_SECRET", "test-internal-secret")

from app.services import document_export  # noqa: E402
from app.services.contract_service import (  # noqa: E402
    build_contract_export_ctx, contract_file_name, expand_legal_form,
)

FULL = "Общество с ограниченной ответственностью"


def _contract(buyer_name="ООО «Ромашка»"):
    return SimpleNamespace(
        contract_number="058/2026",
        signed_at=date(2026, 11, 2),
        effective_until=date(2031, 11, 2),
        seller_snapshot={"name": "ООО «СЗТК»", "inn": "7801", "director_name": "Борзяев Дмитрий Геннадьевич"},
        buyer_snapshot={"name": buyer_name, "inn": "7802"},
    )


@pytest.mark.parametrize("raw,expected", [
    ('ООО «Ромашка»', f'{FULL} «Ромашка»'),
    ('ООО "ТК" ВЕРТИКАЛЬ', f'{FULL} "ТК" ВЕРТИКАЛЬ'),
    ('ИП Иванов Иван', 'ИП Иванов Иван'),
    ('ПООО Тест', 'ПООО Тест'),
    (None, ''),
])
def test_expand_legal_form(raw, expected):
    assert expand_legal_form(raw) == expected


def test_file_name_has_number_and_buyer_name():
    assert contract_file_name(_contract(), "docx") == "Договор № 058-2026 ООО Ромашка.docx"


def test_file_name_strips_forbidden_characters():
    name = contract_file_name(_contract('ООО "A/B: <C>"'), "pdf")
    assert not any(ch in name for ch in '/\\:*?"<>|')
    assert name.endswith(".pdf")


def test_file_name_without_buyer_name():
    assert contract_file_name(_contract(""), "docx") == "Договор № 058-2026.docx"


def test_export_ctx_expands_llc_without_touching_snapshot():
    contract = _contract()
    ctx = build_contract_export_ctx(contract)
    assert ctx["buyer"]["name"].startswith(FULL)
    assert ctx["seller"]["name"].startswith(FULL)
    assert contract.buyer_snapshot["name"] == "ООО «Ромашка»"


def test_docx_is_uniform_font_without_heading_styles():
    docx_bytes = document_export.contract_docx(build_contract_export_ctx(_contract()))
    xml = zipfile.ZipFile(io.BytesIO(docx_bytes)).read("word/document.xml").decode()
    assert "Calibri" not in xml and "Heading" not in xml and "ListNumber" not in xml
    assert "ООО" not in xml
    assert FULL in xml


def test_docx_numbers_clauses_per_section():
    from docx import Document
    docx_bytes = document_export.contract_docx(build_contract_export_ctx(_contract()))
    texts = [p.text for p in Document(io.BytesIO(docx_bytes)).paragraphs]
    for prefix in ("1.1. ", "2.1. ", "3.1. ", "6.1. "):
        assert any(t.startswith(prefix) for t in texts), prefix


def _docx_doc():
    from docx import Document
    return Document(io.BytesIO(document_export.contract_docx(build_contract_export_ctx(_contract()))))


def test_docx_title_is_two_lines_and_sections_uppercase():
    texts = [p.text for p in _docx_doc().paragraphs]
    assert texts[0] == "ДОГОВОР ПОСТАВКИ НЕФТЕПРОДУКТОВ"
    assert texts[1] == "№ 058/2026"
    for title in ("1. ПРЕДМЕТ ДОГОВОРА", "2. ПОРЯДОК ПОСТАВКИ ТОВАРА", "3. ЦЕНЫ И ПОРЯДОК РАСЧЕТОВ",
                  "6. ЗАКЛЮЧИТЕЛЬНЫЕ ПОЛОЖЕНИЯ", "7. ЮРИДИЧЕСКИЕ АДРЕСА И РЕКВИЗИТЫ СТОРОН"):
        assert title in texts, title


def test_docx_guarantees_and_documents_are_dash_lists():
    texts = [p.text for p in _docx_doc().paragraphs]
    i = next(k for k, t in enumerate(texts) if t.endswith("Поставщик гарантирует:"))
    assert all(t.startswith("- ") for t in texts[i + 1:i + 4])
    j = next(k for k, t in enumerate(texts) if t.endswith("следующие документы:"))
    assert texts[j + 1].startswith("- универсальный передаточный документ")


def test_docx_page_margins_match_sample():
    sec = _docx_doc().sections[0]
    assert (round(sec.left_margin.mm), round(sec.right_margin.mm)) == (20, 15)
    assert round(sec.top_margin.mm, 1) == 12.7


# ── город и дата под номером договора (жалоба 25.11.2026) ─────────────────────
# «Санкт-Петербург слева, дата справа — дата уезжает ближе к центру»: строка была
# таблицей шириной «авто», которую просмотрщики на телефоне сжимали по тексту.

def _city_date_paragraph(doc):
    for p in doc.paragraphs:
        if p.text.startswith("г. Санкт-Петербург"):
            return p
    raise AssertionError("нет строки «г. Санкт-Петербург … года»")


def test_docx_city_left_date_right_by_right_tab_at_margin():
    doc = _docx_doc()
    p = _city_date_paragraph(doc)
    assert "\t«02» ноября 2026 года" in p.text
    sec = doc.sections[0]
    text_width = sec.page_width - sec.left_margin - sec.right_margin
    stops = list(p.paragraph_format.tab_stops)
    assert len(stops) == 1
    from docx.enum.text import WD_TAB_ALIGNMENT
    assert stops[0].alignment == WD_TAB_ALIGNMENT.RIGHT
    assert abs(stops[0].position - text_width) < 100  # EMU — у самого правого поля


def test_docx_tables_have_fixed_width_not_auto():
    xml = zipfile.ZipFile(io.BytesIO(
        document_export.contract_docx(build_contract_export_ctx(_contract()))
    )).read("word/document.xml").decode()
    assert 'w:tblW w:type="auto"' not in xml
