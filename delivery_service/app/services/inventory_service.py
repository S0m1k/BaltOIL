import uuid
from datetime import datetime, timezone
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_, case, func as sa_func

from app.models.fuel_transaction import FuelTransaction, TransactionType, FUEL_TYPE_LABELS
from app.models.fuel_stock import FuelStock
from app.models.trip import Trip
from app.core.dependencies import TokenUser, ROLE_ADMIN, ROLE_MANAGER, ROLE_DRIVER
from app.core.exceptions import ForbiddenError, ValidationError
from app.schemas.inventory import (
    ArrivalRequest, TransactionResponse,
    FuelStockResponse, FuelSummary, InventoryReport, DriverExpenseSummary,
)
from app.services import fuel_catalog
from app.services.ttn_lookup import fetch_ttn_info


# ── Вспомогательные функции ──────────────────────────────────────────────────

def _require_manager(actor: TokenUser) -> None:
    if actor.role not in (ROLE_MANAGER, ROLE_ADMIN):
        raise ForbiddenError("Требуется роль менеджера или администратора")


def _require_view(actor: TokenUser) -> None:
    """Чтение склада: водитель, менеджер или администратор."""
    if actor.role not in (ROLE_DRIVER, ROLE_MANAGER, ROLE_ADMIN):
        raise ForbiddenError("Требуется роль водителя, менеджера или администратора")


def _tx_to_response(tx: FuelTransaction, labels: dict[str, str] | None = None) -> TransactionResponse:
    _labels = labels if labels is not None else FUEL_TYPE_LABELS
    return TransactionResponse(
        id=tx.id,
        type=tx.type.value,
        fuel_type=tx.fuel_type,
        fuel_label=_labels.get(tx.fuel_type, tx.fuel_type),
        volume=float(tx.volume),
        transaction_date=tx.transaction_date,
        trip_id=tx.trip_id,
        order_id=tx.order_id,
        order_number=tx.order_number,
        client_id=tx.client_id,
        client_name=tx.client_name,
        driver_id=tx.driver_id,
        driver_name=tx.driver_name,
        supplier_name=tx.supplier_name,
        invoice_number=tx.invoice_number,
        expense_kind=tx.expense_kind,
        notes=tx.notes,
        created_by_id=tx.created_by_id,
        created_at=tx.created_at,
    )


async def _upsert_stock(db: AsyncSession, fuel_type: str, delta: float) -> None:
    """Обновить текущий остаток (+delta для прихода, -delta для расхода).

    Использует SELECT FOR UPDATE для защиты от race condition
    при параллельных запросах. Отрицательный остаток разрешён
    (правки 2026-07-14: продаём даже при пустом складе).
    """
    result = await db.execute(
        select(FuelStock)
        .where(FuelStock.fuel_type == fuel_type)
        .with_for_update()
    )
    stock = result.scalar_one_or_none()
    current = float(stock.current_volume) if stock else 0.0

    # Правки 2026-07-14: блокировка отрицательного остатка убрана — продажа
    # разрешена даже при пустом складе, остаток может уходить в минус.

    if stock is None:
        stock = FuelStock(fuel_type=fuel_type, current_volume=0.0)
        db.add(stock)
        await db.flush()  # INSERT, чтобы следующий FOR UPDATE мог его поймать

    stock.current_volume = current + delta
    stock.last_updated = datetime.now(timezone.utc)


# ── Публичные функции ────────────────────────────────────────────────────────

async def compute_stock(db: AsyncSession) -> list[FuelStockResponse]:
    """Вернуть текущие остатки без проверки роли — для внутреннего использования."""
    labels = await fuel_catalog.get_fuel_labels()
    fuel_codes = await fuel_catalog.get_fuel_codes()
    result = await db.execute(select(FuelStock))
    stocks: dict[str, FuelStock] = {s.fuel_type: s for s in result.scalars().all()}

    rows = []
    for ft in fuel_codes:
        s = stocks.get(ft)
        rows.append(FuelStockResponse(
            fuel_type=ft,
            fuel_label=labels.get(ft, ft),
            current_volume=float(s.current_volume) if s else 0.0,
            last_updated=s.last_updated if s else datetime.now(timezone.utc),
        ))
    return rows


