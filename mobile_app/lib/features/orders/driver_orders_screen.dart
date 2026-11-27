import 'package:flutter/material.dart';

import '../../core/api_client.dart';
import '../../core/outbox_db.dart';
import '../../core/sync_service.dart';
import '../auth/auth_repository.dart';
import '../tariffs/base_tariffs_sheet.dart';
import 'delivery_dialog.dart';
import 'order_detail_screen.dart';
import '../transport/transport_delivery_dialog.dart';
import 'order_models.dart';
import 'order_search_field.dart';
import 'orders_repository.dart';

/// Экран водителя: свои активные заявки + пул свободных.
///
/// Бэк для роли driver отдаёт одним списком свои заявки и свободные new
/// (driver_id IS NULL) — делим на секции на клиенте.
class DriverOrdersScreen extends StatefulWidget {
  const DriverOrdersScreen({super.key, required this.user});

  final CurrentUser user;

  String get driverId => user.id;

  @override
  State<DriverOrdersScreen> createState() => _DriverOrdersScreenState();
}

class _DriverOrdersScreenState extends State<DriverOrdersScreen> {
  late Future<List<Order>> _future;
  bool _busy = false;

  /// Активный поиск (CRM-57); null — обычные секции водителя.
  String? _search;
  int _totalPending = 0;
  // orderId → pending count (для бейджей на карточках)
  final Map<String, int> _pendingByOrder = {};

  @override
  void initState() {
    super.initState();
    _future = _fetch();
    // Кэш подписей топлива («ДТ-Л К5» вместо кодов) — как в клиентском списке.
    OrdersRepository.instance.fuelTypes().catchError((_) => <FuelType>[]);
    _loadPendingCounts();
    SyncService.instance.addListener(_onSyncChange);
    // Показывать конфликты, накопленные SyncService.
    SyncService.instance.onConflictsAvailable = _showConflicts;
  }

  @override
  void dispose() {
    SyncService.instance.removeListener(_onSyncChange);
    // Сбрасываем колбэк только если он всё ещё наш.
    SyncService.instance.onConflictsAvailable = null;
    super.dispose();
  }

  Future<void> _loadPendingCounts() async {
    final total = await OutboxDb.instance.totalPending();
    if (!mounted) return;
    setState(() => _totalPending = total);
    // Обновим счётчики по каждому orderId из текущего списка.
    final snap = await _future.catchError((_) => <Order>[]);
    final Map<String, int> counts = {};
    for (final o in snap) {
      final c = await OutboxDb.instance.pendingCountForOrder(o.id);
      if (c > 0) counts[o.id] = c;
    }
    if (mounted) setState(() => _pendingByOrder
      ..clear()
      ..addAll(counts));
  }

  void _onSyncChange() {
    _loadPendingCounts();
    // Перезагружаем список с сервера, чтобы подтянуть актуальные статусы.
    _reload();
  }

