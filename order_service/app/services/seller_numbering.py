"""Нумерация документов по продавцу — чистые функции (без БД).

08.12.2026, Ирина: вторая наша организация с отдельной нумерацией (счета с
нуля), номер договора — «номер-год» (005-26).

Правила:

* У исторического продавца (код LEGACY_SELLER_CODE = "LIDER") ключи счётчиков
  РОВНО прежние: "INV" (счета), "GLOBAL" (договоры), "TTN-2026"/"UPD-2026"/
  "POA-2026" (документы), "ttn-2026[-kind]" (ТТН заявок). Его номера не
  сдвигаются ни на единицу, поэтому привязка идёт к КОДУ продавца, а не к флагу
  is_default (флаг можно переключить — счётчики при этом не должны «переехать»).
* У остальных продавцов ключ получает префикс "{код}:" — счётчики с нуля.
* Договор стиля seq_dash_year нумеруется заново каждый год: "001-26", в 2027
  — "001-27"; ключ "{код}:{YYYY}".
"""
from __future__ import annotations

from app.models.seller import (
    CONTRACT_STYLE_SEQ_DASH_YEAR,
    CONTRACT_STYLE_SEQ_SLASH_MONTH,
    LEGACY_SELLER_CODE,
)

#: Исторический ключ сквозного счётчика договоров.
LEGACY_CONTRACT_KEY = "GLOBAL"
#: Исторический ключ счётчика счетов.
LEGACY_INVOICE_KEY = "INV"


def is_legacy_seller(code: str | None) -> bool:
    return (code or "") == LEGACY_SELLER_CODE


def scoped_key(code: str | None, key: str) -> str:
    """Ключ счётчика с учётом продавца: у исторического — как был, у других — "{код}:{key}"."""
    if is_legacy_seller(code):
        return key
    return f"{code}:{key}"


def invoice_counter_key(code: str | None) -> str:
    return scoped_key(code, LEGACY_INVOICE_KEY)


def doc_counter_key(code: str | None, prefix: str, year: int) -> str:
    """Ключ счётчика ТТН/УПД/доверенности (по префиксу и году)."""
    return scoped_key(code, f"{prefix}-{year}")


def contract_counter_key(code: str | None, style: str, year: int) -> str:
    if style == CONTRACT_STYLE_SEQ_DASH_YEAR:
        return f"{code}:{year}"
    return scoped_key(code, LEGACY_CONTRACT_KEY)


def format_contract_number(style: str, seq: int, *, month: int, year: int) -> str:
    """«058/06» (seq_slash_month) или «005-26» (seq_dash_year)."""
    if style == CONTRACT_STYLE_SEQ_DASH_YEAR:
        return f"{seq:03d}-{year % 100:02d}"
    return f"{seq:03d}/{month:02d}"


def format_invoice_number(seq: int) -> str:
    """Счета у всех продавцов — «0145» (4 цифры)."""
    return f"{seq:04d}"


__all__ = [
    "CONTRACT_STYLE_SEQ_DASH_YEAR", "CONTRACT_STYLE_SEQ_SLASH_MONTH",
    "is_legacy_seller", "scoped_key", "invoice_counter_key", "doc_counter_key",
    "contract_counter_key", "format_contract_number", "format_invoice_number",
]