async def get_stock(db: AsyncSession, actor: TokenUser) -> list[FuelStockResponse]:
    """Текущие остатки по всем видам топлива."""
    _require_view(actor)
    return await compute_stock(db)


async def record_arrival(
    db: AsyncSession,
    data: ArrivalRequest,
    actor: TokenUser,
) -> TransactionResponse:
    """Записать приход топлива (ввод оператора).

    Правки 2026-07-11: приход могут вносить и водители. Править/удалять
    транзакции нельзя никому (append-only) — ошибку исправляет админ
    корректировкой (record_adjustment).
    """
    _require_view(actor)
    await fuel_catalog.ensure_fuel_type(data.fuel_type)
    labels = await fuel_catalog.get_fuel_labels()

    # Дата не должна быть в далёком будущем (макс. +1 день от сейчас)
    if data.transaction_date:
        from datetime import timedelta
        max_date = datetime.now(timezone.utc) + timedelta(days=1)
        if data.transaction_date.replace(tzinfo=timezone.utc) > max_date:
            raise ValidationError("Дата операции не может быть в будущем")

    tx = FuelTransaction(
        type=TransactionType.ARRIVAL,
        fuel_type=data.fuel_type,
        volume=data.volume,
        transaction_date=data.transaction_date or datetime.now(timezone.utc),
        supplier_name=data.supplier_name,
        invoice_number=data.invoice_number,
        notes=data.notes,
        created_by_id=actor.id,
    )
    db.add(tx)
    await _upsert_stock(db, data.fuel_type, data.volume)
    return _tx_to_response(tx, labels)


async def record_adjustment(
    db: AsyncSession,
    *,
    fuel_type: str,
    delta: float,
    notes: str,
    actor: TokenUser,
) -> TransactionResponse:
    """Корректировка остатка админом (правки 2026-07-11).

    Водители вносят приход без права правки — ошибки исправляет админ
    отдельной транзакцией со знаком (± литры) и обязательной причиной.
    Журнал остаётся append-only: видно и ошибку, и исправление.
    """
    if actor.role != ROLE_ADMIN:
        raise ForbiddenError("Корректировка остатков доступна только администратору")
    # Остаток скрытого вида тоже можно поправить
    await fuel_catalog.ensure_fuel_type(fuel_type, allow_hidden=True)
    labels = await fuel_catalog.get_fuel_labels()
    if not delta:
        raise ValidationError("Укажите ненулевую корректировку (± литры)")
    if not notes.strip():
        raise ValidationError("Укажите причину корректировки")

    tx = FuelTransaction(
        type=TransactionType.ARRIVAL if delta > 0 else TransactionType.DEPARTURE,
        fuel_type=fuel_type,
        volume=abs(delta),
        transaction_date=datetime.now(timezone.utc),
        notes=f"Корректировка админа: {notes.strip()}",
        created_by_id=actor.id,
    )
    db.add(tx)
    await _upsert_stock(db, fuel_type, delta)
    return _tx_to_response(tx, labels)