  void _showConflicts() {
    final conflicts = SyncService.instance.takeConflicts();
    for (final c in conflicts) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        duration: const Duration(seconds: 6),
        content: Text(
          'Действие не применено — заявку изменил менеджер. '
          '(${c.operation}: ${c.error ?? 'конфликт'})',
        ),
      ));
    }
  }

  /// Без поиска «Доставленные» берём отдельным запросом: порядок по хронологии
  /// отгрузок сервер даёт только с фильтром статуса.
  Future<List<Order>> _fetch() async {
    final search = _search;
    if (search != null) return OrdersRepository.instance.list(search: search);
    final results = await Future.wait([
      OrdersRepository.instance.list(),
      OrdersRepository.instance.list(status: 'delivered'),
    ]);
    return [...results[0].where((o) => o.status != 'delivered'), ...results[1]];
  }

  void _onSearch(String? search) {
    _search = search;
    _reload().catchError((_) {});
  }

  Future<void> _reload() async {
    final future = _fetch();
    setState(() {
      _future = future;
    });
    await future;
    _loadPendingCounts();
  }

  void _snack(String message) {
    ScaffoldMessenger.of(context)
        .showSnackBar(SnackBar(content: Text(message)));
  }

  Future<void> _run(Future<void> Function() action) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      await action();
    } catch (e) {
      if (mounted) _snack(apiErrorMessage(e));
    } finally {
      if (mounted) {
        setState(() => _busy = false);
        _reload();
      }
    }
  }

  Future<void> _claim(Order order) => _run(() async {
        await OrdersRepository.instance.claim(order.id);
        if (mounted) _snack('Заявка №${order.orderNumber} принята');
      });

  /// Заявка назначена админом (status=new, driver_id = я) — водитель её
  /// подтверждает (new → accepted). claim здесь не годится: заявка уже
  /// не свободна и бэк его отклонит.
  Future<void> _accept(Order order) => _run(() async {
        await OrdersRepository.instance.accept(order.id);
        if (mounted) _snack('Заявка №${order.orderNumber} принята');
      });

  /// Полная карточка заявки (адрес, зона, контакт приёмки, комментарии,
  /// ТТН, статусы) — и по взятым, и по свободным из пула.
  Future<void> _openDetail(Order order) async {
    await Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => OrderDetailScreen(orderId: order.id, user: widget.user),
      ),
    );
    if (mounted) _reload();
  }

  Future<void> _ack(Order order) => _run(() async {
        await OrdersRepository.instance.ackChanges(order.id);
      });

  /// CRM-38: одно окно для физлица — литры, ёмкость/счётчик, полученная сумма
  /// и способ оплаты. Отправкой (delivered → списание → оплата) занимается сам
  /// диалог; здесь остаются только снекбар и перезагрузка списка.
  Future<void> _deliver(Order order) async {
    if (_busy) return;
    // Перевозка (ТЗ 09.2026): своё окно — подтверждение маршрута и даты,
    // без литров, ёмкостей и денег.
    if (order.isTransport) return _deliverTransport(order);
    setState(() => _busy = true);
    DeliveryResult? res;
    try {
      res = await showDeliveryDialog(
        context,
        orderId: order.id,
        orderNumber: order.orderNumber,
        requestedVolume: order.volumeRequested,
        fuelType: order.fuelType,
        // Д5: деньги водитель собирает только у физлиц, у юрлиц их не видит.
        collectPayment: order.isIndividual,
        expectedAmount: order.finalAmount ?? order.expectedAmount,
      );
    } finally {
      if (mounted) setState(() => _busy = false);
    }
    if (!mounted || res == null) return;
    final warning = res.warning;
    if (warning != null) _snack(warning);
    _snack(res.paymentRecorded
        ? 'Доставлена, оплата зафиксирована'
        : 'Статус изменён → Доставлена');
    _reload();
  }

  /// Перевозка: маршрут и дата обязательны и правятся в окне (ТЗ 09.2026).
  Future<void> _deliverTransport(Order order) async {
    setState(() => _busy = true);
    Order? res;
    try {
      res = await showTransportDeliveryDialog(
        context,
        orderId: order.id,
        orderNumber: order.orderNumber,
      );
    } finally {
      if (mounted) setState(() => _busy = false);
    }
    if (!mounted || res == null) return;
    _snack('Перевозка отмечена доставленной');
    _reload();
  }

  /// Д5: оплату можно внести и после доставки — то же окно без литров.
  Future<void> _recordPayment(Order order) async {
    final res = await showDriverPaymentDialog(
      context,
      orderId: order.id,
      orderNumber: order.orderNumber,
      expectedAmount: order.finalAmount ?? order.expectedAmount,
    );
    if (!mounted) return;
    if (res != null && res.paymentRecorded) _snack('Оплата зафиксирована');
    _reload();
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        // «₽ Базовые тарифы» — как кнопка в тулбаре заявок веба (435d822).
        Align(
          alignment: Alignment.centerLeft,
          child: Padding(
            padding: const EdgeInsets.only(left: 8),
            child: TextButton.icon(
              onPressed: () => showBaseTariffsSheet(context),
              icon: const Icon(Icons.currency_ruble, size: 16),
              label: const Text('Базовые тарифы',
                  style: TextStyle(fontSize: 13)),
            ),
          ),
        ),
        OrderSearchField(onChanged: _onSearch),
        // Глобальный индикатор офлайн-очереди (показывается только при наличии).
        if (_totalPending > 0)
          Material(
            color: const Color(0xFFD97706).withValues(alpha: 0.12),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
              child: Row(
                children: [
                  const Icon(Icons.cloud_off, size: 16, color: Color(0xFFD97706)),
                  const SizedBox(width: 8),
                  Text(
                    'Не синхронизировано: $_totalPending',
                    style: const TextStyle(
                        fontSize: 13, color: Color(0xFFD97706)),
                  ),
                ],
              ),
            ),
          ),
        Expanded(
          child: RefreshIndicator(
            onRefresh: _reload,
            child: FutureBuilder<List<Order>>(
              future: _future,
              builder: (context, snap) {
                if (snap.connectionState != ConnectionState.done) {
                  return const Center(child: CircularProgressIndicator());
                }
                if (snap.hasError) {
                  return ListView(children: [
                    const SizedBox(height: 120),
                    Center(child: Text(apiErrorMessage(snap.error!))),
                    Center(
                        child: OutlinedButton(
                            onPressed: _reload,
                            child: const Text('Повторить'))),
                  ]);
                }
                final orders = snap.data ?? const [];
                final me = widget.driverId;
                // Назначенные админом, но ещё не подтверждённые (new + мой
                // driver_id). Раньше проваливались между фильтрами: «мои»
                // требовали accepted, «свободные» — driver_id == null,
                // и водитель такую заявку не видел вовсе.
                final mineAssigned = orders
                    .where((o) => o.driverId == me && o.status == 'new')
                    .toList();
                // Всё остальное назначенное на меня и ещё не закрытое
                // (accepted / in_transit / легаси-статусы).
                const closedStatuses = ['delivered', 'cancelled', 'rejected'];
                final mineActive = orders
                    .where((o) =>
                        o.driverId == me &&
                        o.status != 'new' &&
                        !closedStatuses.contains(o.status))
                    .toList();
                final pool = orders
                    .where((o) => o.status == 'new' && o.driverId == null)
                    .toList();
                final mineDone = orders
                    .where((o) => o.driverId == me && o.status == 'delivered')
                    .toList();

                if (orders.isEmpty) {
                  return ListView(children: [
                    const SizedBox(height: 120),
                    Center(
                      child: Text(
                        _search == null ? 'Заявок нет' : 'Ничего не найдено',
                      ),
                    ),
                  ]);
                }
                // Результаты поиска — одним списком, без секций: действия
                // доступны из карточки заявки.
                if (_search != null) {
                  return ListView(
                    children: [
                      const _SectionHeader('Найдено'),
                      for (final o in orders)
                        _DriverOrderCard(
                          order: o,
                          busy: _busy,
                          pendingCount: _pendingByOrder[o.id] ?? 0,
                          assignedToMe: o.driverId == me,
                          onOpen: () => _openDetail(o),
                        ),
                      const SizedBox(height: 80),
                    ],
                  );
                }

                return ListView(
                  children: [
                    if (mineAssigned.isNotEmpty) ...[
                      const _SectionHeader('Назначены вам'),
                      for (final o in mineAssigned)
                        _DriverOrderCard(
                          order: o,
                          busy: _busy,
                          pendingCount: _pendingByOrder[o.id] ?? 0,
                          assignedToMe: true,
                          onOpen: () => _openDetail(o),
                          onAck: o.pendingDriverAck ? () => _ack(o) : null,
                          onAccept: () => _accept(o),
                        ),
                    ],
                    if (mineActive.isNotEmpty) ...[
                      const _SectionHeader('В работе'),
                      for (final o in mineActive)
                        _DriverOrderCard(
                          order: o,
                          busy: _busy,
                          pendingCount: _pendingByOrder[o.id] ?? 0,
                          assignedToMe: true,
                          onOpen: () => _openDetail(o),
                          onAck: o.pendingDriverAck ? () => _ack(o) : null,
                          onDeliver: () => _deliver(o),
                        ),
                    ],
                    if (pool.isNotEmpty) ...[
                      const _SectionHeader('Свободные заявки'),
                      for (final o in pool)
                        _DriverOrderCard(
                          order: o,
                          busy: _busy,
                          pendingCount: 0,
                          onOpen: () => _openDetail(o),
                          onClaim: () => _claim(o),
                        ),
                    ],
                    if (mineDone.isNotEmpty) ...[
                      const _SectionHeader('Доставленные'),
                      for (final o in mineDone)
                        _DriverOrderCard(
                          order: o,
                          busy: _busy,
                          pendingCount: _pendingByOrder[o.id] ?? 0,
                          assignedToMe: true,
                          onOpen: () => _openDetail(o),
                          // Д5: оплату можно внести и после доставки.
                          onRecordPayment:
                              o.isIndividual && o.paymentStatus != 'paid'
                                  ? () => _recordPayment(o)
                                  : null,
                        ),
                    ],
                    const SizedBox(height: 80),
                  ],
                );
              },
            ),
          ),
        ),
      ],
    );
  }
}

