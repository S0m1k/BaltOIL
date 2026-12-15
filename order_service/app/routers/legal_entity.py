import os
import uuid
from pathlib import Path
from typing import Annotated
from fastapi import APIRouter, Depends, Query, UploadFile, File, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.core.dependencies import CurrentUser, require_roles
from app.schemas.legal_entity import LegalEntityCreate, LegalEntityResponse
from app.services import legal_entity_service, seller_media, seller_service

router = APIRouter(prefix="/admin/legal-entity", tags=["admin", "legal-entity"])

AdminOnly = Annotated[object, Depends(require_roles("admin"))]

# ── Факсимиле (подпись/печать продавца) — хранятся файлами, без миграции БД ────
# Файлы на продавца: MEDIA_ROOT/legal/{seller_id}/signature.png. Для продавца по
# умолчанию (исторический СЗТК) чтение откатывается на прежние глобальные файлы
# MEDIA_ROOT/legal/signature.png. Без seller_id в запросе — продавец по умолчанию
# (старый фронт и мобилка работают как раньше).

MEDIA_ROOT = Path(os.environ.get("MEDIA_ROOT", "/app/media"))
LEGAL_DIR = MEDIA_ROOT / "legal"
_ALLOWED = {"image/png": ".png", "image/jpeg": ".jpg"}
_MAX_BYTES = 2 * 1024 * 1024

SellerIdQuery = Annotated[
    uuid.UUID | None,
    Query(description="Продавец (наша организация); без него — продавец по умолчанию"),
]


async def _save_legal_image(file: UploadFile, dst: Path) -> None:
    """Сохранить факсимиле (подпись/печать) на диск с проверкой типа и размера.

    Имя файла фиксированное (signature.png / stamp.png) независимо от реального
    типа загруженного файла — при рендере PDF mime определяется по содержимому.
    """
    if file.content_type not in _ALLOWED:
        raise HTTPException(status_code=415, detail="Только PNG или JPEG")
    data = await file.read()
    if len(data) > _MAX_BYTES:
        raise HTTPException(status_code=413, detail="Файл больше 2 МБ")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(data)


async def _seller(db: AsyncSession, seller_id: uuid.UUID | None):
    return await seller_service.resolve_or_default(db, seller_id)


async def _upload(db, seller_id, file, filename):
    seller = await _seller(db, seller_id)
    await _save_legal_image(file, seller_media.write_path(MEDIA_ROOT, seller.id, filename))
    return {"ok": True}


async def _get_image(db, seller_id, filename, missing: str):
    seller = await _seller(db, seller_id)
    path = seller_media.find_existing(MEDIA_ROOT, seller.id, seller.code, filename)
    if path is None:
        raise HTTPException(status_code=404, detail=missing)
    return FileResponse(str(path), media_type="image/png")


async def _delete_image(db, seller_id, filename):
    seller = await _seller(db, seller_id)
    # Удаляем все места, откуда файл мог бы читаться (включая глобальный фоллбэк
    # исторического продавца) — иначе «удалённая» подпись продолжила бы печататься.
    for path in seller_media.read_candidates(MEDIA_ROOT, seller.id, seller.code, filename):
        if path.exists():
            path.unlink()
    return {"ok": True}


@router.get("", response_model=LegalEntityResponse | None)
async def get_current(
    _: AdminOnly,
    seller_id: SellerIdQuery = None,
    db: AsyncSession = Depends(get_db),
):
    """Получить актуальные реквизиты продавца (без seller_id — по умолчанию)."""
    return await legal_entity_service.get_active(db, seller_id)


@router.put("", response_model=LegalEntityResponse)
async def update(
    data: LegalEntityCreate,
    actor: CurrentUser,
    seller_id: SellerIdQuery = None,
    db: AsyncSession = Depends(get_db),
):
    """Обновить реквизиты: создаёт новую версию, старую архивирует.

    Доступ: admin only. Каждый вызов создаёт новую запись с актуальными
    реквизитами — старые версии сохраняются для уже выпущенных документов.
    seller_id — чьи реквизиты (без него — продавец по умолчанию).
    """
    if actor.role != "admin":
        from app.core.exceptions import ForbiddenError
        raise ForbiddenError("Изменять реквизиты может только администратор")
    entity = await legal_entity_service.create_version(db, data, actor, seller_id)
    await db.commit()
    return entity


@router.post("", response_model=LegalEntityResponse, status_code=201)
async def create_or_update(
    data: LegalEntityCreate,
    actor: CurrentUser,
    _: AdminOnly,
    seller_id: SellerIdQuery = None,
    db: AsyncSession = Depends(get_db),
):
    """Создать новую версию реквизитов (текущая архивируется).

    Оставлен для обратной совместимости. Предпочтительный метод — PUT.
    """
    entity = await legal_entity_service.create_version(db, data, actor, seller_id)
    await db.commit()
    return entity


@router.get("/history", response_model=list[LegalEntityResponse])
async def get_history(
    actor: CurrentUser,
    _: AdminOnly,
    seller_id: SellerIdQuery = None,
    db: AsyncSession = Depends(get_db),
):
    """История всех версий реквизитов продавца (от новых к старым)."""
    return await legal_entity_service.get_history(db, actor, seller_id)


@router.post("/signature", status_code=200)
async def upload_signature(
    _: AdminOnly,
    file: UploadFile = File(...),
    seller_id: SellerIdQuery = None,
    db: AsyncSession = Depends(get_db),
):
    """Загрузить подпись директора (факсимиле). PNG/JPEG, до 2 МБ."""
    return await _upload(db, seller_id, file, seller_media.SIGNATURE)


@router.post("/stamp", status_code=200)
async def upload_stamp(
    _: AdminOnly,
    file: UploadFile = File(...),
    seller_id: SellerIdQuery = None,
    db: AsyncSession = Depends(get_db),
):
    """Загрузить печать организации (факсимиле). PNG/JPEG, до 2 МБ."""
    return await _upload(db, seller_id, file, seller_media.STAMP)


@router.get("/signature")
async def get_signature(
    _: AdminOnly, seller_id: SellerIdQuery = None, db: AsyncSession = Depends(get_db),
):
    return await _get_image(db, seller_id, seller_media.SIGNATURE, "Подпись не загружена")


@router.get("/stamp")
async def get_stamp(
    _: AdminOnly, seller_id: SellerIdQuery = None, db: AsyncSession = Depends(get_db),
):
    return await _get_image(db, seller_id, seller_media.STAMP, "Печать не загружена")


@router.delete("/signature")
async def delete_signature(
    _: AdminOnly, seller_id: SellerIdQuery = None, db: AsyncSession = Depends(get_db),
):
    return await _delete_image(db, seller_id, seller_media.SIGNATURE)


@router.delete("/stamp")
async def delete_stamp(
    _: AdminOnly, seller_id: SellerIdQuery = None, db: AsyncSession = Depends(get_db),
):
    return await _delete_image(db, seller_id, seller_media.STAMP)


@router.get("/{entity_id}", response_model=LegalEntityResponse)
async def get_version(
    entity_id: uuid.UUID,
    actor: CurrentUser,
    db: AsyncSession = Depends(get_db),
):
    """Получить конкретную версию реквизитов по ID."""
    return await legal_entity_service.get_by_id(db, entity_id, actor)
