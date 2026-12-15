"""Запрос доставленных заявок водителя за период — для отчёта delivery_service.

Дата доставки определяется по записи в истории статусов (OrderStatusLog),
где to_status == DELIVERED. Это фактический момент подтверждения доставки,
а не плановая дата заявки.
"""
import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.order import Order, OrderKind, OrderStatus
from app.models.order_status_log import OrderStatusLog
from app.schemas.driver_report import DriverOrderInfo
from app.services.ttn_number import TtnKind


async def list_driver_delivered_orders(
    db: AsyncSession,
    *,
    driver_id: uuid.UUID,
    date_from: datetime,
    date_to: datetime,
    kind: OrderKind | None = None,
    ttn_kind: TtnKind | None = None,
) -> list[DriverOrderInfo]:
    log = OrderStatusLog
    stmt = (
        select(
            Order,
            log.created_at.label("delivered_at"),
            log.comment.label("delivery_comment"),
        )
        .join(log, log.order_id == Order.id)
        .where(
            Order.driver_id == driver_id,
            Order.status == OrderStatus.DELIVERED,
            log.to_status == OrderStatus.DELIVERED,
            log.created_at >= date_from,
            log.created_at <= date_to,
            *([Order.order_kind == kind] if kind else []),
            *([Order.ttn_kind == ttn_kind.value] if ttn_kind else []),
        )
        .order_by(log.created_at.desc())
    )
    rows = (await db.execute(stmt)).all()

    # Дедупликация: если заявку помечали «Доставлена» несколько раз (откат
    # статуса и повторная отметка), в истории будет несколько записей и заявка
    # попадала в отчёт дважды — вместе с её литражом в итогах. Сортировка выше
    # по created_at DESC, поэтому первым идёт самый свежий факт доставки.
    seen: set[uuid.UUID] = set()
    unique_rows = []
    for order, delivered_at, delivery_comment in rows:
        if order.id in seen:
            continue
        seen.add(order.id)
        unique_rows.append((order, delivered_at, delivery_comment))

    return [
        DriverOrderInfo(
            order_id=order.id,
            order_number=order.order_number,
            order_kind=getattr(order.order_kind, "value", str(order.order_kind or "")),
            ttn_number=order.ttn_number,
            ttn_kind=order.ttn_kind,
            seller_title=order.seller.title if order.seller else None,
            fuel_type=order.fuel_type,
            volume_delivered=(
                float(order.volume_delivered) if order.volume_delivered is not None else None
            ),
            delivery_address=order.delivery_address,
            client_id=order.client_id,
            delivered_at=delivered_at,
            comment=delivery_comment,
        )
        for order, delivered_at, delivery_comment in unique_rows
    ]