async def record_expense(
    db: AsyncSession,
    data,  # ExpenseRequest
    actor: TokenUser,
) -> TransactionResponse:
    """Ручной расход топлива (правки 2026-07-14): «в бак» или «иное».

    Доступен водителям, менеджерам и админам. Append-only, как приход.
    Если указана ёмкость — списываем и из неё (опц. по счётчику: заправка
    через колонку двигает счётчик, иначе показания разъедутся с выдачами).
    Водитель фиксируется в driver_id/driver_name — для итогов по водителям
    в отчёте («сколько взял всего» / «сколько в бак»).
    """
    _require_view(actor)
    await fuel_catalog.ensure_fuel_type(data.fuel_type)
    labels = await fuel_catalog.get_fuel_labels()

    # Имя актора — для колонки «Водитель» в журнале и отчёте
    actor_name = None
    try:
        from app.services.tank_service import _resolve_actor_name
        actor_name = await _resolve_actor_name(actor.id)
    except Exception:
        pass

    kind_label = "В бак" if data.expense_kind == "tank_refuel" else "Иное"
    tx = FuelTransaction(
        type=TransactionType.DEPARTURE,
        fuel_type=data.fuel_type,
        volume=data.volume,
        transaction_date=datetime.now(timezone.utc),
        driver_id=actor.id if actor.role == "driver" else None,
        driver_name=actor_name,
        expense_kind=data.expense_kind,
        notes=f"{kind_label}" + (f": {data.notes.strip()}" if data.notes and data.notes.strip() else ""),
        created_by_id=actor.id,
    )
    db.add(tx)
    await _upsert_stock(db, data.fuel_type, -float(data.volume))

    # Списание из ёмкости — той же транзакцией БД
    if data.tank_id:
        from app.services import tank_service
        await tank_service.record_expense_from_tank(
            db, data.tank_id,
            volume=float(data.volume),
            counter_after=data.counter_after,
            actor=actor,
            actor_name=actor_name,
            notes=tx.notes,
        )
    return _tx_to_response(tx, labels)


async def record_departure_on_start(
    db: AsyncSession,
    trip: Trip,
    actor: TokenUser,
) -> None:
    """Списать плановый объём при переходе рейса в статус IN_TRANSIT (отправка).

    Вызывается из trip_service.start_trip().
    Если inv_fuel_type не задан — пропускаем.
    Идемпотентно: проверяем, нет ли уже записи с notes='trip_planned'.
    """
    if not trip.inv_fuel_type:
        return

    existing = await db.execute(
        select(FuelTransaction.id).where(
            FuelTransaction.trip_id == trip.id,
            FuelTransaction.type == TransactionType.DEPARTURE,
            FuelTransaction.notes == "trip_planned",
        )
    )
    if existing.scalar_one_or_none() is not None:
        return

    tx = FuelTransaction(
        type=TransactionType.DEPARTURE,
        fuel_type=trip.inv_fuel_type,
        volume=float(trip.volume_planned),
        transaction_date=trip.departed_at or datetime.now(timezone.utc),
        trip_id=trip.id,
        order_id=trip.order_id,
        order_number=trip.inv_order_number,
        client_id=trip.inv_client_id,
        client_name=trip.inv_client_name,
        driver_id=trip.driver_id,
        driver_name=trip.inv_driver_name,
        notes="trip_planned",
        created_by_id=actor.id,
    )
    db.add(tx)
    await _upsert_stock(db, trip.inv_fuel_type, -float(trip.volume_planned))


