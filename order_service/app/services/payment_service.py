"""
Сервис управления платежами и формирования счетов.
Тестовые реквизиты СЗТК используются до получения боевых.
"""
import html as _html
import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_, func

log = logging.getLogger(__name__)

from app.models.order import Order, OrderStatus, OrderKind, PaymentType
from app.models.order_status_log import OrderStatusLog
from app.services import order_audit
from app.models.payment import Payment, PaymentStatus, PaymentKind, PaymentMethod
from app.models.legal_entity import LegalEntity
from app.core.dependencies import TokenUser
from app.core.exceptions import NotFoundError, ForbiddenError, ValidationError

ROLE_ADMIN = "admin"
ROLE_MANAGER = "manager"
ROLE_DRIVER = "driver"

# Кредитные типы оплаты: топливо отгружается до поступления денег
# (в долг, товарный кредит, постоплата) — правки 2026-09-02.
_CREDIT_PAYMENT_TYPES = frozenset({
    PaymentType.DEBT,
    PaymentType.TRADE_CREDIT,
    PaymentType.POSTPAID,
})


async def get_seller_snapshot(db: AsyncSession, seller_id=None) -> dict:
    """Загрузить реквизиты продавца из БД для подстановки в документы и счета.

    seller_id — продавец заявки (08.12.2026); None — продавец по умолчанию.
    """
    from sqlalchemy import select as _select
    from app.services import seller_service
    if seller_id is None:
        seller_id = await seller_service.get_default_id(db)
    result = await db.execute(
        _select(LegalEntity)
        .where(
            LegalEntity.seller_id == seller_id,
            LegalEntity.effective_to.is_(None),
            LegalEntity.is_active.is_(True),
        )
        .order_by(LegalEntity.effective_from.desc())
        .limit(1)
    )
    entity = result.scalar_one_or_none()
    if entity is None:
        raise ValidationError(
            "Реквизиты продавца не заполнены. "
            "Администратор должен добавить юридическое лицо через /api/v1/admin/legal-entity"
        )
    return {
        "name":    entity.name,
        "inn":     entity.inn or "—",
        "kpp":     entity.kpp or "—",
        "ogrn":    entity.ogrn or "—",
        "okpo":    entity.okpo or "—",
        "address": entity.legal_address or entity.actual_address or "—",
        "phone":   entity.phone or "—",
        "email":   entity.email or "—",
        "bank":    entity.bank_name or "—",
        "rs":      entity.checking_account or "—",
        "ks":      entity.correspondent_account or "—",
        "bik":     entity.bik or "—",
        "director_name":  entity.director_name or "—",
        "director_title": entity.director_title or "Директор",
    }

# ── Payment status computation ────────────────────────────────────────────────

def compute_payment_status(
    paid_total: Decimal,
    expected_amount: Decimal | None,
    final_amount: Decimal | None,
) -> str:
    """Вычислить payment_status заявки по сумме оплаченных платежей.

    Приоритет цели: final_amount (факт) > expected_amount (план).
    Если цель не задана — факт наличия хоть какой-то оплаты даёт 'paid'.

    Returns: 'unpaid' | 'partially_paid' | 'paid' | 'overpaid'
    """
    target = final_amount if final_amount is not None else expected_amount

    if paid_total <= Decimal(0):
        return "unpaid"

    if target is None:
        # Нет плановой суммы — любая оплата закрывает долг
        return "paid"

    if paid_total < target:
        return "partially_paid"
    if paid_total > target:
        return "overpaid"
    return "paid"


async def get_paid_total(db: AsyncSession, order_id: uuid.UUID) -> Decimal:
    """Сумма PAID-платежей по одной заявке."""
    result = await db.execute(
        select(func.coalesce(func.sum(Payment.amount), 0)).where(
            Payment.order_id == order_id,
            Payment.status == PaymentStatus.PAID,
        )
    )
    return Decimal(str(result.scalar() or 0))


async def get_paid_totals_map(
    db: AsyncSession, order_ids: list[uuid.UUID]
) -> dict[uuid.UUID, Decimal]:
    """Bulk-вариант get_paid_total: одним запросом для списка заявок."""
    if not order_ids:
        return {}
    result = await db.execute(
        select(Payment.order_id, func.coalesce(func.sum(Payment.amount), 0))
        .where(
            Payment.order_id.in_(order_ids),
            Payment.status == PaymentStatus.PAID,
        )
        .group_by(Payment.order_id)
    )
    return {oid: Decimal(str(total)) for oid, total in result.all()}