class _SectionHeader extends StatelessWidget {
  const _SectionHeader(this.title);

  final String title;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 4),
      child: Text(title, style: Theme.of(context).textTheme.titleMedium),
    );
  }
}

/// Плашка «Отгрузка разрешена» / «Ждём оплату» на карточке списка
/// (правки 2026-07-25): зелёная #10B981 или красная — по shipment_allowed.
class _ShipmentBadge extends StatelessWidget {
  const _ShipmentBadge({required this.allowed});

  final bool allowed;

  static const _green = Color(0xFF10B981);
  static const _red = Color(0xFFDC2626);

  @override
  Widget build(BuildContext context) {
    final color = allowed ? _green : _red;
    return Container(
      margin: const EdgeInsets.only(top: 6),
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(6),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(
            allowed ? Icons.check_circle_outline : Icons.hourglass_top,
            size: 14,
            color: color,
          ),
          const SizedBox(width: 4),
          Text(
            allowed ? 'Отгрузка разрешена' : 'Ждём оплату',
            style: TextStyle(
              fontSize: 12,
              fontWeight: FontWeight.w600,
              color: color,
            ),
          ),
        ],
      ),
    );
  }
}

class _DriverOrderCard extends StatelessWidget {
  const _DriverOrderCard({
    required this.order,
    required this.busy,
    required this.pendingCount,
    this.assignedToMe = false,
    this.onOpen,
    this.onClaim,
    this.onDeliver,
    this.onAccept,
    this.onAck,
    this.onRecordPayment,
  });