async def record_departure_adjustment(
    db: AsyncSession,
    trip: Trip,
    actor: TokenUser,
) -> None:
    """Скорректировать остаток при завершении рейса (факт vs план).

    Вызывается из trip_service.complete_trip().
    Если объём факт == план — коррекция не нужна.
    Если факт < план — возвращаем разницу (приход).
    Если факт > план — списываем разницу (расход).
    """
    if not trip.inv_fuel_type or not trip.volume_actual:
        return

    planned = float(trip.volume_planned)
    actual  = float(trip.volume_actual)
    diff    = actual - planned

    if abs(diff) < 0.001:
        return  # расхождение несущественно

    # Идемпотентность
    existing = await db.execute(
        select(FuelTransaction.id).where(
            FuelTransaction.trip_id == trip.id,
            FuelTransaction.notes == "trip_adjustment",
        )
    )
    if existing.scalar_one_or_none() is not None:
        return

    if diff > 0:
        # Факт > план: списываем дополнительно
        tx = FuelTransaction(
            type=TransactionType.DEPARTURE,
            fuel_type=trip.inv_fuel_type,
            volume=diff,
            transaction_date=trip.arrived_at or datetime.now(timezone.utc),
            trip_id=trip.id,
            order_id=trip.order_id,
            order_number=trip.inv_order_number,
            client_id=trip.inv_client_id,
            client_name=trip.inv_client_name,
            driver_id=trip.driver_id,
            driver_name=trip.inv_driver_name,
            notes="trip_adjustment",
            created_by_id=actor.id,
        )
        db.add(tx)
        await _upsert_stock(db, trip.inv_fuel_type, -diff)
    else:
        # Факт < план: возвращаем разницу
        tx = FuelTransaction(
            type=TransactionType.ARRIVAL,
            fuel_type=trip.inv_fuel_type,
            volume=-diff,           # -diff > 0
            transaction_date=trip.arrived_at or datetime.now(timezone.utc),
            trip_id=trip.id,
            order_id=trip.order_id,
            order_number=trip.inv_order_number,
            client_id=trip.inv_client_id,
            client_name=trip.inv_client_name,
            driver_id=trip.driver_id,
            driver_name=trip.inv_driver_name,
            notes="trip_adjustment",
            created_by_id=actor.id,
        )
        db.add(tx)
        await _upsert_stock(db, trip.inv_fuel_type, -diff)   # -diff > 0 → прибавит


async def record_reversal_for_cancelled_trip(
    db: AsyncSession,
    trip: Trip,
    actor: TokenUser,
) -> None:
    """Вернуть списанный объём если рейс отменён из статуса IN_TRANSIT.

    Вызывается из trip_service.cancel_trip() когда prev_status == IN_TRANSIT.
    """
    if not trip.inv_fuel_type:
        return

    # Идемпотентность
    existing = await db.execute(
        select(FuelTransaction.id).where(
            FuelTransaction.trip_id == trip.id,
            FuelTransaction.notes == "trip_cancelled",
        )
    )
    if existing.scalar_one_or_none() is not None:
        return

    tx = FuelTransaction(
        type=TransactionType.ARRIVAL,
        fuel_type=trip.inv_fuel_type,
        volume=float(trip.volume_planned),
        transaction_date=datetime.now(timezone.utc),
        trip_id=trip.id,
        order_id=trip.order_id,
        order_number=trip.inv_order_number,
        client_id=trip.inv_client_id,
        client_name=trip.inv_client_name,
        driver_id=trip.driver_id,
        driver_name=trip.inv_driver_name,
        notes="trip_cancelled",
        created_by_id=actor.id,
    )
    db.add(tx)
    await _upsert_stock(db, trip.inv_fuel_type, float(trip.volume_planned))


async def list_transactions(
    db: AsyncSession,
    actor: TokenUser,
    *,
    fuel_type: str | None = None,
    tx_type: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    offset: int = 0,
    limit: int = 100,
) -> list[TransactionResponse]:
    """Список операций с фильтрами."""
    _require_view(actor)

    conditions = []
    if fuel_type:
        conditions.append(FuelTransaction.fuel_type == fuel_type)
    if tx_type:
        conditions.append(FuelTransaction.type == tx_type)
    if date_from:
        conditions.append(FuelTransaction.transaction_date >= date_from)
    if date_to:
        conditions.append(FuelTransaction.transaction_date <= date_to)

    q = (
        select(FuelTransaction)
        .order_by(FuelTransaction.transaction_date.desc())
        .offset(offset)
        .limit(limit)
    )
    if conditions:
        q = q.where(and_(*conditions))

    labels = await fuel_catalog.get_fuel_labels()
    result = await db.execute(q)
    return [_tx_to_response(tx, labels) for tx in result.scalars().all()]


