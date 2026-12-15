import uuid
import enum
from datetime import datetime
from sqlalchemy import String, Text, DateTime, Integer, SmallInteger, Enum as SAEnum, func, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base


class DocumentType(str, enum.Enum):
    INVOICE_PRELIMINARY = "invoice_preliminary"  # Предварительный счёт (prepaid, при создании)
    INVOICE_FINAL = "invoice_final"              # Финальный счёт (по факту доставки)
    INVOICE = "invoice"                          # Legacy — оставлен для совместимости
    UPD = "upd"                                  # УПД (универсальный передаточный документ)
    TTN = "ttn"                                  # ТТН (товарно-транспортная накладная)
    CONTRACT = "contract"                        # Договор поставки (хранится в отдельной таблице contracts)
    POA = "poa"                                  # Доверенность на получение ТМЦ (форма М-2)


class DocumentStatus(str, enum.Enum):
    DRAFT = "draft"         # Черновик (генерируется)
    READY = "ready"         # Готов (PDF создан)
    SENT = "sent"           # Отправлен клиенту через чат
    CANCELLED = "cancelled" # Аннулирован


class Document(Base):
    """Документ (счёт, УПД, ТТН), привязанный к заявке.

    seller_snapshot и buyer_snapshot содержат снимок реквизитов на момент
    генерации — так документ остаётся корректным даже если реквизиты изменились.
    """
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True
    )

    doc_type: Mapped[DocumentType] = mapped_column(
        SAEnum(DocumentType, values_callable=lambda x: [e.value for e in x], name="documenttype"),
        nullable=False,
    )
    # Продавец, чьей нумерацией выпущен документ. Номер уникален в пределах
    # продавца и года ряда (uq_documents_seller_year_doc_number), а не глобально.
    seller_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sellers.id"), nullable=False, index=True
    )
    doc_number: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    # Год ряда счетов, если нумерация начинается заново каждый год (15.12.2026,
    # Ирина — новая организация); 0 — ряд без сброса. См. seller_numbering.
    numbering_year: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=0, server_default="0"
    )
    # Ручное имя документа (правки 2026-08-24): админ/менеджер может переименовать
    # счёт — это имя перекрывает авто-«{номер} {КраткоеИмяОрг}» везде (файл, чат,
    # письмо, списки). NULL — используется авто-имя. Официальный номер не меняется.
    display_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    status: Mapped[DocumentStatus] = mapped_column(
        SAEnum(DocumentStatus, values_callable=lambda x: [e.value for e in x], name="documentstatus"),
        nullable=False, default=DocumentStatus.DRAFT,
    )

    # Снимки реквизитов на момент генерации
    seller_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    buyer_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)

    # Данные документа
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    total_amount: Mapped[float | None] = mapped_column(nullable=True)
    volume: Mapped[float | None] = mapped_column(nullable=True)  # литры

    # Файл PDF (путь или S3 ключ)
    file_path: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Кто создал
    created_by_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    order: Mapped["Order"] = relationship("Order", back_populates="documents")

    __table_args__ = (
        UniqueConstraint(
            "seller_id", "numbering_year", "doc_number", name="uq_documents_seller_year_doc_number"
        ),
    )


class DocNumberCounter(Base):
    """Атомарный счётчик номеров документов по (префикс, год).

    Ключ = "INV-2026" / "TTN-2026" / "UPD-2026" / "POA-2026". last_seq инкрементится
    через INSERT ... ON CONFLICT DO UPDATE (как OrderYearCounter / ContractMonthCounter)
    — без гонок, в отличие от прежнего COUNT(*)+1 (давал коллизии doc_number под нагрузкой).
    """
    __tablename__ = "doc_number_counters"

    prefix_key: Mapped[str] = mapped_column(String(40), primary_key=True)  # "INV" / "TTN-2026" / "{код}:INV-2026"
    last_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