  final Order order;
  final bool busy;
  final int pendingCount; // число офлайн-действий в очереди для этой заявки
  final bool assignedToMe;
  final VoidCallback? onOpen; // тап по карточке → полная деталка
  final VoidCallback? onClaim;
  final VoidCallback? onDeliver;
  final VoidCallback? onAccept;
  final VoidCallback? onAck;
  final VoidCallback? onRecordPayment;

  @override
  Widget build(BuildContext context) {
    // Деньги показываем только по физлицам (Д5: у юрлиц водитель денег не видит).
    final showMoney = order.isIndividual;
    final amount = order.finalAmount ?? order.expectedAmount;

    return Card(
      margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
      clipBehavior: Clip.antiAlias,
      // Тап по карточке → полная деталка заявки (контакт приёмки,
      // комментарии, ТТН) — раньше карточка была «мёртвой».
      child: InkWell(
          onTap: onOpen,
          child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                // Оранжевый «!» — водитель ещё не подтвердил комментарий
                // (правки 2026-07-25); виден и на доставленных/отменённых.
                if (order.needsCommentAck)
                  const Padding(
                    padding: EdgeInsets.only(right: 4),
                    child: Text(
                      '!',
                      style: TextStyle(
                        color: Color(0xFFF59E0B),
                        fontWeight: FontWeight.w800,
                        fontSize: 16,
                      ),
                    ),
                  ),
                // Заголовок = заказчик (юрлицо/клиент), не топливо
                // (правки 2026-08-26): водителю важно, к кому он едет.
                Expanded(
                  child: Text(
                    '№${order.orderNumber} — '
                    '${order.buyerName?.isNotEmpty == true ? order.buyerName : 'Заказчик не указан'}',
                    style: const TextStyle(fontWeight: FontWeight.w600),
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
                if (pendingCount > 0)
                  Padding(
                    padding: const EdgeInsets.only(right: 6),
                    child: Tooltip(
                      message: 'Не синхронизировано: $pendingCount',
                      child: const Icon(Icons.cloud_off,
                          size: 16, color: Color(0xFFD97706)),
                    ),
                  ),
                Container(
                  padding:
                      const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                  decoration: BoxDecoration(
                    color: Color(orderStatusColors[order.status] ?? 0xFF6B7280)
                        .withValues(alpha: 0.12),
                    borderRadius: BorderRadius.circular(12),
                  ),
                  child: Text(
                    orderStatusLabel(order.status),
                    style: TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w600,
                      color:
                          Color(orderStatusColors[order.status] ?? 0xFF6B7280),
                    ),
                  ),
                ),
              ],
            ),
            // Плашка отгрузки (правки 2026-07-25, уточнено 2026-08-12):
            // только по ВЗЯТЫМ заявкам — на бирже «Свободные заявки» она лишняя
            // (водитель ещё не везёт этот груз и красный бейдж только пугает).
            if (order.driverId != null &&
                order.status != 'delivered' &&
                order.status != 'cancelled')
              _ShipmentBadge(allowed: order.shipmentAllowed),
            // «Назначена вам» — заявку создал админ уже с водителем;
            // брать её из пула не нужно, достаточно подтвердить.
            if (assignedToMe && order.status == 'new')
              Container(
                margin: const EdgeInsets.only(top: 6),
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                decoration: BoxDecoration(
                  color: const Color(0xFF3B82F6).withValues(alpha: 0.12),
                  borderRadius: BorderRadius.circular(6),
                ),
                child: const Text('Назначена вам',
                    style: TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w600,
                      color: Color(0xFF3B82F6),
                    )),
              ),
            const SizedBox(height: 4),
            // Топливо + объём — вторичной строкой под заказчиком.
            Text(
              '${FuelCatalog.label(order.fuelType)}, '
              '${order.volumeRequested.toStringAsFixed(0)} л',
              style: Theme.of(context).textTheme.bodySmall,
            ),
            Text(order.addressLabel),
            if (order.desiredDate != null)
              Text(
                  'Желаемая дата: ${order.desiredDate!.day}.${order.desiredDate!.month}.${order.desiredDate!.year}',
                  style: Theme.of(context).textTheme.bodySmall),
            if (showMoney && amount != null)
              Text('К оплате: ${amount.toStringAsFixed(0)} ₽',
                  style: Theme.of(context).textTheme.bodySmall),
            if (order.managerComment?.isNotEmpty == true)
              Text('Менеджер: ${order.managerComment}',
                  style: Theme.of(context).textTheme.bodySmall),
            if (order.pendingDriverAck)
              Container(
                margin: const EdgeInsets.only(top: 8),
                padding: const EdgeInsets.all(8),
                decoration: BoxDecoration(
                  color: Colors.orange.withValues(alpha: 0.15),
                  borderRadius: BorderRadius.circular(8),
                ),
                child: Row(
                  children: [
                    const Icon(Icons.warning_amber, size: 18, color: Colors.orange),
                    const SizedBox(width: 8),
                    const Expanded(child: Text('Менеджер изменил заявку')),
                    TextButton(
                      onPressed: busy ? null : onAck,
                      child: const Text('Ознакомлен'),
                    ),
                  ],
                ),
              ),
            if (onClaim != null ||
                onDeliver != null ||
                onAccept != null ||
                onRecordPayment != null)
              Align(
                alignment: Alignment.centerRight,
                child: Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: switch ((onClaim, onAccept, onDeliver)) {
                    (final claim?, _, _) => FilledButton.icon(
                        onPressed: busy ? null : claim,
                        icon: const Icon(Icons.front_hand, size: 18),
                        label: const Text('Взять заявку'),
                      ),
                    (_, final accept?, _) => FilledButton.icon(
                        onPressed: busy ? null : accept,
                        icon: const Icon(Icons.check, size: 18),
                        label: const Text('Принять'),
                      ),
                    (_, _, final deliver?) => FilledButton.icon(
                        onPressed: busy ? null : deliver,
                        icon: const Icon(Icons.local_shipping, size: 18),
                        label: const Text('Доставлена'),
                      ),
                    _ => OutlinedButton.icon(
                        onPressed: busy ? null : onRecordPayment,
                        icon: const Icon(Icons.payments_outlined, size: 18),
                        label: const Text('Принять оплату'),
                      ),
                  },
                ),
              ),
          ],
        ),
      )),
    );
  }
}
