"""Продавцы (наши организации): справочник, выбор продавца для заявки.

08.12.2026, Ирина: «добавить ещё одну организацию (нашу), и чтобы при создании
заявки можно было выбирать, от какой организации заявка». Реквизиты продавца
версионируются в legal_entity_service; здесь — идентичность (код, название,
стиль нумерации договоров), права и правила выбора.
"""
from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime, timezone

from sqlalchemy import Integer, cast, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import TokenUser
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.models.contract import Contract, ContractMonthCounter
from app.models.document import DocNumberCounter, Document, DocumentType
from app.models.seller import CONTRACT_NUMBER_STYLES, Seller
from app.services import seller_numbering

log = logging.getLogger(__name__)

ROLE_ADMIN = "admin"
ROLE_MANAGER = "manager"
STAFF_ROLES = (ROLE_ADMIN, ROLE_MANAGER)

CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,11}$")


def validate_code(code: str) -> str:
    code = (code or "").strip().upper()
    if not CODE_RE.fullmatch(code):
        raise ValidationError(
            "Код продавца: 2–12 символов, латинские буквы/цифры/подчёркивание, первый — буква"
        )
    return code


def validate_style(style: str) -> str:
    if style not in CONTRACT_NUMBER_STYLES:
        raise ValidationError(
            f"Стиль номера договора должен быть одним из: {', '.join(CONTRACT_NUMBER_STYLES)}"
        )
    return style


# ── Чтение ─────────────────────────────────────────────────────────────────────

async def get_default(db: AsyncSession) -> Seller:
    """Продавец по умолчанию (ровно один; создаётся миграцией 0038)."""
    result = await db.execute(select(Seller).where(Seller.is_default.is_(True)).limit(1))
    seller = result.scalar_one_or_none()
    if seller is None:
        raise ValidationError("Не настроен продавец по умолчанию")
    return seller


async def get_default_id(db: AsyncSession) -> uuid.UUID:
    return (await get_default(db)).id


async def get_by_id(db: AsyncSession, seller_id: uuid.UUID) -> Seller | None:
    return await db.get(Seller, seller_id)


async def require(db: AsyncSession, seller_id: uuid.UUID) -> Seller:
    seller = await get_by_id(db, seller_id)
    if seller is None:
        raise NotFoundError("Продавец не найден")
    return seller


async def require_active(db: AsyncSession, seller_id: uuid.UUID) -> Seller:
    """Продавец для выбора в заявке/договоре: должен существовать и быть активным (иначе 422)."""
    seller = await get_by_id(db, seller_id)
    if seller is None or not seller.is_active:
        raise ValidationError("Организация не найдена или в архиве — выберите другую")
    return seller


async def resolve_or_default(db: AsyncSession, seller_id: uuid.UUID | None) -> Seller:
    """seller_id из запроса (старые клиенты API его не шлют) → продавец; None → по умолчанию."""
    if seller_id is None:
        return await get_default(db)
    return await require(db, seller_id)


async def list_sellers(db: AsyncSession, actor: TokenUser) -> list[Seller]:
    """admin — все продавцы; менеджер — только активные (для выбора в заявке)."""
    if actor.role not in STAFF_ROLES:
        raise ForbiddenError("Список продавцов доступен сотрудникам")
    query = select(Seller).order_by(Seller.is_default.desc(), Seller.created_at)
    if actor.role != ROLE_ADMIN:
        query = query.where(Seller.is_active.is_(True))
    return list((await db.execute(query)).scalars().all())


# ── Выбор продавца для заявки ─────────────────────────────────────────────────

def choose_order_seller_id(
    *,
    is_staff: bool,
    requested_id: uuid.UUID | None,
    default_id: uuid.UUID,
) -> uuid.UUID:
    """Чистое правило выбора продавца новой заявки.

    1. staff передал seller_id — он; клиентский seller_id ИГНОРИРУЕТСЯ (клиент
       продавца не выбирает — решение 08.12.2026; 403 не даём, чтобы
       старый/чужой фронт не ломался).
    2. Иначе — продавец по умолчанию, ДАЖЕ если у клиента есть договор только с
       другим продавцом. 13.12.2026, Ирина: «по умолчанию новая организация».
       Прежнее правило «брать продавца из договора» оставило бы всех старых
       клиентов на прежнюю организацию. Договор с новым продавцом создаётся вместе с заявкой.
    """
    if is_staff and requested_id is not None:
        return requested_id
    return default_id


