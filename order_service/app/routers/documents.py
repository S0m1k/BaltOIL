import uuid
import logging
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel
from datetime import datetime
import httpx
import redis.asyncio as aioredis

from app.database import get_db
from app.core.dependencies import CurrentUser, require_roles
from app.core.media import resolve_media_path, content_disposition_attachment
from app.core.exceptions import NotFoundError, ForbiddenError, ValidationError
from app.models.document import DocumentType, DocumentStatus
from app.models.order import OrderKind
from app.services import document_service
from app.services import document_export
from app.services.order_service import get_order
from app.config import settings
from pathlib import Path
import os

log = logging.getLogger(__name__)

router = APIRouter(prefix="/orders/{order_id}/documents", tags=["documents"])

MEDIA_ROOT = Path(os.environ.get("MEDIA_ROOT", "/app/media"))

# Активные типы документов (Д4 2026-06-23: единый счёт). Новый INVOICE — основной;
# legacy preliminary/final оставлены в списке, чтобы старые заявки сохранили доступ
# к уже выпущенным счетам. Прочие типы (УПД/ТТН/договор/доверенность) — спящие.
ACTIVE_DOC_TYPES = (
    DocumentType.INVOICE,
    DocumentType.INVOICE_PRELIMINARY,
    DocumentType.INVOICE_FINAL,
)

# Ручное выставление счёта всегда работает с единым счётом (тот же номер при
# повторном вызове). Любой invoice-подобный doc_type маппится на единый генератор.
_INVOICE_DOC_TYPES = {"invoice", "invoice_preliminary", "invoice_final"}


class DocumentResponse(BaseModel):
    id: uuid.UUID
    order_id: uuid.UUID
    doc_type: DocumentType
    doc_number: str
    status: DocumentStatus
    issued_at: datetime | None
    total_amount: float | None
    volume: float | None
    file_path: str | None
    created_by_id: uuid.UUID
    created_at: datetime
    # Отображаемое имя счёта («166 ОТК», правки 2026-08-24). Для прочих типов —
    # тот же номер, что в doc_number.
    display_number: str | None = None

    model_config = {"from_attributes": True}


def _with_display(doc):
    """Проставить display_number на объект документа перед сериализацией."""
    doc.display_number = document_service.document_display_name(
        doc.doc_type, doc.doc_number, doc.buyer_snapshot, override=doc.display_name
    )
    return doc


class GenerateDocumentRequest(BaseModel):
    doc_type: str = "invoice"  # единый счёт; legacy-значения принимаются как алиасы


@router.get("", response_model=list[DocumentResponse])
async def list_documents(
    order_id: uuid.UUID,
    actor: CurrentUser,
    db: AsyncSession = Depends(get_db),
):
    """Список документов по заявке (клиент видит только свои заявки).

    Д4: выдаются только активные типы (предв./финальный счёт), оба видны клиенту.
    Спящие типы (УПД/ТТН/договор/доверенность/legacy) скрыты для всех ролей.
    """
    await get_order(db, order_id, actor)  # проверка доступа
    docs = await document_service.list_for_order(db, order_id)
    active = [d for d in docs if d.doc_type in ACTIVE_DOC_TYPES]
    # Единый счёт: если по заявке есть новый INVOICE — показываем только его,
    # legacy предв./финальный скрываем (иначе у старых заявок было бы 2-3 счёта).
    has_unified = any(d.doc_type == DocumentType.INVOICE for d in active)
    if has_unified:
        active = [d for d in active if d.doc_type == DocumentType.INVOICE]
    return [_with_display(d) for d in active]


@router.post("/generate", response_model=DocumentResponse, status_code=201)
async def generate_document(
    order_id: uuid.UUID,
    body: GenerateDocumentRequest,
    actor: CurrentUser,
    db: AsyncSession = Depends(get_db),
):
    """Выставить счёт вручную (менеджер/админ) либо самостоятельно клиентом по своей заявке.

    Нужно прежде всего для заявок >= 3000 л, где автогенерация отключена, а также
    как общий механизм повторного выставления. Генераторы идемпотентны — повторный
    вызов вернёт уже выпущенный документ без создания дубля.

    Клиент может сгенерировать счёт только по СВОЕЙ заявке — это гарантирует
    get_order(db, order_id, actor) ниже (проверка владения/доступа), поэтому для
    роли client достаточно просто не блокировать запрос здесь.
    """
    if actor.role not in ("manager", "admin", "client"):
        raise ForbiddenError("Выставлять счета может менеджер, администратор или клиент по своей заявке")

    if body.doc_type not in _INVOICE_DOC_TYPES:
        raise ValidationError("doc_type должен быть invoice")

    order = await get_order(db, order_id, actor)  # проверка доступа
    if order.order_kind == OrderKind.TTN_L:
        raise ValidationError("Для ТТН-Л счета не выставляются")

    # Единый счёт: перевыпуск с теми же номером/датой и актуальными цифрами
    # (или создание, если счёта ещё нет).
    doc = await document_service.regenerate_invoice(db, order, actor)
    await db.commit()
    await db.refresh(doc)
    return _with_display(doc)


