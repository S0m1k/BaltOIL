"""Internal endpoints for service-to-service communication.

These routes are NOT exposed through nginx — they are only accessible
on the Docker internal network. Auth is done via X-Internal-Secret header
(HMAC-safe comparison, same secret used by delivery/notification services).
"""
import hmac
import re
import uuid
from decimal import Decimal
from typing import Annotated
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import or_, select
from pydantic import BaseModel

from app.config import get_settings
from app.core.phone import normalize_phone, normalized_phone_column
from app.database import get_db
from app.models.user import User, UserRole
from app.models.client_profile import ClientProfile
from app.models.organization import Organization, OrganizationMember, MemberStatus, MemberRole


async def _membership_not_required(db: AsyncSession, client_id: uuid.UUID) -> bool:
    """Кому контекст организации отдаём без проверки членства.

    - staff (manager/admin) — ведёт заявки по «ничейным» организациям, созданным
      без клиента-владельца (правки 2026-07-22);
    - разовый клиент (is_one_off, заведён из формы заявки по имени+телефону) —
      он не состоит ни в одной организации и войти в систему не может: заявку
      от юрлица на него оформляет сотрудник. Без этого исключения контекст
      организации не отдавался вовсе, и разовая заявка от юрлица считалась по
      тарифам физлица (баг 2026-09-10).
    """
    user = await db.get(User, client_id)
    if user is None:
        return False
    if user.role in (UserRole.MANAGER, UserRole.ADMIN):
        return True
    res = await db.execute(
        select(ClientProfile.is_one_off).where(ClientProfile.user_id == client_id)
    )
    return bool(res.scalar_one_or_none())


async def _load_member_org(
    db: AsyncSession, client_id: uuid.UUID, organization_id: uuid.UUID
) -> Organization:
    """Загрузить организацию, проверив активное членство клиента. 404 иначе.

    Исключения из проверки членства — см. _membership_not_required.
    """
    res = await db.execute(
        select(Organization)
        .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
        .where(
            Organization.id == organization_id,
            OrganizationMember.user_id == client_id,
            OrganizationMember.status == MemberStatus.ACTIVE,
        )
    )
    org = res.scalar_one_or_none()
    if org:
        return org

    if await _membership_not_required(db, client_id):
        org_res = await db.execute(
            select(Organization).where(
                Organization.id == organization_id,
                Organization.is_archived == False,  # noqa: E712
            )
        )
        org = org_res.scalar_one_or_none()
        if org:
            return org

    raise HTTPException(status_code=404, detail="Organization not found or not a member")

router = APIRouter(prefix="/internal", tags=["internal"])
settings = get_settings()


def _require_internal(
    x_internal_secret: Annotated[str, Header(alias="X-Internal-Secret")],
) -> None:
    if not hmac.compare_digest(x_internal_secret, settings.internal_api_secret):
        raise HTTPException(status_code=403, detail="Invalid internal secret")


class ClientContextResponse(BaseModel):
    user_id: uuid.UUID
    client_type: str           # "individual" | "company"
    credit_allowed: bool
    tariff_id: uuid.UUID | None  # None → order_service uses default tariff
    credit_limit: Decimal | None  # None → no credit limit configured
    fuel_coefficient: float     # multiplier for fuel price (default 1.0)
    delivery_coefficient: float  # multiplier for delivery cost (default 1.0)
    # Режим «только чаты» (правки 2026-07-14): order_service запрещает заявки
    chats_only: bool = False


