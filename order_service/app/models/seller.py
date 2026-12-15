import uuid
from datetime import datetime
from sqlalchemy import Boolean, DateTime, Index, String, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from app.database import Base

#: Стиль номера договора: «058/06» (порядковый/месяц подписания, сквозная
#: нумерация) — как у основного продавца.
CONTRACT_STYLE_SEQ_SLASH_MONTH = "seq_slash_month"
#: Стиль «005-26» (порядковый-год, счётчик обнуляется каждый год).
CONTRACT_STYLE_SEQ_DASH_YEAR = "seq_dash_year"
CONTRACT_NUMBER_STYLES = (CONTRACT_STYLE_SEQ_SLASH_MONTH, CONTRACT_STYLE_SEQ_DASH_YEAR)

#: Код исторического продавца (ООО «Лидер Диз»). За ним закреплены прежние ключи
#: счётчиков ("INV", "GLOBAL", "TTN-2026", "ttn-2026"...) — номера не сдвигаются.
LEGACY_SELLER_CODE = "LIDER"


class Seller(Base):
    """Продавец — НАША организация (идентичность для нумерации и документов).

    Реквизиты (ИНН, банк, подписант...) живут в legal_entities и версионируются
    в рамках seller_id; здесь — только то, что не меняется при смене реквизитов:
    код, название для выбора в UI, стиль нумерации договоров, флаги.
    Не путать с «организацией» клиента (Organization в auth_service) — это покупатель.
    """
    __tablename__ = "sellers"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    # Короткий латинский ключ ("LIDER"); входит в ключи счётчиков нумерации.
    code: Mapped[str] = mapped_column(String(12), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    is_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    contract_number_style: Mapped[str] = mapped_column(
        String(24), nullable=False, default=CONTRACT_STYLE_SEQ_SLASH_MONTH,
        server_default=CONTRACT_STYLE_SEQ_SLASH_MONTH,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    __table_args__ = (
        # Ровно один продавец по умолчанию.
        Index(
            "uq_sellers_single_default", "is_default",
            unique=True, postgresql_where=text("is_default"),
        ),
    )