def _attach_one(order: Order, paid_total: Decimal) -> None:
    """Прикрепить paid_total/debt_amount/pricing_warning к ORM-объекту заявки."""
    target = order.final_amount if order.final_amount is not None else order.expected_amount
    paid_f = float(paid_total)
    if target is None:
        debt = 0.0
        warning = True
    else:
        target_f = float(target)
        debt = max(target_f - paid_f, 0.0)
        warning = False
    # Динамически кладём в инстанс — Pydantic from_attributes подхватит
    order.paid_total = paid_f
    order.debt_amount = debt
    order.pricing_warning = warning
    order.shipment_allowed = compute_shipment_allowed(order, paid_f)


def compute_shipment_allowed(order: Order, paid_total: float) -> bool:
    """«Отгрузка разрешена» / «ждём оплату» (правки 2026-07-25).

    Приоритет: ручное перекрытие админа (shipment_override), затем автоматика:
    «в долг» — разрешена; оплата при получении (физики) — разрешена;
    предоплата — разрешена только когда заявка фактически оплачена.

    Кредитные типы оплаты (правки 2026-09-02): смысл «в долг»/«отсрочка» в том,
    что топливо едет ДО денег — держать такую заявку в «ждём оплату» бессмысленно,
    флаг allow_delivery_unpaid для них не требуется.
    """
    if order.shipment_override == "allow":
        return True
    if order.shipment_override == "hold":
        return False
    if order.allow_delivery_unpaid:
        return True
    if order.payment_type in _CREDIT_PAYMENT_TYPES:
        return True
    if order.payment_type == PaymentType.ON_DELIVERY:
        return True
    if order.payment_status in ("paid", "overpaid"):
        return True
    # Частичная оплата: разрешаем, если долга фактически нет (цена снижена и т.п.)
    target = order.final_amount if order.final_amount is not None else order.expected_amount
    if target is not None and paid_total >= float(target):
        return True
    return False


async def attach_payment_totals(db: AsyncSession, orders: list[Order]) -> None:
    """Прикрепить paid_total/debt_amount/pricing_warning ко всем заявкам списка."""
    if not orders:
        return
    totals = await get_paid_totals_map(db, [o.id for o in orders])
    for o in orders:
        _attach_one(o, totals.get(o.id, Decimal(0)))


async def attach_payment_totals_one(db: AsyncSession, order: Order) -> None:
    """Прикрепить к одной заявке."""
    paid = await get_paid_total(db, order.id)
    _attach_one(order, paid)


async def cancel_payment(
    db: AsyncSession,
    payment_id: uuid.UUID,
    actor: TokenUser,
    reason: str | None = None,
) -> Payment:
    """Отменить платёж (правки 2026-08-12): заявку разделили/оплата зафиксирована
    ошибочно — платёж помечается CANCELLED, payment_status заявки пересчитывается
    (оплачено → не оплачено/частично). Только менеджер/админ; след — в notes
    платежа и в истории статусов заявки.
    """
    if actor.role not in ("manager", "admin"):
        raise ForbiddenError("Отменить платёж может только менеджер или администратор")

    payment = await db.get(Payment, payment_id)
    if payment is None:
        raise NotFoundError("Платёж не найден")
    if payment.status == PaymentStatus.CANCELLED:
        return payment  # идемпотентно

    order = await db.get(Order, payment.order_id)
    if order is None:
        raise NotFoundError("Заявка платежа не найдена")

    payment.status = PaymentStatus.CANCELLED
    mark = f"отменён ({actor.role}) {datetime.now(timezone.utc).strftime('%d.%m.%Y %H:%M')}"
    if reason:
        mark += f": {reason}"
    payment.notes = f"{payment.notes} | {mark}" if payment.notes else mark

    new_status = await recompute_and_save(db, order)
    db.add(OrderStatusLog(
        order_id=order.id,
        from_status=order.status,
        to_status=order.status,
        changed_by_id=actor.id,
        changed_by_role=actor.role,
        comment=f"платёж {float(payment.amount):.2f} ₽ отменён, оплата: {new_status}",
    ))
    # CRM-44: отмена оплаты в журнале действий заявки
    order_audit.record(
        db, order.id, actor, order_audit.ACTION_PAYMENT_CANCELLED,
        old_value=payment.amount,
    )
    await db.commit()
    await db.refresh(payment)
    return payment


