"""Пути к факсимиле (подпись/печать) продавца — чистые функции.

Файлы хранятся на продавца: MEDIA_ROOT/legal/{seller_id}/signature.png.
Исторический продавец (ООО «Лидер Диз») дополнительно откатывается на прежние глобальные
файлы MEDIA_ROOT/legal/signature.png — загруженные до появления продавцов, чтобы
ничего не пропало. Если продавец не указан — только глобальные (старое поведение).
"""
from __future__ import annotations

import uuid
from pathlib import Path

from app.services.seller_numbering import is_legacy_seller

SIGNATURE = "signature.png"
STAMP = "stamp.png"


def write_path(media_root: Path, seller_id: uuid.UUID | str, filename: str) -> Path:
    """Куда сохранять факсимиле продавца."""
    return media_root / "legal" / str(seller_id) / filename


def read_candidates(
    media_root: Path,
    seller_id: uuid.UUID | str | None,
    seller_code: str | None,
    filename: str,
) -> list[Path]:
    """Пути, где искать факсимиле, по приоритету."""
    out: list[Path] = []
    if seller_id is not None:
        out.append(write_path(media_root, seller_id, filename))
    if seller_id is None or is_legacy_seller(seller_code):
        out.append(media_root / "legal" / filename)
    return out


def find_existing(
    media_root: Path,
    seller_id: uuid.UUID | str | None,
    seller_code: str | None,
    filename: str,
) -> Path | None:
    for path in read_candidates(media_root, seller_id, seller_code, filename):
        if path.exists():
            return path
    return None