@router.get("/{document_id}/download")
async def download_document(
    order_id: uuid.UUID,
    document_id: uuid.UUID,
    actor: CurrentUser,
    db: AsyncSession = Depends(get_db),
):
    """Скачать PDF документа."""
    await get_order(db, order_id, actor)  # проверка доступа к заявке
    doc = await document_service.get_document(db, document_id)

    if doc.order_id != order_id:
        raise ForbiddenError("Документ не принадлежит этой заявке")
    # Ссылка на старый счёт остаётся в чате после смены нашей организации
    if doc.status == DocumentStatus.CANCELLED:
        raise NotFoundError("Документ аннулирован — новый в карточке заявки")
    # SENT тоже: счёт юрлицу ≤3000 л уходит в чат сразу при создании заявки, и кнопка
    # «PDF» в карточке отвечала «ещё не готов» (найдено 15.12.2026)
    if doc.status not in (DocumentStatus.READY, DocumentStatus.SENT) or not doc.file_path:
        raise NotFoundError("PDF ещё не готов")

    full_path = resolve_media_path(MEDIA_ROOT, doc.file_path)
    if not full_path.exists():
        raise NotFoundError("Файл не найден на сервере")

    # Имя файла — отображаемое («166 ОТК.pdf»). Кириллица в HTTP-заголовке
    # только через RFC 5987, иначе UnicodeEncodeError (заголовки — latin-1).
    display = document_service.document_display_name(
        doc.doc_type, doc.doc_number, doc.buyer_snapshot, override=doc.display_name
    )
    return FileResponse(
        path=str(full_path),
        media_type="application/pdf",
        headers={"Content-Disposition": content_disposition_attachment(f"{display}.pdf")},
    )


@router.get("/{document_id}/export")
async def export_document(
    order_id: uuid.UUID,
    document_id: uuid.UUID,
    actor: CurrentUser,
    db: AsyncSession = Depends(get_db),
):
    """Выгрузить документ в редактируемом формате (xlsx — счёт/ТТН/УПД, docx — доверенность).

    Файл строится на лету из сохранённого снимка документа, поэтому совпадает
    с выпущенным PDF и доступен для уже существующих документов.
    """
    order = await get_order(db, order_id, actor)  # проверка доступа
    doc = await document_service.get_document(db, document_id)
    if doc.order_id != order_id:
        raise ForbiddenError("Документ не принадлежит этой заявке")
    if doc.status not in (DocumentStatus.READY, DocumentStatus.SENT):
        raise NotFoundError("Документ ещё не готов")

    dtype = doc.doc_type.value if hasattr(doc.doc_type, "value") else str(doc.doc_type)
    try:
        ctx = await document_service.build_export_ctx(db, doc, order)
        content, ext, mime = document_export.export_document(dtype, ctx)
    except ValueError as exc:
        raise ValidationError(str(exc))

    display = document_service.document_display_name(
        doc.doc_type, doc.doc_number, doc.buyer_snapshot, override=doc.display_name
    )
    return Response(
        content=content,
        media_type=mime,
        headers={"Content-Disposition": content_disposition_attachment(f"{display}.{ext}")},
    )


class RenameDocumentRequest(BaseModel):
    # Пустая строка / null — вернуть авто-имя («166 ОТК»).
    display_name: str | None = None


