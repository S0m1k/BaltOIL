import uuid
from datetime import datetime
from enum import Enum

from pydantic import BaseModel


class OrderKindFilter(str, Enum):
    """Вид заявки — дублирует order_service OrderKind: межсервисного импорта нет,
    а FastAPI нужен enum, чтобы отбить неизвестное значение 422-й, а не запросом в БД."""

    INDIVIDUAL = "individual"
    COMPANY    = "company"
    TTN_L      = "ttn_l"


class TtnKindFilter(str, Enum):
    """Тип ТТН (CRM-42) — дублирует order_service TtnKind по той же причине,
    что и OrderKindFilter: межсервисного импорта нет."""

    COMPANY    = "company"      # Ю
    INDIVIDUAL = "individual"   # Ф
    SPECIAL    = "special"      # Л — внутренние заявки (order_kind=ttn_l)


class DriverOrderItem(BaseModel):
    """Доставленная заявка в отчёте водителя."""

    order_id: uuid.UUID
    order_number: str
    order_kind: str = ""     # individual|company|ttn_l — секции отчёта
    ttn_number: str | None = None
    ttn_kind: str | None = None   # company (Ю) | individual (Ф) | special (Л)
    seller_title: str | None = None   # кто отгружал (наша организация), 13.12.2026
    fuel_type: str
    volume_delivered: float | None
    delivery_address: str
    client_id: uuid.UUID
    delivered_at: datetime
    comment: str | None = None


class DriverReportResponse(BaseModel):
    driver_id: uuid.UUID
    period_from: datetime
    period_to: datetime

    total_orders: int
    total_volume_delivered: float

    orders: list[DriverOrderItem]
