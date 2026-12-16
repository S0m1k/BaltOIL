"""Внутренние эндпоинты order_service — только для межсервисных запросов."""
import hmac
import logging
import uuid
from datetime import datetime
from typing import Annotated
from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.order import Order, OrderKind
from app.models.seller import Seller
from app.config import get_settings
from app.schemas.fuel_type import FuelTypeInfo
from app.schemas.driver_report import DriverOrderInfo
from app.services import fuel_type_service
from app.services import driver_report_query
from app.services.ttn_number import TtnKind

log = logging.getLogger(__name__)

router = APIRouter(prefix="/internal", tags=["internal"])


def _verify_internal_secret(
    x_internal_secret: Annotated[str | None, Header()] = None,
) -> None:
    """Проверяет X-Internal-Secret. 401 если заголовок отсутствует, 403 если не совпадает."""
    _settings = get_settings()
    if x_internal_secret is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="X-Internal-Secret header is required",
        )
    if not hmac.compare_digest(
        x_internal_secret.encode(), _settings.internal_api_secret.encode()
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid internal secret",
        )


InternalDep = Annotated[None, Depends(_verify_internal_secret)]


@router.get(
    "/fuel-types",
    response_model=list[FuelTypeInfo],
    summary="Каталог топлива для delivery_service",
)
async def internal_list_fuel_types(
    _: InternalDep,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Весь каталог, включая скрытые виды (is_active=false).

    Потребляется delivery_service: названия скрытых видов нужны журналу склада,
    отчётам и рейсам по уже открытым заявкам.
    """
    entries = await fuel_type_service.list_all(db)
    return entries


@router.get(
    "/driver-orders",
    response_model=list[DriverOrderInfo],
    summary="Доставленные водителем заявки за период для отчёта delivery_service",
)
async def internal_driver_delivered_orders(
    _: InternalDep,
    db: Annotated[AsyncSession, Depends(get_db)],
    driver_id: uuid.UUID = Query(..., description="UUID водителя"),
    date_from: datetime = Query(..., description="Начало периода (ISO 8601)"),
    date_to: datetime = Query(..., description="Конец периода (ISO 8601)"),
    kind: OrderKind | None = Query(None, description="Вид заявки: individual|company|ttn_l"),
    ttn_kind: TtnKind | None = Query(
        None, description="Тип ТТН: company (Ю) | individual (Ф) | special (Л)"
    ),
):
    """Заявки со статусом «Доставлена», подтверждённые этим водителем в периоде.

    Период фильтруется по дате перехода в DELIVERED (история статусов).
    Авторизацию актора выполняет delivery_service до вызова этого эндпоинта.
    """
    return await driver_report_query.list_driver_delivered_orders(
        db, driver_id=driver_id, date_from=date_from, date_to=date_to,
        kind=kind, ttn_kind=ttn_kind,
    )


# ── Номера ТТН батчем (складской отчёт delivery_service) ──────────────────────

MAX_TTN_LOOKUP = 10_000


class TtnLookupRequest(BaseModel):
    order_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_TTN_LOOKUP)


class TtnLookupItem(BaseModel):
    order_id: uuid.UUID
    ttn_number: str | None = None
    seller_title: str | None = None  # кто отгружал: номера ТТН у организаций совпадают


@router.post(
    "/orders/ttn-numbers",
    response_model=list[TtnLookupItem],
    summary="Номера ТТН по списку заявок (батч, для складского отчёта)",
)
async def internal_ttn_numbers(
    _: InternalDep,
    payload: TtnLookupRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Один запрос на весь отчёт — вместо N обращений по каждой операции."""
    if not payload.order_ids:
        return []
    stmt = (
        select(Order.id, Order.ttn_number, Seller.title)
        .join(Seller, Seller.id == Order.seller_id)
        .where(Order.id.in_(payload.order_ids))
    )
    rows = (await db.execute(stmt)).all()
    return [
        TtnLookupItem(order_id=oid, ttn_number=ttn, seller_title=title)
        for oid, ttn, title in rows
    ]