async def resolve_order_seller(
    db: AsyncSession, actor: TokenUser, requested_id: uuid.UUID | None
) -> Seller:
    """Продавец новой заявки по правилам choose_order_seller_id; архивный → 422."""
    default = await get_default(db)
    seller_id = choose_order_seller_id(
        is_staff=actor.role in STAFF_ROLES,
        requested_id=requested_id,
        default_id=default.id,
    )
    return await require_active(db, seller_id)


# ── Запись (admin) ────────────────────────────────────────────────────────────

def _require_admin(actor: TokenUser) -> None:
    if actor.role != ROLE_ADMIN:
        raise ForbiddenError("Продавцов настраивает только администратор")


async def create_seller(
    db: AsyncSession,
    *,
    code: str,
    title: str,
    contract_number_style: str,
    actor: TokenUser,
) -> Seller:
    _require_admin(actor)
    code = validate_code(code)
    style = validate_style(contract_number_style)
    title = (title or "").strip()
    if not title:
        raise ValidationError("Укажите название организации")
    dup = await db.execute(select(Seller.id).where(Seller.code == code))
    if dup.first() is not None:
        raise ConflictError("Продавец с таким кодом уже есть")
    seller = Seller(
        code=code, title=title, contract_number_style=style,
        is_default=False, is_active=True,
    )
    db.add(seller)
    await db.flush()
    log.info("audit action=seller.created actor_id=%s seller_id=%s code=%s", actor.id, seller.id, code)
    return seller


_INVOICE_TYPES = (
    DocumentType.INVOICE, DocumentType.INVOICE_PRELIMINARY, DocumentType.INVOICE_FINAL,
)


async def _last_issued_invoice(
    db: AsyncSession, seller_id: uuid.UUID, numbering_year: int
) -> int | None:
    """Наибольший номер счёта в ряду организации (аннулированные тоже: номер занят)."""
    # substring по regex даёт NULL для старых номеров вида INV-2026-000069
    number = cast(func.substring(Document.doc_number, "^[0-9]{1,9}$"), Integer)
    return (await db.execute(
        select(func.max(number)).where(
            Document.seller_id == seller_id, Document.doc_type.in_(_INVOICE_TYPES),
            Document.numbering_year == numbering_year,
        )
    )).scalar_one_or_none()


async def _last_issued_contract(db: AsyncSession, seller_id: uuid.UUID) -> int | None:
    """Наибольший порядковый номер договора организации («003-26» → 3)."""
    number = cast(func.substring(Contract.contract_number, "^([0-9]{1,9})[-/]"), Integer)
    return (await db.execute(
        select(func.max(number)).where(Contract.seller_id == seller_id)
    )).scalar_one_or_none()


async def get_numbering(db: AsyncSession, seller_id: uuid.UUID) -> dict:
    """Какие номера получат следующий счёт и следующий договор организации."""
    seller = await require(db, seller_id)
    now = datetime.now(timezone.utc)
    invoice_seq = (await db.execute(
        select(DocNumberCounter.last_seq).where(
            DocNumberCounter.prefix_key == seller_numbering.invoice_counter_key(seller.code, now.year)
        )
    )).scalar_one_or_none() or 0
    contract_seq = (await db.execute(
        select(ContractMonthCounter.last_seq).where(
            ContractMonthCounter.month_key == seller_numbering.contract_counter_key(seller.code)
        )
    )).scalar_one_or_none() or 0
    return {
        "next_invoice": invoice_seq + 1,
        "next_invoice_label": seller_numbering.format_invoice_number(seller.code, invoice_seq + 1),
        "next_contract": contract_seq + 1,
        "next_contract_label": seller_numbering.format_contract_number(
            seller.contract_number_style, contract_seq + 1, month=now.month, year=now.year
        ),
        "invoices_restart_yearly": not seller_numbering.is_legacy_seller(seller.code),
    }


