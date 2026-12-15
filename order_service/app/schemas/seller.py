import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.legal_entity import LegalEntityCreate

ContractStyle = Literal["seq_slash_month", "seq_dash_year"]


class SellerBrief(BaseModel):
    """Краткие данные продавца — вложенный объект в заявке/договоре."""
    id: uuid.UUID
    code: str
    title: str

    model_config = {"from_attributes": True}


class SellerOut(BaseModel):
    id: uuid.UUID
    code: str
    title: str
    is_default: bool
    is_active: bool
    contract_number_style: str
    created_at: datetime

    model_config = {"from_attributes": True}


class SellerCreate(BaseModel):
    """Новый продавец + первая версия его реквизитов."""
    code: str = Field(..., min_length=2, max_length=12, description="Латиница/цифры/_, напр. 'SZTK'")
    title: str = Field(..., min_length=1, max_length=255, description="Как показывать в списках")
    contract_number_style: ContractStyle = "seq_dash_year"
    is_default: bool = Field(False, description="Сразу сделать основной (новые заявки — от неё)")
    # Часть документов уже выставили вручную — с каких номеров продолжить (15.12.2026)
    next_invoice: int | None = Field(None, ge=1, le=999_999)
    next_contract: int | None = Field(None, ge=1, le=999_999)
    legal_entity: LegalEntityCreate


class SellerUpdate(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=255)
    is_active: bool | None = None
    contract_number_style: ContractStyle | None = None
    is_default: bool | None = None


class NumberingOut(BaseModel):
    """Какие номера получат следующий счёт и следующий договор организации."""
    next_invoice: int
    next_invoice_label: str      # «004»
    next_contract: int
    next_contract_label: str     # «003-26»
    invoices_restart_yearly: bool


class NumberingUpdate(BaseModel):
    next_invoice: int | None = Field(None, ge=1, le=999_999)
    next_contract: int | None = Field(None, ge=1, le=999_999)


class AttachOrganizationsRequest(BaseModel):
    organization_ids: list[uuid.UUID] = Field(..., min_length=1, max_length=200)


class AttachResult(BaseModel):
    organization_id: uuid.UUID
    # created — договор создан; exists — активный договор с этим продавцом уже был;
    # error — не удалось (см. detail), остальные организации обработаны независимо.
    status: Literal["created", "exists", "error"]
    contract_id: uuid.UUID | None = None
    contract_number: str | None = None
    detail: str | None = None


class AttachOrganizationsResponse(BaseModel):
    seller_id: uuid.UUID
    results: list[AttachResult]


class SellerOrganizationRow(BaseModel):
    """Организация клиента, прикреплённая к продавцу (есть активный договор)."""
    organization_id: uuid.UUID
    organization_name: str | None
    contract_id: uuid.UUID
    contract_number: str
    signed_at: str | None = None
