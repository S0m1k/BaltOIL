"""
Генерация договора поставки нефтепродуктов (PDF) и его учёт.

Договор живёт на клиенте (не на заявке): один активный договор на пару
(продавец, клиент). Реквизиты обеих сторон снимаются в JSONB на момент
заключения — изменение реквизитов не ломает уже выпущенный договор.

PDF сохраняется в MEDIA_ROOT/contracts/{client_id}/{contract_number}.pdf.
"""
import asyncio
import logging
import os
import re
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

import httpx
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.config import settings
from app.core.dependencies import TokenUser
from app.core.exceptions import NotFoundError, ValidationError
from app.core.media import resolve_media_path
from app.models.contract import Contract, ContractMonthCounter, ContractStatus
from app.models.seller import Seller
from app.services import seller_numbering, seller_service
from app.services.document_service import (  # переиспользуем Jinja+WeasyPrint
    _render_pdf,
    _short_sign_name,
    seller_signature_data_uri,
    seller_stamp_data_uri,
)
from app.services.legal_entity_service import get_seller_snapshot

log = logging.getLogger(__name__)

MEDIA_ROOT = Path(os.environ.get("MEDIA_ROOT", "/app/media"))

_MONTHS_RU = (
    "", "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)


# ── Нумерация договоров ─────────────────────────────────────────────────────────

# Сквозной (не помесячный) счётчик номеров договоров: заказчик подтвердил, что
# порядковый номер не сбрасывается каждый месяц (057/05 → 058/06 → 059/07),
# /MM — это просто месяц подписания. Единый фиксированный ключ строки счётчика.
# Это стиль основного продавца (seq_slash_month, ключ "GLOBAL").
#
# 08.12.2026, Ирина: у второй нашей организации номер договора «номер-год»
# (005-26), нумерация с нуля — стиль seq_dash_year. 15.12.2026, Ирина: «по
# договорам нумерация продолжается» — с нового года ряд НЕ обнуляется (051-27
# после 050-26). Ключи и формат — в seller_numbering.
_GLOBAL_CONTRACT_COUNTER_KEY = seller_numbering.LEGACY_CONTRACT_KEY


async def _next_contract_number(db: AsyncSession, seller: Seller) -> str:
    """Атомарно выдать номер договора продавца: '058/06' или '005-26' (по его стилю)."""
    now = datetime.now(timezone.utc)
    key = seller_numbering.contract_counter_key(seller.code)
    stmt = (
        pg_insert(ContractMonthCounter)
        .values(month_key=key, last_seq=1)
        .on_conflict_do_update(
            index_elements=["month_key"],
            set_={"last_seq": ContractMonthCounter.last_seq + 1},
        )
        .returning(ContractMonthCounter.last_seq)
    )
    result = await db.execute(stmt)
    seq: int = result.scalar_one()
    return seller_numbering.format_contract_number(
        seller.contract_number_style, seq, month=now.month, year=now.year
    )


async def _ensure_number_free(
    db: AsyncSession, seller_id: uuid.UUID, number: str, exclude_id: uuid.UUID | None = None
) -> None:
    """Номер договора уникален в пределах продавца (у второго продавца свой ряд)."""
    conds = [Contract.seller_id == seller_id, Contract.contract_number == number]
    if exclude_id is not None:
        conds.append(Contract.id != exclude_id)
    if (await db.execute(select(Contract.id).where(*conds))).first() is not None:
        raise ValidationError("Договор с таким номером уже существует")


# ── Реквизиты покупателя из auth_service ───────────────────────────────────────

async def _fetch_buyer_legal_profile(
    client_id: uuid.UUID,
    organization_id: uuid.UUID | None = None,
    *,
    missing_message: str = "У клиента не заполнены юридические реквизиты — договор сформировать нельзя",
) -> dict:
    """Полные юр-реквизиты для договора.

    Если передан organization_id — реквизиты организации (auth проверяет членство),
    иначе legacy: company-профиль клиента. 404 (физлицо / нет ИНН) → ValidationError.
    Недоступность сервиса → 503.
    """
    base = settings.auth_service_url.rstrip("/")
    url = f"{base}/api/v1/internal/users/{client_id}/legal-profile"
    params = {"organization_id": str(organization_id)} if organization_id else None
    headers = {"X-Internal-Secret": settings.internal_api_secret}
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            r = await client.get(url, params=params, headers=headers)
        if r.status_code == 404:
            raise ValidationError(missing_message)
        r.raise_for_status()
        return r.json()
    except ValidationError:
        raise
    except Exception as exc:
        log.error("auth_service legal-profile failed for %s: %s", client_id, exc)
        from fastapi import HTTPException
        raise HTTPException(status_code=503, detail="Сервис авторизации недоступен")


# ── Хелперы ────────────────────────────────────────────────────────────────────

# ── Родительный падеж для преамбулы («в лице Генерального директора Борзяева Д.Г.») ──

# petrovich склоняет ФИО, но не служебные названия должностей — для них своя
# таблица. Не претендует на полноту, покрывает реально встречающиеся в БД
# варианты; неизвестная должность возвращается без изменений (лучше нейтрально
# неправильный падеж, чем сломанный PDF).
_TITLE_GENITIVE = {
    "генеральный директор": "Генерального директора",
    "директор": "Директора",
    "руководитель": "руководителя",
    "исполнительный директор": "Исполнительного директора",
    "коммерческий директор": "Коммерческого директора",
    "управляющий": "управляющего",
    "президент": "президента",
    "учредитель": "учредителя",
}


def _title_genitive(title: str | None) -> str:
    """'Генеральный директор' → 'Генерального директора'. Фоллбэк — исходная строка."""
    if not title:
        return "Генерального директора"
    key = title.strip().lower()
    return _TITLE_GENITIVE.get(key, title)


def _name_genitive(full_name: str | None) -> str:
    """'Борзяев Дмитрий Геннадьевич' → 'Борзяева Дмитрия Геннадьевича' (родительный падеж).

    Через petrovich; при любой ошибке/неполном ФИО — фоллбэк на исходную строку
    в именительном падеже (никогда не должны падать из-за генерации PDF).
    """
    if not full_name:
        return "________________"
    parts = full_name.split()
    if len(parts) < 2:
        return full_name
    try:
        from petrovich.main import Petrovich
        from petrovich.enums import Case, Gender

        last_name = parts[0]
        first_name = parts[1]
        middle_name = parts[2] if len(parts) >= 3 else ""

        # Определяем пол по отчеству (Геннадьевич/Геннадьевна) — petrovich требует Gender.
        gender = Gender.FEMALE if middle_name.lower().endswith(("вна", "чна")) else Gender.MALE

        p = Petrovich()
        last_g = p.lastname(last_name, Case.GENITIVE, gender)
        first_g = p.firstname(first_name, Case.GENITIVE, gender)
        middle_g = p.middlename(middle_name, Case.GENITIVE, gender) if middle_name else ""

        result = " ".join(x for x in (last_g, first_g, middle_g) if x)
        return result or full_name
    except Exception as exc:
        log.warning("contract.name_genitive_failed name=%r: %s", full_name, exc)
        return full_name


_IP_NAME_PREFIX = re.compile(r"^\s*(ИП|Индивидуальный\s+предприниматель)\s+", re.IGNORECASE)


def _is_sole_proprietor(party: dict) -> bool:
    """ИП: 12-значный ИНН или «ИП …» в названии.

    Отдельной ОПФ в реквизитах нет, а снимок покупателя в старых договорах
    уже сохранён — поэтому определяем по данным снимка, без похода в auth.
    """
    inn = (party.get("inn") or "").strip()
    return len(inn) == 12 or bool(_IP_NAME_PREFIX.match(party.get("name") or ""))


def _buyer_sign_name(buyer: dict) -> str:
    """У ИП подписывает он сам: ФИО берём из названия, если директор не заполнен."""
    name = buyer.get("director_name")
    if not name and _is_sole_proprietor(buyer):
        name = _IP_NAME_PREFIX.sub("", buyer.get("name") or "")
    return _short_sign_name(name)


_OOO_RE = re.compile(r"(?<![\w])ООО(?![\w])")
_FILENAME_BAD = re.compile(r'[\/:*?"<>|«»\s]+')


def expand_legal_form(name: str | None) -> str:
    """«ООО "Ромашка"» → «Общество с ограниченной ответственностью "Ромашка"».

    В тексте договора форма собственности пишется полностью (правка 2026-10-29).
    """
    return _OOO_RE.sub("Общество с ограниченной ответственностью", name or "")


def _party_for_contract(party: dict) -> dict:
    """Копия реквизитов стороны с полным названием организации (снимок не трогаем)."""
    return {**party, "name": expand_legal_form(party.get("name"))}


def contract_file_name(contract: Contract, ext: str) -> str:
    """«Договор № 058 ООО Ромашка.docx» — номер и название заказчика."""
    number = str(contract.contract_number).replace("/", "-")
    buyer = (contract.buyer_snapshot or {}).get("name") or ""
    title = _FILENAME_BAD.sub(" ", buyer)
    title = re.sub(r"\s+", " ", title).strip()[:80]
    return f"Договор № {number}{' ' + title if title else ''}.{ext}"


def _plus_five_years(d: date) -> date:
    try:
        return d.replace(year=d.year + 5)
    except ValueError:  # 29 февраля → 28-е
        return d.replace(year=d.year + 5, day=28)


def _save_contract_pdf(
    client_id: uuid.UUID, contract_number: str, pdf_bytes: bytes, seller_code: str | None = None
) -> str:
    # У не-исторического продавца код входит в имя файла: номера продавцов могут
    # совпасть («001/06» у обоих), а PDF клиента лежит в одной папке.
    safe_name = re.sub(r"[^\w\-]", "_", contract_number) + ".pdf"
    if seller_code and not seller_numbering.is_legacy_seller(seller_code):
        safe_name = f"{seller_code}_{safe_name}"
    doc_dir = MEDIA_ROOT / "contracts" / str(client_id)
    doc_dir.mkdir(parents=True, exist_ok=True)
    file_path = doc_dir / safe_name
    file_path.write_bytes(pdf_bytes)
    return str(file_path.relative_to(MEDIA_ROOT))


async def get_active_contract(
    db: AsyncSession,
    client_id: uuid.UUID,
    organization_id: uuid.UUID | None = None,
    seller_id: uuid.UUID | None = None,
) -> Contract | None:
    """Активный договор на (продавец, клиент, организация); seller_id=None — продавец по умолчанию."""
    if seller_id is None:
        seller_id = await seller_service.get_default_id(db)
    conds = [
        Contract.seller_id == seller_id,
        Contract.client_id == client_id,
        Contract.status == ContractStatus.ACTIVE,
    ]
    # Договор на организацию ищем по организации; legacy (без org) — по NULL.
    if organization_id is not None:
        conds.append(Contract.organization_id == organization_id)
    else:
        conds.append(Contract.organization_id.is_(None))
    result = await db.execute(
        select(Contract)
        .where(*conds)
        .order_by(Contract.created_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def get_active_contract_by_org(
    db: AsyncSession,
    organization_id: uuid.UUID,
    seller_id: uuid.UUID | None = None,
    *,
    any_seller: bool = False,
) -> Contract | None:
    """Активный договор организации с продавцом (по умолчанию — основной), любой
    участник-владелец. Для кнопки «Договор» на карточке юрлица — ищем по
    organization_id, без привязки к client_id."""
    conds = [Contract.organization_id == organization_id, Contract.status == ContractStatus.ACTIVE]
    if not any_seller:
        if seller_id is None:
            seller_id = await seller_service.get_default_id(db)
        conds.append(Contract.seller_id == seller_id)
    result = await db.execute(
        select(Contract)
        .where(*conds)
        .order_by(Contract.created_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


# ── Уведомление admin+manager ──────────────────────────────────────────────────

async def _notify_contract_created(contract: Contract, pdf_bytes: bytes) -> None:
    """Письмо с PDF договора всем активным admin+manager. Best-effort — не падаем."""
    import base64

    auth_base = settings.auth_service_url.rstrip("/")
    notif_base = settings.notification_service_url.rstrip("/")
    headers = {"X-Internal-Secret": settings.internal_api_secret}
    client_name = (contract.buyer_snapshot or {}).get("name", "—")
    signed = contract.signed_at.strftime("%d.%m.%Y") if contract.signed_at else "—"
    until = contract.effective_until.strftime("%d.%m.%Y") if contract.effective_until else "—"

    subject = f"Договор № {contract.contract_number} с клиентом {client_name}"
    body = (
        f"Договор № {contract.contract_number} с клиентом {client_name} создан.\n\n"
        f"Дата заключения: {signed}\n"
        f"Действителен до: {until}\n\n"
        "Файл договора во вложении.\n\n"
        "—\nСЗТК"
    )
    content_b64 = base64.b64encode(pdf_bytes).decode()
    safe_num = re.sub(r"[^\w\-]", "_", contract.contract_number)
    filename = f"contract_{safe_num}.pdf"

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.get(f"{auth_base}/api/v1/internal/users/admin-recipients", headers=headers)
            r.raise_for_status()
            recipients = r.json()
            for email in recipients:
                try:
                    await client.post(
                        f"{notif_base}/internal/email/send-with-attachment",
                        json={
                            "to": email,
                            "subject": subject,
                            "body": body,
                            "attachment": {
                                "filename": filename,
                                "content_base64": content_b64,
                                "mime_type": "application/pdf",
                            },
                        },
                        headers=headers,
                    )
                except Exception as exc:
                    log.warning("contract email to %s failed: %s", email, exc)
    except Exception as exc:
        log.warning("contract.notify failed for %s: %s", contract.contract_number, exc)


def _build_contract_ctx(
    seller: dict,
    buyer: dict,
    contract_number: str,
    signed_at: date,
    effective_until: date,
    seller_row: Seller | None = None,
) -> dict:
    """Контекст для рендера contract.html — общий для создания и перегенерации."""
    return {
        "contract_number":  contract_number,
        "city":             "Санкт-Петербург",
        "signed_day":       f"{signed_at.day:02d}",
        "signed_month_ru":  _MONTHS_RU[signed_at.month],
        "signed_year":      signed_at.year,
        "effective_until":  effective_until.strftime("%d.%m.%Y"),
        "seller":           _party_for_contract(seller),
        "buyer":            _party_for_contract(buyer),
        "seller_sign_name": _short_sign_name(seller.get("director_name")),
        "buyer_sign_name":  _buyer_sign_name(buyer),
        "buyer_is_ip":      _is_sole_proprietor(buyer),
        "seller_signature": seller_signature_data_uri(seller_row),
        "seller_stamp":      seller_stamp_data_uri(seller_row),
        # Родительный падеж для преамбулы "в лице ... кого" (правка 2026-06-24).
        "seller_title_genitive":    _title_genitive(seller.get("director_title")),
        "seller_director_genitive": _name_genitive(seller.get("director_name")),
        "buyer_title_genitive":     _title_genitive(buyer.get("director_title")),
        "buyer_director_genitive":  _name_genitive(buyer.get("director_name")),
    }


# ── Публичное API ───────────────────────────────────────────────────────────────

class ContractNotNeeded(ValidationError):
    """Организация работает без договора (галочка в карточке, 14.12.2026)."""


async def create_contract(
    db: AsyncSession,
    client_id: uuid.UUID,
    actor: TokenUser,
    organization_id: uuid.UUID | None = None,
    *,
    contract_number: str | None = None,
    signed_at: date | None = None,
    seller_id: uuid.UUID | None = None,
    notify: bool = True,
) -> Contract:
    """Сформировать договор поставки для юрлица от имени продавца.

    seller_id — наша организация, с которой заключается договор (None — продавец
    по умолчанию); нумерация и реквизиты — этого продавца. Продавец должен быть
    активен (иначе 422).

    contract_number / signed_at — необязательные ручные значения (окно реквизитов
    при создании организации); без них — следующий номер по счётчику и сегодняшняя дата.

    При organization_id — договор на организацию (реквизиты из неё). Иначе legacy:
    company-профиль клиента. Идемпотентно: активный договор на ту же пару
    (клиент, организация) возвращается без повторной генерации и письма.
    """
    # Транзакционный advisory-lock по (клиент, организация) сериализует параллельные
    # создания договора (защита от гонки «два активных договора»). Снимается на commit.
    seller_row = (
        await seller_service.get_default(db) if seller_id is None
        else await seller_service.require_active(db, seller_id)
    )
    seller_id = seller_row.id
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
        {"k": f"contract:{seller_id}:{client_id}:{organization_id or ''}"},
    )

    existing = await get_active_contract(db, client_id, organization_id, seller_id)
    if existing is not None:
        log.info("audit action=contract.skip_existing client_id=%s org_id=%s number=%s",
                 client_id, organization_id, existing.contract_number)
        return existing

    seller = await get_seller_snapshot(db, seller_id)
    if not seller:
        raise ValidationError("Реквизиты продавца не заданы — договор сформировать нельзя")
    buyer = await _fetch_buyer_legal_profile(client_id, organization_id)
    if buyer.get("no_contract"):
        raise ContractNotNeeded(
            "Организация работает без договора. Чтобы оформить договор, "
            "снимите галочку «Без договора» в карточке организации"
        )

    if contract_number:
        await _ensure_number_free(db, seller_id, contract_number)
    else:
        contract_number = await _next_contract_number(db, seller_row)
    signed_at = signed_at or datetime.now(timezone.utc).date()
    effective_until = _plus_five_years(signed_at)

    ctx = _build_contract_ctx(
        seller, buyer, contract_number, signed_at, effective_until, seller_row=seller_row
    )

    # WeasyPrint — CPU-bound; в отдельный поток, чтобы не блокировать event loop.
    pdf_bytes = await asyncio.to_thread(_render_pdf, "contract.html", ctx)
    file_path = _save_contract_pdf(client_id, contract_number, pdf_bytes, seller_row.code)

    contract = Contract(
        seller_id=seller_id,
        seller=seller_row,
        client_id=client_id,
        organization_id=organization_id,
        contract_number=contract_number,
        seller_snapshot=seller,
        buyer_snapshot=buyer,
        signed_at=signed_at,
        effective_until=effective_until,
        status=ContractStatus.ACTIVE,
        file_path=file_path,
        created_by_id=actor.id,
    )
    db.add(contract)
    try:
        await db.flush()
    except Exception:
        # 11.12.2026: PDF уже на диске, а запись договора не прошла — не оставляем сироту.
        try:
            resolve_media_path(MEDIA_ROOT, file_path).unlink(missing_ok=True)
        except (OSError, ValueError) as exc:
            log.warning("contract.create: orphan pdf cleanup failed %s: %s", file_path, exc)
        raise

    log.info("audit action=contract.created client_id=%s number=%s actor_id=%s",
             client_id, contract_number, actor.id)

    # Массовое «прикрепление» организаций к продавцу шлёт уведомления не по каждому.
    if notify:
        await _notify_contract_created(contract, pdf_bytes)
    return contract


def build_contract_export_ctx(contract: Contract) -> dict:
    """Контекст договора для выгрузки в docx (из сохранённого снимка)."""
    seller = contract.seller_snapshot or {}
    buyer = contract.buyer_snapshot or {}
    signed = contract.signed_at
    return {
        "contract_number":  contract.contract_number,
        "city":             "Санкт-Петербург",
        "signed_day":       f"{signed.day:02d}" if signed else "",
        "signed_month_ru":  _MONTHS_RU[signed.month] if signed else "",
        "signed_year":      signed.year if signed else "",
        "effective_until":  contract.effective_until.strftime("%d.%m.%Y") if contract.effective_until else "",
        "seller":           _party_for_contract(seller),
        "buyer":            _party_for_contract(buyer),
        "seller_sign_name": _short_sign_name(seller.get("director_name")),
        "buyer_sign_name":  _buyer_sign_name(buyer),
        "buyer_is_ip":      _is_sole_proprietor(buyer),
        "seller_title_genitive":    _title_genitive(seller.get("director_title")),
        "seller_director_genitive": _name_genitive(seller.get("director_name")),
        "buyer_title_genitive":     _title_genitive(buyer.get("director_title")),
        "buyer_director_genitive":  _name_genitive(buyer.get("director_name")),
    }


async def list_contracts(db: AsyncSession, client_id: uuid.UUID) -> list[Contract]:
    result = await db.execute(
        select(Contract)
        .where(Contract.client_id == client_id)
        .order_by(Contract.created_at.desc())
    )
    return list(result.scalars().all())


async def get_contract(db: AsyncSession, contract_id: uuid.UUID) -> Contract:
    result = await db.execute(select(Contract).where(Contract.id == contract_id))
    contract = result.scalar_one_or_none()
    if not contract:
        raise NotFoundError("Договор не найден")
    return contract


async def list_seller_org_contracts(db: AsyncSession, seller_id: uuid.UUID) -> list[Contract]:
    """Активные договоры продавца на организации клиентов (по одному на организацию, свежий)."""
    result = await db.execute(
        select(Contract)
        .where(
            Contract.seller_id == seller_id,
            Contract.status == ContractStatus.ACTIVE,
            Contract.organization_id.is_not(None),
        )
        .order_by(Contract.created_at.desc())
    )
    seen: set[uuid.UUID] = set()
    out: list[Contract] = []
    for c in result.scalars().all():
        if c.organization_id in seen:
            continue
        seen.add(c.organization_id)
        out.append(c)
    return out


async def list_all_contracts(db: AsyncSession) -> list[Contract]:
    """Все договоры (для реестра, staff-only)."""
    result = await db.execute(select(Contract).order_by(Contract.created_at.desc()))
    return list(result.scalars().all())


async def regenerate_contract(
    db: AsyncSession,
    contract: Contract,
    actor: TokenUser,
    *,
    new_number: str | None = None,
    new_signed_at: date | None = None,
) -> Contract:
    """Перевыпустить PDF договора с правкой номера и/или даты подписания.

    Реквизиты продавца снимаются заново (могли измениться); реквизиты
    покупателя берутся из уже сохранённого снимка договора.
    """
    old_file_path = contract.file_path
    if new_number is not None and new_number != contract.contract_number:
        await _ensure_number_free(db, contract.seller_id, new_number, exclude_id=contract.id)
        contract.contract_number = new_number

    if new_signed_at is not None:
        contract.signed_at = new_signed_at
        contract.effective_until = _plus_five_years(new_signed_at)

    seller_row = await seller_service.require(db, contract.seller_id)
    seller = await get_seller_snapshot(db, contract.seller_id)
    if not seller:
        raise ValidationError("Реквизиты продавца не заданы — договор сформировать нельзя")
    contract.seller_snapshot = seller
    # Реквизиты покупателя тоже подтягиваем заново, чтобы перевыпущенный документ
    # не остался со старыми данными; при недоступности auth — прежний снимок.
    try:
        contract.buyer_snapshot = await _fetch_buyer_legal_profile(
            contract.client_id, contract.organization_id
        )
    except Exception as exc:
        log.warning("contract.regenerate: buyer refresh failed for %s: %s", contract.id, exc)
    buyer = contract.buyer_snapshot

    ctx = _build_contract_ctx(
        seller, buyer, contract.contract_number, contract.signed_at, contract.effective_until,
        seller_row=seller_row,
    )

    pdf_bytes = await asyncio.to_thread(_render_pdf, "contract.html", ctx)
    file_path = _save_contract_pdf(
        contract.client_id, contract.contract_number, pdf_bytes, seller_row.code
    )
    contract.file_path = file_path
    if old_file_path and old_file_path != file_path:
        # Иначе после смены номера на диске остаётся PDF со старым номером.
        try:
            resolve_media_path(MEDIA_ROOT, old_file_path).unlink(missing_ok=True)
        except (OSError, ValueError) as exc:
            log.warning("contract.regenerate: old pdf cleanup failed %s: %s", old_file_path, exc)

    await db.flush()

    log.info(
        "audit action=contract.regenerated contract_id=%s number=%s actor_id=%s",
        contract.id, contract.contract_number, actor.id,
    )

    return contract