async def set_next_invoice_number(
    db: AsyncSession, seller_id: uuid.UUID, next_number: int, actor: TokenUser
) -> None:
    """С какого номера продолжать счета организации (admin).

    14.12.2026, Ирина: «я тебе скажу, с какого счёта пойдёт нумерация, я уже начала
    вручную счета выставлять». Номер не больше уже выпущенного → 422: иначе следующий
    счёт упрётся в uq_documents_seller_year_doc_number.
    """
    _require_admin(actor)
    seller = await require(db, seller_id)
    year = datetime.now(timezone.utc).year
    last_seq = next_number - 1
    # Сначала счётчик (блокирует строку от параллельного счёта), потом проверка
    await db.execute(
        pg_insert(DocNumberCounter)
        .values(prefix_key=seller_numbering.invoice_counter_key(seller.code, year), last_seq=last_seq)
        .on_conflict_do_update(index_elements=["prefix_key"], set_={"last_seq": last_seq})
    )
    last_issued = await _last_issued_invoice(
        db, seller_id, seller_numbering.invoice_numbering_year(seller.code, year)
    )
    if last_issued is not None and next_number <= last_issued:
        raise ValidationError(
            f"Счёт № {seller_numbering.format_invoice_number(seller.code, last_issued)} уже выпущен — "
            f"укажите номер не меньше {last_issued + 1}"
        )
    log.info("audit action=seller.invoice_number_set actor_id=%s seller_id=%s next=%s",
             actor.id, seller_id, next_number)


async def set_next_contract_number(
    db: AsyncSession, seller_id: uuid.UUID, next_number: int, actor: TokenUser
) -> None:
    """С какого номера продолжать договоры (15.12.2026, Ирина: «следующий 003-26»)."""
    _require_admin(actor)
    seller = await require(db, seller_id)
    last_seq = next_number - 1
    await db.execute(
        pg_insert(ContractMonthCounter)
        .values(month_key=seller_numbering.contract_counter_key(seller.code), last_seq=last_seq)
        .on_conflict_do_update(index_elements=["month_key"], set_={"last_seq": last_seq})
    )
    last_issued = await _last_issued_contract(db, seller_id)
    if last_issued is not None and next_number <= last_issued:
        raise ValidationError(
            f"Договор с порядковым номером {last_issued:03d} уже есть — "
            f"укажите номер не меньше {last_issued + 1}"
        )
    log.info("audit action=seller.contract_number_set actor_id=%s seller_id=%s next=%s",
             actor.id, seller_id, next_number)


async def set_numbering(
    db: AsyncSession, seller_id: uuid.UUID, actor: TokenUser,
    *, next_invoice: int | None = None, next_contract: int | None = None,
) -> None:
    if next_invoice is not None:
        await set_next_invoice_number(db, seller_id, next_invoice, actor)
    if next_contract is not None:
        await set_next_contract_number(db, seller_id, next_contract, actor)


async def update_seller(
    db: AsyncSession,
    seller_id: uuid.UUID,
    *,
    fields: dict,
    actor: TokenUser,
) -> Seller:
    """Изменить название/активность/стиль номера/признак «по умолчанию».

    Нельзя отключить продавца по умолчанию; снять флаг is_default можно только
    передав его другому продавцу (is_default=true у другого) — ровно один
    продавец по умолчанию всегда. Смена стиля нумерации влияет только на
    следующие договоры: выпущенные номера не трогаем.
    """
    _require_admin(actor)
    seller = await require(db, seller_id)

    if "title" in fields and fields["title"] is not None:
        title = fields["title"].strip()
        if not title:
            raise ValidationError("Название не может быть пустым")
        seller.title = title
    if "contract_number_style" in fields and fields["contract_number_style"] is not None:
        seller.contract_number_style = validate_style(fields["contract_number_style"])

    make_default = fields.get("is_default")
    if make_default is False and seller.is_default:
        raise ValidationError(
            "Нельзя снять признак «по умолчанию» — назначьте по умолчанию другого продавца"
        )
    new_active = fields.get("is_active")
    if new_active is False and (seller.is_default and make_default is not False):
        # отключение продавца по умолчанию (в том числе одновременно с is_default=true)
        raise ValidationError("Основную организацию нельзя отправить в архив — сначала сделайте основной другую")
    if make_default is True and not seller.is_default:
        # итоговая активность: новое значение, если передано (иначе — текущее)
        if not (seller.is_active if new_active is None else new_active):
            raise ValidationError("Организацию из архива нельзя сделать основной — сначала верните её из архива")
        # Сначала снимаем флаг со старого — частичный уникальный индекс не даёт
        # двух true даже внутри транзакции.
        await db.execute(update(Seller).where(Seller.is_default.is_(True)).values(is_default=False))
        seller.is_default = True
        log.info("audit action=seller.default_changed actor_id=%s seller_id=%s", actor.id, seller.id)
    if new_active is not None:
        seller.is_active = new_active

    try:
        await db.flush()
    except IntegrityError as exc:  # pragma: no cover — защита от гонки
        raise ConflictError("Не удалось сохранить продавца: конфликт данных") from exc
    log.info("audit action=seller.updated actor_id=%s seller_id=%s fields=%s",
             actor.id, seller.id, sorted(fields))
    return seller
