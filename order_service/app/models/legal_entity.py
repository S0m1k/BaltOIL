import uuid
from datetime import datetime
from sqlalchemy import String, Text, DateTime, Boolean, Integer, ForeignKey, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from app.database import Base


class LegalEntity(Base):
    """Реквизиты юридического лица (продавца).

    Хранится с историей: при изменении реквизитов старая запись получает
    effective_to, создаётся новая. Документы снимают снимок реквизитов
    на момент генерации (JSONB в Document.seller_snapshot).
    """
    __tablename__ = "legal_entities"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )

    # Чьи это реквизиты (наша организация-продавец). Версии одного продавца
    # образуют свою цепочку: активная = effective_to IS NULL в рамках seller_id.
    seller_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sellers.id"), nullable=False, index=True
    )

    # Юридическое лицо
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    short_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    inn: Mapped[str] = mapped_column(String(12), nullable=False)
    kpp: Mapped[str | None] = mapped_column(String(9), nullable=True)
    ogrn: Mapped[str | None] = mapped_column(String(15), nullable=True)
    okpo: Mapped[str | None] = mapped_column(String(10), nullable=True)

    # Банковские реквизиты
    bank_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    bik: Mapped[str | None] = mapped_column(String(9), nullable=True)
    checking_account: Mapped[str | None] = mapped_column(String(20), nullable=True)   # р/с
    correspondent_account: Mapped[str | None] = mapped_column(String(20), nullable=True)  # к/с

    # Адреса
    legal_address: Mapped[str | None] = mapped_column(Text, nullable=True)
    actual_address: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Контакты
    phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Подписант (для документов)
    director_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    director_title: Mapped[str | None] = mapped_column(String(100), nullable=True, default="Директор")

    # Ставка НДС, % (по умолчанию 22 — образец заказчика). Используется в счёте/УПД.
    vat_rate: Mapped[int] = mapped_column(Integer, nullable=False, default=22)

    # Кто создал эту версию (UUID пользователя из auth_service)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)

    # История: активная запись имеет effective_to=NULL
    effective_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    effective_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
