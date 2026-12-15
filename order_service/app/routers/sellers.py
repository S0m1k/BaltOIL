"""Продавцы — наши организации (08.12.2026, Ирина: вторая организация).

* GET    /sellers                          — список (staff: активные; admin: все)
* POST   /sellers                          — создать продавца + первую версию реквизитов (admin)
* PATCH  /sellers/{id}                     — название/активность/стиль номера/по умолчанию (admin)
* GET    /sellers/{id}/numbering           — следующие номера счёта и договора (admin)
* PUT    /sellers/{id}/numbering           — с каких номеров продолжать (admin)
* GET    /sellers/{id}/requisites          — реквизиты файлом Word (staff)
* GET    /sellers/{id}/organizations       — организации клиентов с активным договором этого продавца
* POST   /sellers/{id}/attach-organizations — прикрепить уже заведённые организации клиентов
                                              (создать договор с продавцом, реквизиты — из auth)

Реквизиты продавца, подпись и печать — существующие /admin/legal-entity?seller_id=...
"""
import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import CurrentUser, require_roles
from app.core.exceptions import ForbiddenError, NotFoundError, ValidationError
from app.database import get_db
from app.routers.contracts import (
    _fetch_buyer_names, _fetch_contract_target, requisites_response,
)
from app.schemas.seller import (
    AttachOrganizationsRequest, AttachOrganizationsResponse, AttachResult,
    NumberingOut, NumberingUpdate,
    SellerCreate, SellerOrganizationRow, SellerOut, SellerUpdate,
)
from app.services import contract_service, legal_entity_service, seller_service

log = logging.getLogger(__name__)

ATTACH_BATCH_LIMIT = 30

router = APIRouter(prefix="/sellers", tags=["sellers"])

AdminOnly = Annotated[object, Depends(require_roles("admin"))]
Staff = Annotated[object, Depends(require_roles("admin", "manager"))]


@router.get("", response_model=list[SellerOut])
async def list_sellers(actor: CurrentUser, _: Staff, db: AsyncSession = Depends(get_db)):
    """Продавцы: менеджеру — активные (для выбора в заявке), админу — все."""
    return await seller_service.list_sellers(db, actor)


@router.post("", response_model=SellerOut, status_code=201)
async def create_seller(
    data: SellerCreate, actor: CurrentUser, _: AdminOnly, db: AsyncSession = Depends(get_db)
):
    """Создать продавца вместе с первой версией его реквизитов (одна транзакция)."""
    seller = await seller_service.create_seller(
        db, code=data.code, title=data.title,
        contract_number_style=data.contract_number_style, actor=actor,
    )
    await legal_entity_service.create_version(db, data.legal_entity, actor, seller.id)
    await seller_service.set_numbering(
        db, seller.id, actor,
        next_invoice=data.next_invoice, next_contract=data.next_contract,
    )
    if data.is_default:
        # 13.12.2026, Ирина: «по умолчанию новая организация» — той же транзакцией
        await seller_service.update_seller(
            db, seller.id, fields={"is_default": True}, actor=actor
        )
    await db.commit()
    await db.refresh(seller)
    return seller


@router.patch("/{seller_id}", response_model=SellerOut)
async def update_seller(
    seller_id: uuid.UUID,
    data: SellerUpdate,
    actor: CurrentUser,
    _: AdminOnly,
    db: AsyncSession = Depends(get_db),
):
    seller = await seller_service.update_seller(
        db, seller_id, fields=data.model_dump(exclude_unset=True), actor=actor
    )
    await db.commit()
    await db.refresh(seller)
    return seller


@router.get("/{seller_id}/numbering", response_model=NumberingOut)
async def get_numbering(
    seller_id: uuid.UUID, _: AdminOnly, db: AsyncSession = Depends(get_db)
):
    return await seller_service.get_numbering(db, seller_id)


@router.put("/{seller_id}/numbering", response_model=NumberingOut)
async def set_numbering(
    seller_id: uuid.UUID, data: NumberingUpdate, actor: CurrentUser, _: AdminOnly,
    db: AsyncSession = Depends(get_db),
):
    await seller_service.set_numbering(
        db, seller_id, actor, next_invoice=data.next_invoice, next_contract=data.next_contract,
    )
    await db.commit()
    return await seller_service.get_numbering(db, seller_id)