async def recompute_and_save(db: AsyncSession, order: Order) -> str:
    """Пересчитать payment_status по фактически оплаченным платежам и записать в order.

    Не делает commit — вызывающий код обязан его выполнить (или flush).
    """
    result = await db.execute(
        select(func.coalesce(func.sum(Payment.amount), 0)).where(
            Payment.order_id == order.id,
            Payment.status == PaymentStatus.PAID,
        )
    )
    paid_total = Decimal(str(result.scalar() or 0))

    expected = Decimal(str(order.expected_amount)) if order.expected_amount is not None else None
    final = Decimal(str(order.final_amount)) if order.final_amount is not None else None

    status = compute_payment_status(paid_total, expected, final)
    order.payment_status = status
    # Ручной «ждём оплату» снимается сам, когда деньги пришли (правки 2026-08-12):
    # смысл флага — дождаться оплаты, поэтому держать его на оплаченной заявке
    # незачем — водитель иначе видел красное «ждём оплату» по оплаченной заявке.
    # Блокировку можно вернуть кнопкой «Ждём оплату» вручную.
    if status in ("paid", "overpaid") and order.shipment_override == "hold":
        order.shipment_override = None
        log.info("order=%s: hold снят автоматически (оплачено)", order.id)
    log.debug(
        "recompute_and_save: order=%s paid_total=%s expected=%s final=%s → %s",
        order.id, paid_total, expected, final, status,
    )
    return status


async def _generate_invoice_number(db: AsyncSession) -> str:
    """Генерация номера счёта: INV-2026-000001.

    Использует PG SEQUENCE вместо COUNT(*) — атомарно, без race condition.
    """
    from sqlalchemy import text
    year = datetime.now(timezone.utc).year
    result = await db.execute(text("SELECT nextval('invoice_number_seq')"))
    seq = result.scalar()
    return f"INV-{year}-{seq:06d}"


_VALID_BASIS = {"requested", "delivered"}


async def create_invoice(
    db: AsyncSession,
    order_id: uuid.UUID,
    basis: str,  # "requested" | "delivered"
    actor: TokenUser,
) -> Payment:
    """Создать счёт на оплату. basis='requested' — предоплата, 'delivered' — по факту.

    Сумма берётся из тарифных полей заявки (expected_amount для предоплаты,
    final_amount по факту доставки). Эти суммы рассчитываются по тарифу клиента
    при создании/доставке. Если тариф не настроен и сумма не рассчитана — счёт
    не выставляется (fail loud), чтобы не выпустить документ с неверной ценой."""
    if basis not in _VALID_BASIS:
        raise ValidationError(f"basis должен быть одним из: {', '.join(_VALID_BASIS)}")

    if actor.role not in (ROLE_MANAGER, ROLE_ADMIN):
        raise ForbiddenError("Счёт формирует менеджер или администратор")

    result = await db.execute(select(Order).where(Order.id == order_id, Order.is_archived == False))  # noqa: E712
    order = result.scalar_one_or_none()
    if not order:
        raise NotFoundError("Заявка не найдена")

    # Предоплату нельзя выставить если заказ уже завершён
    if basis == "requested" and order.status in (
        OrderStatus.DELIVERED, OrderStatus.CANCELLED
    ):
        raise ValidationError("Предоплата не может быть выставлена для завершённой заявки")

    if basis == "delivered" and order.volume_delivered is None:
        raise ValidationError("Фактический объём ещё не зафиксирован — доставка не завершена")

    amount = order.final_amount if basis == "delivered" else order.expected_amount
    if amount is None:
        raise ValidationError(
            "Сумма счёта не рассчитана — не настроен тариф для этого вида топлива "
            "или клиента. Проверьте тарифы перед выставлением счёта."
        )

    invoice_number = await _generate_invoice_number(db)

    kind = PaymentKind.PREPAYMENT if basis == "requested" else PaymentKind.ACTUAL

    payment = Payment(
        order_id=order.id,
        client_id=order.client_id,
        kind=kind,
        status=PaymentStatus.PENDING,
        amount=amount,
        invoice_number=invoice_number,
        created_by_id=actor.id,
    )
    db.add(payment)
    await db.flush()
    await db.refresh(payment)
    return payment