async def generate_report(
    db: AsyncSession,
    actor: TokenUser,
    *,
    date_from: datetime,
    date_to: datetime,
    fuel_type: str | None = None,
) -> InventoryReport:
    """Сводный отчёт за период: остатки + список операций."""
    _require_manager(actor)

    all_codes = await fuel_catalog.get_fuel_codes()
    fuel_labels = await fuel_catalog.get_fuel_labels()
    # Операции за период (для строк отчёта)
    period_txs = await list_transactions(
        db, actor,
        fuel_type=fuel_type,
        date_from=date_from,
        date_to=date_to,
        limit=10_000,
    )

    # Скрытый вид с операциями за период остаётся в сводке: иначе строки отчёта есть,
    # а в итогах этих литров нет.
    moved_codes = {tx.fuel_type for tx in period_txs}
    fuel_types_scope = [fuel_type] if fuel_type else sorted(moved_codes.union(all_codes))

    # Входящий остаток — агрегация на стороне БД (вместо загрузки всех записей в память)
    opening_q = (
        select(
            FuelTransaction.fuel_type,
            sa_func.coalesce(
                sa_func.sum(
                    case(
                        (FuelTransaction.type == TransactionType.ARRIVAL, FuelTransaction.volume),
                        else_=-FuelTransaction.volume,
                    )
                ),
                0.0,
            ).label("balance"),
        )
        .where(
            and_(
                FuelTransaction.transaction_date < date_from,
                FuelTransaction.fuel_type.in_(fuel_types_scope),
            )
        )
        .group_by(FuelTransaction.fuel_type)
    )
    opening_result = await db.execute(opening_q)
    opening_by_ft: dict[str, float] = {
        row.fuel_type: float(row.balance) for row in opening_result.all()
    }

    # Обороты за период — тоже агрегация в БД, иначе при >10 000 операций приход/
    # расход/остаток молча занижались (период считался по обрезанному period_txs).
    period_q = (
        select(
            FuelTransaction.fuel_type,
            sa_func.coalesce(sa_func.sum(case(
                (FuelTransaction.type == TransactionType.ARRIVAL, FuelTransaction.volume), else_=0.0
            )), 0.0).label("arrivals"),
            sa_func.coalesce(sa_func.sum(case(
                (FuelTransaction.type == TransactionType.DEPARTURE, FuelTransaction.volume), else_=0.0
            )), 0.0).label("departures"),
        )
        .where(
            and_(
                FuelTransaction.transaction_date >= date_from,
                FuelTransaction.transaction_date <= date_to,
                FuelTransaction.fuel_type.in_(fuel_types_scope),
            )
        )
        .group_by(FuelTransaction.fuel_type)
    )
    period_result = await db.execute(period_q)
    period_by_ft: dict[str, tuple[float, float]] = {
        row.fuel_type: (float(row.arrivals), float(row.departures)) for row in period_result.all()
    }

    # «В бак» за период по видам топлива (правки 2026-07-14)
    refuel_q = (
        select(
            FuelTransaction.fuel_type,
            sa_func.coalesce(sa_func.sum(FuelTransaction.volume), 0.0).label("refuel"),
        )
        .where(
            and_(
                FuelTransaction.transaction_date >= date_from,
                FuelTransaction.transaction_date <= date_to,
                FuelTransaction.fuel_type.in_(fuel_types_scope),
                FuelTransaction.expense_kind == "tank_refuel",
            )
        )
        .group_by(FuelTransaction.fuel_type)
    )
    refuel_by_ft: dict[str, float] = {
        row.fuel_type: float(row.refuel) for row in (await db.execute(refuel_q)).all()
    }

    summaries: list[FuelSummary] = []
    for ft in fuel_types_scope:
        opening = opening_by_ft.get(ft, 0.0)

        arrivals, departures = period_by_ft.get(ft, (0.0, 0.0))
        closing = opening + arrivals - departures

        summaries.append(FuelSummary(
            fuel_type=ft,
            fuel_label=fuel_labels.get(ft, ft),
            opening_balance=round(opening, 2),
            total_arrivals=round(arrivals, 2),
            total_departures=round(departures, 2),
            total_tank_refuel=round(refuel_by_ft.get(ft, 0.0), 2),
            closing_balance=round(closing, 2),
        ))

    # Итоги по водителям (правки 2026-07-14): всего взял (доставки клиентам +
    # в бак + иное) и отдельно — сколько в бак. Только расходы с водителем.
    driver_q = (
        select(
            FuelTransaction.driver_id,
            FuelTransaction.driver_name,
            sa_func.coalesce(sa_func.sum(FuelTransaction.volume), 0.0).label("taken"),
            sa_func.coalesce(sa_func.sum(case(
                (FuelTransaction.expense_kind == "tank_refuel", FuelTransaction.volume), else_=0.0
            )), 0.0).label("refuel"),
        )
        .where(
            and_(
                FuelTransaction.type == TransactionType.DEPARTURE,
                FuelTransaction.transaction_date >= date_from,
                FuelTransaction.transaction_date <= date_to,
                FuelTransaction.fuel_type.in_(fuel_types_scope),
                FuelTransaction.driver_name.isnot(None),
            )
        )
        .group_by(FuelTransaction.driver_id, FuelTransaction.driver_name)
        .order_by(sa_func.sum(FuelTransaction.volume).desc())
    )
    driver_summary = [
        DriverExpenseSummary(
            driver_id=row.driver_id,
            driver_name=row.driver_name,
            total_taken=round(float(row.taken), 2),
            total_tank_refuel=round(float(row.refuel), 2),
        )
        for row in (await db.execute(driver_q)).all()
    ]

    # Номера ТТН по заявкам — один батч-запрос в order_service на весь отчёт.
    ttn_by_order = await fetch_ttn_info([tx.order_id for tx in period_txs if tx.order_id])
    for tx in period_txs:
        info = ttn_by_order.get(tx.order_id) if tx.order_id else None
        if info:
            tx.ttn_number, tx.seller_title = info.ttn_number, info.seller_title

    return InventoryReport(
        period_from=date_from,
        period_to=date_to,
        fuel_type_filter=fuel_type,
        summary=summaries,
        driver_summary=driver_summary,
        transactions=period_txs,
    )