@router.get("/{seller_id}/requisites")
async def download_seller_requisites(
    seller_id: uuid.UUID, _: Staff, db: AsyncSession = Depends(get_db)
):
    """Реквизиты нашей организации файлом Word — чтобы отправить клиенту."""
    await seller_service.require(db, seller_id)
    party = await legal_entity_service.get_seller_snapshot(db, seller_id)
    if not party:
        raise NotFoundError("Реквизиты организации не заполнены")
    return requisites_response(party)


@router.get("/{seller_id}/organizations", response_model=list[SellerOrganizationRow])
async def list_seller_organizations(
    seller_id: uuid.UUID, actor: CurrentUser, _: Staff, db: AsyncSession = Depends(get_db)
):
    """Организации клиентов, прикреплённые к продавцу (есть активный договор с ним)."""
    await seller_service.require(db, seller_id)
    contracts = await contract_service.list_seller_org_contracts(db, seller_id)
    names = await _fetch_buyer_names([
        {"client_id": str(c.client_id), "organization_id": str(c.organization_id)}
        for c in contracts
    ])
    return [
        SellerOrganizationRow(
            organization_id=c.organization_id,
            organization_name=names.get(f"{c.client_id}|{c.organization_id}"),
            contract_id=c.id,
            contract_number=c.contract_number,
            signed_at=c.signed_at.isoformat() if c.signed_at else None,
        )
        for c in contracts
    ]


async def _attach_one(
    db: AsyncSession, actor, seller_id: uuid.UUID, org_id: uuid.UUID
) -> AttachResult:
    existing = await contract_service.get_active_contract_by_org(db, org_id, seller_id)
    if existing is not None:
        return AttachResult(
            organization_id=org_id, status="exists",
            contract_id=existing.id, contract_number=existing.contract_number,
        )
    target = await _fetch_contract_target(org_id)
    # «Ничейная» организация — договор оформляем на сотрудника (как в get_org_contract):
    # дальше договор ищется по organization_id, привязка к клиенту не важна.
    owner = target.get("owner_client_id") or str(actor.id)
    contract = await contract_service.create_contract(
        db, uuid.UUID(owner), actor, org_id, seller_id=seller_id, notify=False
    )
    return AttachResult(
        organization_id=org_id, status="created",
        contract_id=contract.id, contract_number=contract.contract_number,
    )


@router.post("/{seller_id}/attach-organizations", response_model=AttachOrganizationsResponse)
async def attach_organizations(
    seller_id: uuid.UUID,
    data: AttachOrganizationsRequest,
    actor: CurrentUser,
    _: Staff,
    db: AsyncSession = Depends(get_db),
):
    """Прикрепить организации клиентов к продавцу: договор с ним на каждую.

    Реквизиты (ИНН, БИК...) подтягиваются из auth_service — вводить заново не
    нужно. Частичный успех: ошибка по одной организации (нет ИНН, auth
    недоступен) не валит остальные; каждая — в своей транзакции (коммит после каждой), максимум 30 организаций за запрос, результат по
    каждой: created / exists / error. Ответ всегда 200 (кроме 404/422 на самого
    продавца: не найден / отключён).
    """
    if actor.role not in ("admin", "manager"):
        raise ForbiddenError()
    await seller_service.require_active(db, seller_id)

    org_ids = list(dict.fromkeys(data.organization_ids))
    if len(org_ids) > ATTACH_BATCH_LIMIT:
        raise ValidationError(f"Не более {ATTACH_BATCH_LIMIT} организаций за раз — отправляйте частями")

    # Каждая организация — своя транзакция (11.12.2026): коммит после успешной,
    # откат только её при ошибке; блокировки счётчика договоров не живут всю пачку.
    results: list[AttachResult] = []
    for org_id in org_ids:
        try:
            result = await _attach_one(db, actor, seller_id, org_id)
            await db.commit()
            results.append(result)
        except Exception as exc:  # noqa: BLE001 — частичный успех по контракту
            await db.rollback()
            detail = getattr(exc, "detail", None) or str(exc) or exc.__class__.__name__
            log.warning("attach org %s to seller %s failed: %s", org_id, seller_id, detail)
            results.append(AttachResult(organization_id=org_id, status="error", detail=str(detail)))
    return AttachOrganizationsResponse(seller_id=seller_id, results=results)