async def record_payment(
    db: AsyncSession,
    order_id: uuid.UUID,
    amount: float,
    method: str,
    actor: TokenUser,
    notes: str | None = None,
    idempotency_key: str | None = None,
) -> Payment:
    """Зафиксировать факт оплаты вручную."""
    # ── Idempotency gate (mobile offline-outbox) ───────────────────────────
    # Insert-first: атомарно «занимаем» ключ. Параллельный дубликат с тем же
    # ключом блокируется на unique-индексе до нашего commit/rollback, после чего
    # видит строку (RETURNING → 0 строк) и возвращает кэш — это закрывает гонку
    # check-then-act, при которой оба запроса успевали применить оплату.
    owns_idem_slot = False
    if idempotency_key is not None:
        from app.models.idempotency_key import IdempotencyKey
        from sqlalchemy.dialects.postgresql import insert as pg_insert
        claim = await db.execute(
            pg_insert(IdempotencyKey)
            .values(key=idempotency_key, operation="payment_record", order_id=order_id)
            .on_conflict_do_nothing(index_elements=["key"])
            .returning(IdempotencyKey.key)
        )
        owns_idem_slot = claim.scalar_one_or_none() is not None
        if not owns_idem_slot:
            # Ключ уже занят (конфликт по PK). Параллельный INSERT блокировался
            # до commit/rollback первой транзакции, так что строка гарантированно
            # видна. НИКОГДА не выполняем оплату повторно — иначе вернётся гонка
            # двойного списания. Возвращаем кэш либо явно падаем.
            existing = await db.execute(
                select(IdempotencyKey).where(IdempotencyKey.key == idempotency_key)
            )
            idem_row = existing.scalar_one_or_none()
            if (
                idem_row is not None
                and idem_row.operation == "payment_record"
                and idem_row.payment_id is not None
            ):
                pay_result = await db.execute(
                    select(Payment).where(Payment.id == idem_row.payment_id)
                )
                cached = pay_result.scalar_one_or_none()
                if cached is not None:
                    return cached
            # Ключ занят, но платёж по нему не найден: либо ключ переиспользован
            # под другую операцию, либо исходный платёж удалён. Повторно платёж
            # не проводим — сообщаем об ошибке идемпотентности.
            raise ValidationError(
                "Ключ идемпотентности уже использован для другой операции"
            )
    # ── End idempotency gate ───────────────────────────────────────────────

    # FOR UPDATE: сериализует параллельные record_payment по одной заявке —
    # иначе два запроса при отсутствии pending-счёта оба вставят PAID-строку
    # и гонка в recompute_and_save даст неверный payment_status.
    result = await db.execute(
        select(Order).where(Order.id == order_id).with_for_update()
    )
    order = result.scalar_one_or_none()
    if not order:
        raise NotFoundError("Заявка не найдена")
    if order.is_archived:
        raise ValidationError("Нельзя фиксировать оплату для архивированной заявки")

    # Права: менеджер/админ — всегда; водитель — только у физлиц
    if actor.role in (ROLE_MANAGER, ROLE_ADMIN):
        pass  # allowed
    elif actor.role == ROLE_DRIVER:
        if order.order_kind != OrderKind.INDIVIDUAL:
            raise ForbiddenError("Водитель может фиксировать оплату только по заявкам физических лиц")
        if order.driver_id != actor.id:
            raise ForbiddenError("Водитель может фиксировать оплату только по своим заявкам")
        if order.status != OrderStatus.DELIVERED:
            raise ForbiddenError("Оплату можно зафиксировать только после доставки заявки")
    else:
        raise ForbiddenError("Оплату фиксирует менеджер, администратор или водитель (только для физлиц)")

    # Ищем pending-счёт для этого заказа; блокируем строку от параллельной оплаты
    pending = await db.execute(
        select(Payment).where(
            Payment.order_id == order_id,
            Payment.status == PaymentStatus.PENDING,
        ).order_by(Payment.created_at.desc()).limit(1).with_for_update()
    )
    pending_payment = pending.scalar_one_or_none()

    if pending_payment:
        pending_payment.status = PaymentStatus.PAID
        pending_payment.paid_at = datetime.now(timezone.utc)
        pending_payment.method = method
        # Записываем фактически введённую сумму, а не сумму из pending-инвойса —
        # иначе частичная/скорректированная оплата сохранится как полная.
        pending_payment.amount = Decimal(str(amount))
        if notes:
            pending_payment.notes = notes
        payment = pending_payment
    else:
        # Нет pending — создаём новую запись об оплате
        payment = Payment(
            order_id=order.id,
            client_id=order.client_id,
            kind=PaymentKind.ACTUAL,
            status=PaymentStatus.PAID,
            method=method,
            amount=amount,
            paid_at=datetime.now(timezone.utc),
            notes=notes,
            created_by_id=actor.id,
        )
        db.add(payment)

    # Пересчитать payment_status по всем оплаченным платежам
    await recompute_and_save(db, order)
    await db.flush()
    await db.refresh(payment)

    # ── Привязываем оплату к занятой ранее строке идемпотентности ──────────
    if idempotency_key is not None and owns_idem_slot:
        from app.models.idempotency_key import IdempotencyKey
        from sqlalchemy import update as sa_update
        await db.execute(
            sa_update(IdempotencyKey)
            .where(
                IdempotencyKey.key == idempotency_key,
                IdempotencyKey.operation == "payment_record",
            )
            .values(payment_id=payment.id)
        )
    # ── End idempotency persist ────────────────────────────────────────────

    # CRM-44: «кто отметил оплату» — в журнал действий заявки
    order_audit.record(
        db, order.id, actor, order_audit.ACTION_PAYMENT,
        field=method, new_value=amount,
    )

    log.info("Payment recorded: order=%s amount=%s method=%s actor=%s", order_id, amount, method, actor.id)
    return payment