@router.patch("/{document_id}", response_model=DocumentResponse)
async def rename_document(
    order_id: uuid.UUID,
    document_id: uuid.UUID,
    data: RenameDocumentRequest,
    actor: CurrentUser,
    db: AsyncSession = Depends(get_db),
):
    """Переименовать документ (правки 2026-08-24).

    Ручное имя перекрывает авто-«{номер} {КраткоеИмяОрг}» везде: файл при
    скачивании, вложение письма, подпись в чате, списки. Официальный номер
    внутри PDF не меняется. Только менеджер/админ.
    """
    if actor.role not in ("manager", "admin"):
        raise ForbiddenError("Переименовывать документы может менеджер или администратор")

    await get_order(db, order_id, actor)  # проверка доступа
    doc = await document_service.get_document(db, document_id)
    if doc.order_id != order_id:
        raise ForbiddenError("Документ не принадлежит этой заявке")

    name = (data.display_name or "").strip()
    if len(name) > 120:
        raise ValidationError("Название слишком длинное (максимум 120 символов)")
    doc.display_name = name or None
    await db.commit()
    await db.refresh(doc)
    return _with_display(doc)


@router.post("/{document_id}/send", status_code=200)
async def send_document_to_chat(
    order_id: uuid.UUID,
    document_id: uuid.UUID,
    actor: CurrentUser,
    db: AsyncSession = Depends(get_db),
):
    """Отправить документ в чат по заявке.

    Находит или создаёт диалог заявки, отправляет сообщение типа 'document',
    обновляет статус документа на SENT.
    Доступно менеджеру и администратору.
    """
    if actor.role not in ("manager", "admin"):
        raise ForbiddenError("Отправлять документы в чат может менеджер или администратор")

    order = await get_order(db, order_id, actor)
    doc = await document_service.get_document(db, document_id)

    if doc.order_id != order_id:
        raise ForbiddenError("Документ не принадлежит этой заявке")

    try:
        result = await document_service.send_document_to_chat(db, order, doc, actor)
    except httpx.HTTPStatusError as exc:
        log.error("Chat service error sending doc %s: %s %s", document_id, exc.response.status_code, exc.response.text)
        raise ValidationError(f"Ошибка чат-сервиса: {exc.response.status_code}")
    except httpx.RequestError as exc:
        log.error("Chat service unreachable: %s", exc)
        raise ValidationError("Чат-сервис недоступен")

    await db.commit()
    return result


async def _check_send_email_rate(actor_id: uuid.UUID) -> None:
    """Лимит 5 отправок документов в минуту на пользователя. Защита от спама/DoS.

    Считаем общее количество отправок этого менеджера, а не per-document — иначе
    можно слать тот же документ в цикле меняя document_id (для разных заявок).
    """
    r = aioredis.from_url(settings.redis_url, decode_responses=True)
    try:
        key = f"send_email_rl:{actor_id}"
        n = await r.incr(key)
        if n == 1:
            await r.expire(key, 60)
        if n > 5:
            raise HTTPException(status_code=429, detail="too many email sends; wait 1 minute")
    finally:
        await r.aclose()


@router.post("/{document_id}/send-email", status_code=200)
async def send_document_by_email(
    order_id: uuid.UUID,
    document_id: uuid.UUID,
    actor: CurrentUser,
    db: AsyncSession = Depends(get_db),
):
    """Отправить PDF документа клиенту на email.

    Адрес получателя берётся ТОЛЬКО из профиля клиента заявки (billing_email
    или user.email через auth_service). Произвольный адрес в теле запроса не
    принимаем — иначе менеджер может слать чужие документы куда угодно, а клиент
    может отправить письмо только на свой же адрес (он резолвится по order.client_id,
    а доступ к заявке проверен get_order ниже).

    Доступно менеджеру, администратору и клиенту по своей заявке. Rate-limit:
    5 отправок/мин на пользователя. При ошибке SMTP — 503, статус документа
    не меняется.
    """
    if actor.role not in ("manager", "admin", "client"):
        raise ForbiddenError("Отправлять документы по email может менеджер, администратор или клиент по своей заявке")

    await _check_send_email_rate(actor.id)

    order = await get_order(db, order_id, actor)
    doc = await document_service.get_document(db, document_id)

    if doc.order_id != order_id:
        raise ForbiddenError("Документ не принадлежит этой заявке")

    try:
        result = await document_service.send_document_by_email(db, order, doc)
    except NotFoundError:
        raise HTTPException(status_code=404, detail="document file missing")
    except ValidationError as exc:
        msg = str(exc)
        if msg == "document not ready":
            raise HTTPException(status_code=409, detail="document not ready")
        if msg == "recipient has no email":
            raise HTTPException(status_code=422, detail="recipient has no email")
        raise HTTPException(status_code=503, detail="email service unavailable")
    except Exception as exc:
        log.error("send_document_by_email failed for doc %s: %s", document_id, exc)
        raise HTTPException(status_code=503, detail="email service unavailable")

    await db.commit()
    return result