@router.get(
    "/clients/{client_id}/context",
    response_model=ClientContextResponse,
    dependencies=[Depends(_require_internal)],
)
async def get_client_context(
    client_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    organization_id: uuid.UUID | None = Query(None),
) -> ClientContextResponse:
    """Коммерческий контекст для проверок ценообразования в order_service.

    Если передан organization_id — берём тариф/кредит организации (с проверкой
    членства клиента), иначе — из профиля физлица (заявка «как физлицо»).
    """
    if organization_id is not None:
        org = await _load_member_org(db, client_id, organization_id)
        return ClientContextResponse(
            user_id=client_id,
            client_type="company",
            credit_allowed=org.credit_allowed,
            tariff_id=org.tariff_id,
            credit_limit=org.credit_limit,
            fuel_coefficient=float(org.fuel_coefficient),
            delivery_coefficient=float(org.delivery_coefficient),
        )

    result = await db.execute(
        select(ClientProfile).where(ClientProfile.user_id == client_id)
    )
    profile = result.scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=404, detail="Client profile not found")

    return ClientContextResponse(
        user_id=client_id,
        client_type=profile.client_type.value,
        credit_allowed=profile.credit_allowed,
        tariff_id=profile.tariff_id,
        credit_limit=profile.credit_limit,
        fuel_coefficient=float(profile.fuel_coefficient),
        delivery_coefficient=float(profile.delivery_coefficient),
        chats_only=bool(profile.chats_only),
    )