async def list_payments(
    db: AsyncSession,
    actor: TokenUser,
    *,
    order_id: uuid.UUID | None = None,
    client_id: uuid.UUID | None = None,
    status: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    offset: int = 0,
    limit: int = 100,
) -> list[Payment]:
    if actor.role not in (ROLE_MANAGER, ROLE_ADMIN):
        raise ForbiddenError("Список платежей доступен менеджеру и администратору")

    conditions = []
    if order_id:
        conditions.append(Payment.order_id == order_id)
    if client_id:
        conditions.append(Payment.client_id == client_id)
    if status:
        conditions.append(Payment.status == status)
    if date_from:
        conditions.append(Payment.created_at >= date_from)
    if date_to:
        conditions.append(Payment.created_at <= date_to)

    q = select(Payment)
    if conditions:
        q = q.where(and_(*conditions))
    q = q.order_by(Payment.created_at.desc()).offset(offset).limit(limit)

    result = await db.execute(q)
    return list(result.scalars().all())


async def payment_report(
    db: AsyncSession,
    actor: TokenUser,
    *,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> dict:
    """Сводный отчёт по оплатам."""
    if actor.role not in (ROLE_MANAGER, ROLE_ADMIN):
        raise ForbiddenError()

    conditions = []
    if date_from:
        conditions.append(Payment.created_at >= date_from)
    if date_to:
        conditions.append(Payment.created_at <= date_to)

    base_q = select(Payment)
    if conditions:
        base_q = base_q.where(and_(*conditions))

    result = await db.execute(base_q)
    payments = result.scalars().all()

    total = sum(float(p.amount) for p in payments)
    paid = sum(float(p.amount) for p in payments if p.status == PaymentStatus.PAID)
    pending = sum(float(p.amount) for p in payments if p.status == PaymentStatus.PENDING)

    return {
        "total_count": len(payments),
        "paid_count": sum(1 for p in payments if p.status == PaymentStatus.PAID),
        "pending_count": sum(1 for p in payments if p.status == PaymentStatus.PENDING),
        "total_amount": total,
        "paid_amount": paid,
        "pending_amount": pending,
    }


def generate_invoice_html(payment: Payment, order: Order, client_info: dict, seller_info: dict) -> str:
    """Генерация HTML-счёта. Возвращается как строка для отображения/печати."""
    from app.services import fuel_type_service
    from app.services.document_service import FUEL_LABELS  # один источник названий
    fuel_type = order.fuel_type.value if hasattr(order.fuel_type, 'value') else str(order.fuel_type)
    fuel_name = fuel_type_service.document_name(fuel_type, FUEL_LABELS)

    basis_label = "Предоплата" if payment.kind == PaymentKind.PREPAYMENT else "По факту доставки"
    volume = float(order.volume_requested) if payment.kind == PaymentKind.PREPAYMENT else float(order.volume_delivered or order.volume_requested)
    unit_price = round(float(payment.amount) / volume, 2) if volume else 0

    date_str = (payment.created_at or datetime.now(timezone.utc)).strftime("%d.%m.%Y")
    # Escape ALL user/DB-sourced values to prevent XSS in rendered invoice HTML
    _e = _html.escape
    s = {k: _e(str(v)) for k, v in seller_info.items()}
    client_name = _e(client_info.get("name", "—"))
    client_inn  = _e(client_info.get("inn", "—"))
    client_addr = _e(client_info.get("address", "—"))
    order_number  = _e(order.order_number or "")
    delivery_addr = _e(order.delivery_address or "—")

    return f"""<!DOCTYPE html>
<html lang="ru"><head><meta charset="UTF-8">
<title>Счёт {payment.invoice_number}</title>
<style>
  body {{ font-family: Arial, sans-serif; font-size: 13px; color: #000; margin: 30px; }}
  h2 {{ font-size: 16px; text-align: center; margin-bottom: 4px; }}
  .subtitle {{ text-align: center; font-size: 12px; color: #555; margin-bottom: 20px; }}
  table {{ width: 100%; border-collapse: collapse; margin-bottom: 14px; }}
  table td, table th {{ border: 1px solid #999; padding: 6px 10px; font-size: 12px; }}
  table th {{ background: #f0f0f0; font-weight: bold; text-align: center; }}
  .requisites {{ display: flex; gap: 40px; margin-bottom: 20px; }}
  .req-block {{ flex: 1; }}
  .req-block b {{ display: block; margin-bottom: 4px; }}
  .total-row td {{ font-weight: bold; background: #f9f9f9; }}
  .sign {{ margin-top: 40px; display: flex; justify-content: space-between; }}
  .sign-line {{ border-bottom: 1px solid #000; width: 200px; margin-top: 20px; }}
</style>
</head><body>
<h2>СЧЁТ НА ОПЛАТУ № {payment.invoice_number} от {date_str}</h2>
<div class="subtitle">{basis_label}</div>

<div class="requisites">
  <div class="req-block">
    <b>Поставщик:</b>
    {s['name']}<br>
    ИНН: {s['inn']} / КПП: {s['kpp']}<br>
    {s['address']}<br>
    Тел.: {s['phone']}
  </div>
  <div class="req-block">
    <b>Покупатель:</b>
    {client_name}<br>
    ИНН: {client_inn}<br>
    {client_addr}
  </div>
</div>

<div class="req-block" style="margin-bottom:14px">
  <b>Банк поставщика:</b> {s['bank']}<br>
  Р/с: {s['rs']} / К/с: {s['ks']} / БИК: {s['bik']}
</div>

<table>
  <tr>
    <th>№</th><th>Наименование</th><th>Кол-во (л)</th>
    <th>Цена (₽/л)</th><th>Сумма (₽)</th>
  </tr>
  <tr>
    <td>1</td>
    <td>{fuel_name}</td>
    <td style="text-align:right">{volume:,.0f}</td>
    <td style="text-align:right">{unit_price:,.2f}</td>
    <td style="text-align:right">{float(payment.amount):,.2f}</td>
  </tr>
  <tr class="total-row">
    <td colspan="4" style="text-align:right">ИТОГО К ОПЛАТЕ:</td>
    <td style="text-align:right">{float(payment.amount):,.2f} ₽</td>
  </tr>
</table>

<p>Заявка: <b>{order_number}</b> · Адрес доставки: {delivery_addr}</p>

<div class="sign">
  <div>Руководитель ________________ <div class="sign-line"></div></div>
  <div>Бухгалтер ________________ <div class="sign-line"></div></div>
</div>
</body></html>"""