async def reconcile_stock(
    db: AsyncSession,
    actor: TokenUser,
) -> list[FuelStockResponse]:
    """Пересчитать текущие остатки из суммы транзакций (исправление рассинхрона).

    Выполняет один агрегирующий запрос к fuel_transactions и
    перезаписывает fuel_stock. Идемпотентно.
    """
    if actor.role != ROLE_ADMIN:
        raise ForbiddenError("Пересчёт остатков доступен только администратору")

    # Агрегат по всем операциям
    reconcile_q = (
        select(
            FuelTransaction.fuel_type,
            sa_func.coalesce(
                sa_func.sum(
                    case(
                        (FuelTransaction.type == TransactionType.ARRIVAL, FuelTransaction.volume),
                        else_=-FuelTransaction.volume,
                    )
                ),
                0.0,
            ).label("balance"),
        )
        .group_by(FuelTransaction.fuel_type)
    )
    rows = (await db.execute(reconcile_q)).all()
    actual: dict[str, float] = {r.fuel_type: float(r.balance) for r in rows}

    # Ensure all known fuel types are represented (via catalog or fallback)
    all_codes = await fuel_catalog.get_fuel_codes()
    for ft in all_codes:
        actual.setdefault(ft, 0.0)

    now = datetime.now(timezone.utc)
    for ft, balance in actual.items():
        result = await db.execute(
            select(FuelStock).where(FuelStock.fuel_type == ft).with_for_update()
        )
        stock = result.scalar_one_or_none()
        if stock is None:
            stock = FuelStock(fuel_type=ft, current_volume=balance)
            db.add(stock)
        else:
            stock.current_volume = balance
        stock.last_updated = now

    # Flush so the subsequent get_stock reads fresh data in the same transaction
    await db.flush()
    return await get_stock(db, actor)