@router.get(
    "/users/{user_id}/organization-ids",
    response_model=list[uuid.UUID],
    dependencies=[Depends(_require_internal)],
)
async def get_user_organization_ids(
    user_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[uuid.UUID]:
    """ID организаций, в которых пользователь — активный участник.

    Используется order_service для видимости: member видит все заявки своих
    организаций. Архивные организации исключаем.
    """
    res = await db.execute(
        select(OrganizationMember.organization_id)
        .join(Organization, Organization.id == OrganizationMember.organization_id)
        .where(
            OrganizationMember.user_id == user_id,
            OrganizationMember.status == MemberStatus.ACTIVE,
            Organization.is_archived == False,  # noqa: E712
        )
    )
    return [row[0] for row in res.all()]


class BuyerSnapshotResponse(BaseModel):
    """Снимок реквизитов клиента для подстановки в счёт/ТТН/УПД."""
    name: str             # юр. название или ФИО
    inn: str | None
    kpp: str | None
    ogrn: str | None
    legal_address: str | None
    director_name: str | None
    delivery_address: str | None
    no_contract: bool = False  # работает без договора — основание счёта другое


@router.get(
    "/clients/{client_id}/buyer-snapshot",
    response_model=BuyerSnapshotResponse,
    dependencies=[Depends(_require_internal)],
)
async def get_buyer_snapshot(
    client_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    organization_id: uuid.UUID | None = Query(None),
) -> BuyerSnapshotResponse:
    """Реквизиты покупателя для документов (счёт/ТТН/УПД).

    Если передан organization_id — реквизиты организации, иначе — физлица.
    """
    user_result = await db.execute(select(User).where(User.id == client_id))
    user = user_result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if organization_id is not None:
        org = await _load_member_org(db, client_id, organization_id)
        return BuyerSnapshotResponse(
            name=org.company_name,
            inn=org.inn,
            kpp=org.kpp,
            ogrn=org.ogrn,
            legal_address=org.legal_address or org.delivery_address,
            director_name=org.director_name,
            delivery_address=org.delivery_address,
            no_contract=org.no_contract,
        )

    profile_result = await db.execute(
        select(ClientProfile).where(ClientProfile.user_id == client_id)
    )
    profile = profile_result.scalar_one_or_none()
    if profile and profile.client_type.value == "company":
        return BuyerSnapshotResponse(
            name=profile.company_name or user.full_name,
            inn=profile.inn,
            kpp=profile.kpp,
            ogrn=profile.ogrn,
            legal_address=profile.legal_address or profile.delivery_address,
            director_name=profile.director_name,
            delivery_address=profile.delivery_address,
        )
    return BuyerSnapshotResponse(
        name=user.full_name,
        inn=None, kpp=None, ogrn=None,
        legal_address=profile.delivery_address if profile else None,
        director_name=None,
        delivery_address=profile.delivery_address if profile else None,
    )


class BuyerNameItem(BaseModel):
    client_id: uuid.UUID
    organization_id: uuid.UUID | None = None


class BuyerNamesRequest(BaseModel):
    items: list[BuyerNameItem]


class BuyerNameResult(BaseModel):
    client_id: uuid.UUID
    organization_id: uuid.UUID | None = None
    name: str | None = None


@router.post(
    "/orders/buyer-names",
    response_model=list[BuyerNameResult],
    dependencies=[Depends(_require_internal)],
)
async def get_buyer_names(
    body: BuyerNamesRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[BuyerNameResult]:
    """Батч-резолв имени покупателя для заявок: организация (по organization_id)
    иначе ФИО/название клиента-физлица. Используется order_service для вывода
    «кто сделал заявку» в списке и карточке (правки 2026-06-23).

    N запросов сводятся к 3 батч-выборкам (orgs / users / profiles) — без N+1.
    """
    if not body.items:
        return []

    org_ids = {i.organization_id for i in body.items if i.organization_id}
    client_ids = {i.client_id for i in body.items}

    orgs: dict[uuid.UUID, Organization] = {}
    if org_ids:
        res = await db.execute(select(Organization).where(Organization.id.in_(org_ids)))
        orgs = {o.id: o for o in res.scalars().all()}

    users_res = await db.execute(select(User).where(User.id.in_(client_ids)))
    users = {u.id: u for u in users_res.scalars().all()}

    prof_res = await db.execute(
        select(ClientProfile).where(ClientProfile.user_id.in_(client_ids))
    )
    profiles = {p.user_id: p for p in prof_res.scalars().all()}

    def _resolve(item: BuyerNameItem) -> str | None:
        if item.organization_id and item.organization_id in orgs:
            return orgs[item.organization_id].company_name
        prof = profiles.get(item.client_id)
        user = users.get(item.client_id)
        if prof and prof.client_type.value == "company" and prof.company_name:
            return prof.company_name
        return user.full_name if user else None

    return [
        BuyerNameResult(
            client_id=i.client_id,
            organization_id=i.organization_id,
            name=_resolve(i),
        )
        for i in body.items
    ]


class FindBuyersRequest(BaseModel):
    q: str


class FindBuyersResponse(BaseModel):
    client_ids: list[uuid.UUID]
    organization_ids: list[uuid.UUID]


#: Потолок выдачи: поиск заявок по названию — фильтр, а не выгрузка справочника.
FIND_BUYERS_LIMIT = 300
_LIKE_SPECIAL = re.compile(r"([%_\\])")


def _like_pattern(text: str) -> str:
    """«%текст%» с экранированием спецсимволов LIKE (чтобы «100%» искалось как текст)."""
    return "%" + _LIKE_SPECIAL.sub(r"\\\1", text) + "%"


@router.post(
    "/orders/find-buyers",
    response_model=FindBuyersResponse,
    dependencies=[Depends(_require_internal)],
)
async def find_buyers(
    body: FindBuyersRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> FindBuyersResponse:
    """Кого называют так: организации и клиенты, чьё название/ФИО/ИНН/телефон
    содержит текст. order_service ограничивает ими поиск заявок «по названию».

    Отдаются только идентификаторы — order_service накладывает их ПОВЕРХ условия
    видимости роли, так что клиент не увидит чужие заявки, даже если его запрос
    совпал с чужой организацией.
    """
    text_q = body.q.strip()
    if not text_q:
        return FindBuyersResponse(client_ids=[], organization_ids=[])
    pattern = _like_pattern(text_q)

    org_conds = [
        Organization.company_name.ilike(pattern, escape="\\"),
        Organization.inn.ilike(pattern, escape="\\"),
    ]
    user_conds = [
        User.full_name.ilike(pattern, escape="\\"),
        ClientProfile.company_name.ilike(pattern, escape="\\"),
        ClientProfile.inn.ilike(pattern, escape="\\"),
    ]
    digits = normalize_phone(text_q)
    # Телефон ищем, только если в запросе есть хотя бы 4 цифры: иначе «12» в
    # названии улицы цепляло бы половину базы по любому номеру.
    if len(re.sub(r"\D", "", text_q)) >= 4:
        user_conds.append(normalized_phone_column(User.phone).like(f"%{digits}%"))

    org_res = await db.execute(
        select(Organization.id).where(or_(*org_conds)).limit(FIND_BUYERS_LIMIT)
    )
    # Только клиенты: на сотрудников (менеджер, оформивший перевозку) заявки записаны
    # технически, «заказчиком» они не являются — по их имени заявки не ищем.
    user_res = await db.execute(
        select(User.id)
        .outerjoin(ClientProfile, ClientProfile.user_id == User.id)
        .where(User.role == UserRole.CLIENT, or_(*user_conds))
        .limit(FIND_BUYERS_LIMIT)
    )
    return FindBuyersResponse(
        client_ids=list(user_res.scalars().all()),
        organization_ids=list(org_res.scalars().all()),
    )


class ContractTargetResponse(BaseModel):
    organization_id: uuid.UUID
    owner_client_id: uuid.UUID | None   # под кого оформлять/искать договор
    company_name: str
    billing_email: str | None
    member_ids: list[uuid.UUID]         # активные участники (для проверки доступа клиента)


@router.get(
    "/organizations/{org_id}/contract-target",
    response_model=ContractTargetResponse,
    dependencies=[Depends(_require_internal)],
)
async def get_contract_target(
    org_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ContractTargetResponse:
    """Кому принадлежит договор организации: владелец (OWNER, иначе любой активный
    участник), почта для отправки и список участников. Используется order_service
    для кнопки «Договор» на карточке юрлица (правки 2026-06-23)."""
    org_res = await db.execute(select(Organization).where(Organization.id == org_id))
    org = org_res.scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")

    mem_res = await db.execute(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.status == MemberStatus.ACTIVE,
            OrganizationMember.user_id.isnot(None),
        )
    )
    members = list(mem_res.scalars().all())
    owner = next((m for m in members if m.member_role == MemberRole.OWNER), None)
    owner_id = owner.user_id if owner else (members[0].user_id if members else None)

    return ContractTargetResponse(
        organization_id=org_id,
        owner_client_id=owner_id,
        company_name=org.company_name,
        billing_email=org.billing_email,
        member_ids=[m.user_id for m in members if m.user_id],
    )


class EmailTargetResponse(BaseModel):
    email: str | None


@router.get(
    "/users/{user_id}/email-target",
    response_model=EmailTargetResponse,
    dependencies=[Depends(_require_internal)],
)
async def get_user_email_target(
    user_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> EmailTargetResponse:
    """Return billing_email (from ClientProfile) or fallback to User.email.

    Used by notification_service to find the delivery address for email notifications.
    Returns {"email": null} if the user does not exist.
    """
    user_result = await db.execute(select(User).where(User.id == user_id))
    user = user_result.scalar_one_or_none()
    if not user:
        return EmailTargetResponse(email=None)

    profile_result = await db.execute(
        select(ClientProfile).where(ClientProfile.user_id == user_id)
    )
    profile = profile_result.scalar_one_or_none()
    if profile and profile.billing_email:
        return EmailTargetResponse(email=profile.billing_email)

    return EmailTargetResponse(email=user.email)


@router.get(
    "/users-by-role",
    response_model=list[uuid.UUID],
    dependencies=[Depends(_require_internal)],
)
async def get_users_by_role(
    roles: str,  # comma-separated, e.g. "manager,admin"
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[uuid.UUID]:
    """Return user IDs for all active users with the given roles (for notification fanout)."""
    role_list = [r.strip() for r in roles.split(",") if r.strip()]
    result = await db.execute(
        select(User.id).where(
            User.role.in_(role_list),
            User.is_active == True,  # noqa: E712
        )
    )
    return [row[0] for row in result.all()]


class LegalProfileResponse(BaseModel):
    """Полные реквизиты клиента-юрлица для договора (включая банк)."""
    name: str                       # company_name или full_name
    inn: str | None
    kpp: str | None
    ogrn: str | None
    okpo: str | None
    legal_address: str | None
    bank_name: str | None
    bik: str | None
    checking_account: str | None    # р/с
    correspondent_account: str | None  # к/с
    director_name: str | None
    phone: str | None
    email: str | None
    no_contract: bool = False  # order_service не формирует такой организации договор


def _contract_email(billing_email: str | None, user: User) -> str | None:
    """Почта покупателя для реквизитов договора.

    Почта для счетов, иначе почта самого клиента. Почту сотрудника не подставляем:
    договор организации без владельца оформляется на менеджера/админа, и его личный
    адрес печатался в реквизитах покупателя.
    """
    if billing_email:
        return billing_email
    return user.email if user.role == UserRole.CLIENT else None


@router.get(
    "/users/{user_id}/legal-profile",
    response_model=LegalProfileResponse,
    dependencies=[Depends(_require_internal)],
)
async def get_user_legal_profile(
    user_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    organization_id: uuid.UUID | None = Query(None),
) -> LegalProfileResponse:
    """Реквизиты юрлица для генерации договора.

    Если передан organization_id — реквизиты организации. Иначе legacy-режим:
    company-профиль клиента. 404 если юр-данных нет (нельзя сформировать договор).
    """
    user_result = await db.execute(select(User).where(User.id == user_id))
    user = user_result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if organization_id is not None:
        org = await _load_member_org(db, user_id, organization_id)
        if not org.inn:
            raise HTTPException(status_code=404, detail="Organization has no legal data")
        return LegalProfileResponse(
            name=org.company_name,
            inn=org.inn,
            kpp=org.kpp,
            ogrn=org.ogrn,
            okpo=org.okpo,
            legal_address=org.legal_address or org.delivery_address,
            bank_name=org.bank_name,
            bik=org.bik,
            checking_account=org.bank_account,
            correspondent_account=org.correspondent_account,
            director_name=org.director_name,
            phone=None,
            email=_contract_email(org.billing_email, user),
            no_contract=org.no_contract,
        )

    profile_result = await db.execute(
        select(ClientProfile).where(ClientProfile.user_id == user_id)
    )
    profile = profile_result.scalar_one_or_none()
    if not profile or profile.client_type.value != "company" or not profile.inn:
        raise HTTPException(status_code=404, detail="Client has no legal profile")

    return LegalProfileResponse(
        name=profile.company_name or user.full_name,
        inn=profile.inn,
        kpp=profile.kpp,
        ogrn=profile.ogrn,
        okpo=profile.okpo,
        legal_address=profile.legal_address or profile.delivery_address,
        bank_name=profile.bank_name,
        bik=profile.bik,
        checking_account=profile.bank_account,
        correspondent_account=profile.correspondent_account,
        director_name=profile.director_name,
        phone=None,
        email=_contract_email(profile.billing_email, user),
    )


class DriverProfileResponse(BaseModel):
    """ФИО + паспорт пользователя (водителя) для доверенности М-2."""
    full_name: str
    passport_series: str | None
    passport_number: str | None
    passport_issued_by: str | None
    passport_issued_at: str | None  # ISO-дата или null


@router.get(
    "/users/{user_id}/profile",
    response_model=DriverProfileResponse,
    dependencies=[Depends(_require_internal)],
)
async def get_user_profile(
    user_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> DriverProfileResponse:
    """ФИО и паспортные данные пользователя (для рендера доверенности)."""
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return DriverProfileResponse(
        full_name=user.full_name,
        passport_series=user.passport_series,
        passport_number=user.passport_number,
        passport_issued_by=user.passport_issued_by,
        passport_issued_at=user.passport_issued_at.isoformat() if user.passport_issued_at else None,
    )


class ContactResponse(BaseModel):
    """Лёгкая карточка пользователя для чата: имя, роль, телефон."""
    id: uuid.UUID
    full_name: str
    role: str
    phone: str | None
    # Блокировка мессенджера (правки 2026-06-11): chat_service запрещает
    # заблокированному клиенту писать и находиться по номеру.
    messenger_blocked: bool = False
    client_type: str | None = None  # "individual" | "company" | None (не клиент)


@router.get(
    "/users/by-phone",
    response_model=ContactResponse,
    dependencies=[Depends(_require_internal)],
)
async def get_user_by_phone(
    db: Annotated[AsyncSession, Depends(get_db)],
    phone: str = Query(..., min_length=4, max_length=32),
) -> ContactResponse:
    """Найти активного пользователя по номеру телефона (для «начать чат по номеру»).

    Сравнение по последним 10 цифрам — формат хранения телефона свободный
    (+7 999…, 8999…, с пробелами). 404 если не найден.
    """
    norm = normalize_phone(phone)
    if len(norm) < 10:
        raise HTTPException(status_code=404, detail="User not found")
    result = await db.execute(
        select(User).where(
            User.phone.isnot(None),
            normalized_phone_column(User.phone) == norm,
            User.is_active == True,  # noqa: E712
            User.is_archived == False,  # noqa: E712
        )
    )
    user = result.scalars().first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    profile_res = await db.execute(
        select(ClientProfile).where(ClientProfile.user_id == user.id)
    )
    profile = profile_res.scalar_one_or_none()
    return ContactResponse(
        id=user.id,
        full_name=user.full_name,
        role=user.role.value,
        phone=user.phone,
        messenger_blocked=bool(profile.messenger_blocked) if profile else False,
        client_type=profile.client_type.value if profile else None,
    )


@router.get(
    "/users/contacts",
    response_model=list[ContactResponse],
    dependencies=[Depends(_require_internal)],
)
async def get_contacts(
    db: Annotated[AsyncSession, Depends(get_db)],
    ids: str = Query(..., description="comma-separated user UUIDs"),
) -> list[ContactResponse]:
    """Батч-резолв id → {full_name, role, phone} для отображения участников чата."""
    id_list: list[uuid.UUID] = []
    for raw in ids.split(","):
        raw = raw.strip()
        if not raw:
            continue
        try:
            id_list.append(uuid.UUID(raw))
        except ValueError:
            continue
    if not id_list:
        return []
    result = await db.execute(select(User).where(User.id.in_(id_list)))
    users = list(result.scalars().all())
    profiles_res = await db.execute(
        select(ClientProfile).where(ClientProfile.user_id.in_([u.id for u in users]))
    )
    profiles = {p.user_id: p for p in profiles_res.scalars().all()}
    return [
        ContactResponse(
            id=u.id,
            full_name=u.full_name,
            role=u.role.value,
            phone=u.phone,
            messenger_blocked=bool(profiles[u.id].messenger_blocked) if u.id in profiles else False,
            client_type=profiles[u.id].client_type.value if u.id in profiles else None,
        )
        for u in users
    ]


@router.get(
    "/users/admin-recipients",
    response_model=list[str],
    dependencies=[Depends(_require_internal)],
)
async def get_admin_recipients(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[str]:
    """Email-ы всех активных admin+manager — для рассылки уведомлений о договоре."""
    result = await db.execute(
        select(User.email).where(
            User.role.in_(["admin", "manager"]),
            User.is_active == True,  # noqa: E712
            User.email.isnot(None),
        )
    )
    return [row[0] for row in result.all() if row[0]]
