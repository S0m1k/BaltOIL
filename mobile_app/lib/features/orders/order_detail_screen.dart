import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/api_client.dart';
import '../../core/theme.dart';
import '../auth/auth_repository.dart';
import '../common/copyable_phone.dart';
import '../organizations/organizations_repository.dart';
import 'delivery_dialog.dart';
import 'order_create_screen.dart';
import 'order_audit_section.dart';
import 'order_edit_rules.dart';
import 'order_list_rules.dart';
import '../transport/transport_create_screen.dart';
import '../transport/transport_delivery_dialog.dart';
import '../transport/transport_models.dart';
import '../transport/transport_repository.dart';
import 'order_models.dart';
import 'orders_repository.dart';

// ---------------------------------------------------------------------------
// Constants mirrored from web frontend
// ---------------------------------------------------------------------------

const _kPaymentLabels = <String, String>{
  'prepaid': 'Предоплата',
  'on_delivery': 'По факту (при прибытии)',
  'trade_credit': 'Товарный кредит',
  'postpaid': 'Постоплата (по счёту)',
  'debt': 'В долг',
};

// Единый счёт (веб 4710): исторические preliminary/final тоже показываем «Счёт».
const _kDocTypeLabels = <String, String>{
  'invoice': 'Счёт',
  'invoice_preliminary': 'Счёт',
  'invoice_final': 'Счёт',
  'ttn': 'ТТН',
  'upd': 'УПД',
  'poa': 'Доверенность',
};

const _kDocStatusLabels = <String, String>{
  'draft': 'Черновик',
  'ready': 'Готов',
  'sent': 'Отправлен',
  'cancelled': 'Аннулирован',
};

const _kChangedFieldLabels = <String, String>{
  'desired_date': 'дата',
  'volume': 'объём',
  'fuel_type': 'топливо',
  'address': 'адрес',
  'comment': 'комментарий',
  'driver': 'водитель',
  'amount': 'сумма',
};

const _kRoleLabels = <String, String>{
  'admin': 'Админ',
  'manager': 'Менеджер',
  'driver': 'Водитель',
  'client': 'Клиент',
};

// ---------------------------------------------------------------------------
// OrderDetailScreen
// ---------------------------------------------------------------------------

class OrderDetailScreen extends StatefulWidget {
  const OrderDetailScreen({
    super.key,
    required this.orderId,
    required this.user,
  });

  final String orderId;
  final CurrentUser user;

  @override
  State<OrderDetailScreen> createState() => _OrderDetailScreenState();
}

class _OrderDetailScreenState extends State<OrderDetailScreen> {
  late Future<OrderDetail> _future;
  Future<List<OrderDocument>>? _docsFuture;
  bool _busy = false;

  /// Справочник водителей для строки «Водитель: ФИО» (правки 2026-07-25) —
  /// staff-only, грузится один раз при открытии детали.
  List<UserBrief>? _drivers;

  bool get _isStaff =>
      widget.user.role == 'manager' || widget.user.role == 'admin';
  bool get _isClient => widget.user.role == 'client';

  /// Детали перевозки (ТЗ 09.2026) — грузятся только для order_kind=transport.
  /// Блок 2 бэкенд отдаёт лишь staff, у водителя финансы приходят пустыми.
  TransportDetail? _transport;

  // Документы видны staff и клиенту, но только для НЕ-физлиц (веб 4662):
  // order_kind != 'individual'. Загружаются после получения детали.
  bool _docsAllowed(OrderDetail o) =>
      (_isStaff || _isClient) &&
      o.orderKind != 'individual' &&
      // У перевозки счетов и накладных нет — блок документов пуст (ТЗ 09.2026).
      !o.isTransport;

  @override
  void initState() {
    super.initState();
    _load();
    if (_isStaff) {
      // ФИО водителя в карточке (2026-07-25); ошибка не критична —
      // останется фолбэк из первых символов id.
      AuthRepository.instance
          .listByRole('driver')
          .then((list) {
            if (mounted) setState(() => _drivers = list);
          })
          .catchError((_) {});
    }
  }

  /// ФИО водителя по id из справочника; фолбэк — первые 8 символов id.
  String _driverName(String driverId) {
    final hit = _drivers?.where((d) => d.id == driverId).firstOrNull;
    if (hit != null && hit.fullName.isNotEmpty) return hit.fullName;
    return driverId.length > 8 ? driverId.substring(0, 8) : driverId;
  }

  void _load() {
    final f = OrdersRepository.instance.getDetail(widget.orderId);
    setState(() {
      _future = f;
    });
    // Документы грузим после детали — их видимость зависит от order_kind.
    f
        .then((order) {
          if (!mounted) return;
          if (_docsAllowed(order)) {
            setState(() {
              _docsFuture = OrdersRepository.instance.listDocuments(
                widget.orderId,
              );
            });
          }
          // Перевозка: маршрут, количество и дата приходят отдельным запросом.
          if (order.isTransport) {
            TransportRepository.instance
                .getDetail(widget.orderId)
                .then((d) {
                  if (mounted) setState(() => _transport = d);
                })
                .catchError((_) {});
          }
        })
        .catchError((_) {});
  }

  void _reload() => _load();

  void _snack(String message) {
    if (!mounted) return;
    ScaffoldMessenger.of(
      context,
    ).showSnackBar(SnackBar(content: Text(message)));
  }

  Future<void> _run(Future<void> Function() action) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      await action();
    } on Exception catch (e) {
      if (mounted) _snack(apiErrorMessage(e));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  // ── Actions ──────────────────────────────────────────────────────────────

  Future<void> _approve(OrderDetail order) => _run(() async {
    await OrdersRepository.instance.transition(
      order.id,
      'new',
      comment: 'Заявка согласована менеджером',
    );
    _reload();
  });

  // ── Inline-правки (веб _editPencil* / promptEditOrderField) ──────────────
  // Матрица прав — order_edit_rules.dart: админ правит и закрытые заявки
  // (кроме объёма и топлива, CRM-39), водитель — контакт, адрес и
  // комментарии назначенной ему заявки (CRM-45).
  bool _can(OrderDetail o, String field) => canEditOrderField(
    field,
    role: widget.user.role,
    userId: widget.user.id,
    status: o.status,
    clientId: o.clientId,
    driverId: o.driverId,
  );

  /// Колбэк карандаша: null — карандаш не рисуется.
  VoidCallback? _editIf(OrderDetail o, String field, VoidCallback action) =>
      _can(o, field) ? action : null;

  Future<void> _patchAndReload(String id, Map<String, dynamic> body) =>
      _run(() async {
        await OrdersRepository.instance.patch(id, body);
        _snack('Заявка обновлена');
        _reload();
      });

  /// Правка простого числового/текстового поля (объём, адрес, стоимость).
  Future<void> _editField(
    OrderDetail o, {
    required String title,
    required String field,
    required String initial,
    bool number = false,
    bool clearable = false,
    bool multiline = false,
    String? hint,
  }) async {
    final ctrl = TextEditingController(text: initial);
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(title),
        content: TextField(
          controller: ctrl,
          autofocus: true,
          keyboardType: number
              ? const TextInputType.numberWithOptions(decimal: true)
              : (multiline ? TextInputType.multiline : TextInputType.text),
          minLines: multiline ? 3 : 1,
          maxLines: multiline ? 6 : 1,
          decoration: InputDecoration(
            hintText: hint,
            helperText: clearable ? 'Пустое поле очистит значение' : null,
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Отмена'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Сохранить'),
          ),
        ],
      ),
    );
    if (ok != true) return;
    final raw = ctrl.text.trim();
    dynamic value;
    if (number) {
      final v = double.tryParse(raw.replaceAll(',', '.'));
      if (v == null || v < 0) {
        _snack('Некорректное число');
        return;
      }
      if (field == 'volume_requested' && v <= 0) {
        _snack('Укажите объём');
        return;
      }
      value = v;
    } else {
      if (raw.isEmpty && !clearable) {
        _snack('Укажите значение');
        return;
      }
      value = raw;
    }
    await _patchAndReload(o.id, {field: value});
  }

  /// Комментарий клиента или менеджера (CRM-39/45): staff и водитель,
  /// пустое поле очищает комментарий.
  Future<void> _editComment(OrderDetail o, {required bool manager}) =>
      _editField(
        o,
        title: manager
            ? 'Комментарий менеджера (внутренний)'
            : 'Комментарий клиента',
        field: manager ? 'manager_comment' : 'client_comment',
        initial: (manager ? o.managerComment : o.clientComment) ?? '',
        clearable: true,
        multiline: true,
        hint: manager
            ? 'Видят водитель и сотрудники, клиент — нет'
            : 'Виден всем участникам заявки',
      );

  /// Контакт приёмки (CRM-45): имя и телефон одной формой. Сохраняется и в
  /// справочник объектов организации — следующая заявка подставит его сама.
  Future<void> _editContact(OrderDetail o) async {
    final nameCtrl = TextEditingController(text: o.contactPersonName ?? '');
    final phoneCtrl = TextEditingController(text: o.contactPersonPhone ?? '');
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Контакт для приёмки'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            TextField(
              controller: nameCtrl,
              autofocus: true,
              maxLength: 120,
              textCapitalization: TextCapitalization.words,
              decoration: const InputDecoration(
                labelText: 'Имя',
                hintText: 'ФИО принимающего',
              ),
            ),
            TextField(
              controller: phoneCtrl,
              maxLength: 20,
              keyboardType: TextInputType.phone,
              decoration: const InputDecoration(
                labelText: 'Телефон',
                hintText: '+7 999 000 00 00',
                helperText: 'Пустое поле очистит значение',
              ),
            ),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Отмена'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Сохранить'),
          ),
        ],
      ),
    );
    if (ok != true) return;
    final body = <String, dynamic>{};
    final name = nameCtrl.text.trim();
    final phone = phoneCtrl.text.trim();
    if (name != (o.contactPersonName ?? '')) body['contact_person_name'] = name;
    if (phone != (o.contactPersonPhone ?? '')) {
      body['contact_person_phone'] = phone;
    }
    if (body.isEmpty) return;
    await _patchAndReload(o.id, body);
  }

  /// Стоимость доставки с кнопкой «Добавить НДС» (правки 2026-09-28):
  /// одноразово ×1,22; после нажатия кнопка гаснет до ручной правки поля,
  /// чтобы НДС не начислили дважды.
  Future<void> _editDeliveryCost(OrderDetail o) async {
    final ctrl = TextEditingController(
      text: o.deliveryCost != null
          ? formatDeliveryCostInput(o.deliveryCost!)
          : '',
    );
    var vatAdded = false;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setD) => AlertDialog(
          title: const Text('Стоимость доставки'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              TextField(
                controller: ctrl,
                autofocus: true,
                keyboardType: const TextInputType.numberWithOptions(
                  decimal: true,
                ),
                onChanged: (_) {
                  if (vatAdded) setD(() => vatAdded = false);
                },
                decoration: const InputDecoration(
                  hintText: '0',
                  suffixText: '₽',
                  helperText:
                      'Например, при переадресации на 2 адреса. Сумма '
                      'заявки пересчитается, счёт перевыпустится с тем же '
                      'номером.',
                  helperMaxLines: 3,
                ),
              ),
              const SizedBox(height: 8),
              Align(
                alignment: Alignment.centerLeft,
                child: OutlinedButton(
                  onPressed: vatAdded
                      ? null
                      : () {
                          final next = withDeliveryVat(ctrl.text);
                          if (next == null) {
                            _snack('Сначала укажите стоимость доставки');
                            return;
                          }
                          ctrl.text = formatDeliveryCostInput(next);
                          setD(() => vatAdded = true);
                        },
                  child: Text(
                    vatAdded
                        ? 'НДС $kDeliveryVatPercent% добавлен'
                        : 'Добавить НДС',
                  ),
                ),
              ),
            ],
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('Отмена'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('Сохранить'),
            ),
          ],
        ),
      ),
    );
    if (ok != true) return;
    final raw = ctrl.text.trim();
    final v = raw.isEmpty ? 0.0 : double.tryParse(raw.replaceAll(',', '.'));
    if (v == null || v < 0) {
      _snack('Некорректное число');
      return;
    }
    await _patchAndReload(o.id, {'delivery_cost': v});
  }

  /// Правка стоимости топлива: бэк хранит бандл expected_amount = топливо+доставка.
  Future<void> _editFuelCost(OrderDetail o) async {
    final fuel = o.expectedAmount == null
        ? ''
        : (o.expectedAmount! - (o.deliveryCost ?? 0)).toStringAsFixed(0);
    final ctrl = TextEditingController(text: fuel);
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Стоимость топлива'),
        content: TextField(
          controller: ctrl,
          autofocus: true,
          keyboardType: const TextInputType.numberWithOptions(decimal: true),
          decoration: InputDecoration(
            hintText: '0',
            helperText:
                'Без доставки (${_fmtNum(o.deliveryCost ?? 0)} ₽). Счёт '
                'перевыпустится с тем же номером.',
            helperMaxLines: 3,
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Отмена'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Сохранить'),
          ),
        ],
      ),
    );
    if (ok != true) return;
    final v = double.tryParse(ctrl.text.trim().replaceAll(',', '.'));
    if (v == null || v < 0) {
      _snack('Некорректное число');
      return;
    }
    await _patchAndReload(o.id, {'expected_amount': v + (o.deliveryCost ?? 0)});
  }

  Future<void> _editDesiredDate(OrderDetail o) async {
    final picked = await showDatePicker(
      context: context,
      initialDate: o.desiredDate ?? DateTime.now().add(const Duration(days: 1)),
      firstDate: DateTime.now().subtract(const Duration(days: 1)),
      lastDate: DateTime.now().add(const Duration(days: 90)),
    );
    if (picked == null) return;
    await _patchAndReload(o.id, {
      'desired_date': picked.toIso8601String().substring(0, 10),
    });
  }

  Future<void> _editFuelType(OrderDetail o) async {
    List<FuelType> fuels;
    try {
      fuels = await OrdersRepository.instance.fuelTypes();
    } on Object catch (e) {
      _snack(apiErrorMessage(e));
      return;
    }
    if (!mounted) return;
    String sel = o.fuelType;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setD) => AlertDialog(
          title: const Text('Изменить вид топлива'),
          content: DropdownButtonFormField<String>(
            initialValue: fuels.any((f) => f.code == sel) ? sel : null,
            isExpanded: true,
            items: [
              for (final f in fuels)
                DropdownMenuItem(value: f.code, child: Text(f.label)),
            ],
            onChanged: (v) => setD(() => sel = v ?? sel),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('Отмена'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('Сохранить'),
            ),
          ],
        ),
      ),
    );
    if (ok != true) return;
    await _patchAndReload(o.id, {'fuel_type': sel});
  }

  /// Смена заказчика (веб promptEditOrderOrganization): организации клиента.
  Future<void> _changeCustomer(OrderDetail o) async {
    if (o.clientId == null) return;
    List<Organization> orgs;
    try {
      orgs = await OrganizationsRepository.instance.list(
        userId: _isStaff ? o.clientId : null,
      );
    } on Object catch (e) {
      _snack(apiErrorMessage(e));
      return;
    }
    if (!mounted) return;
    String? sel = o.organizationId;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setD) => AlertDialog(
          title: Text('Сменить заказчика · ${o.orderNumber}'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              DropdownButtonFormField<String?>(
                initialValue: orgs.any((org) => org.id == sel) ? sel : null,
                isExpanded: true,
                items: [
                  const DropdownMenuItem<String?>(
                    value: null,
                    child: Text('Физлицо'),
                  ),
                  for (final org in orgs)
                    DropdownMenuItem<String?>(
                      value: org.id,
                      child: Text(
                        org.inn == null
                            ? org.companyName
                            : '${org.companyName} (ИНН ${org.inn})',
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                ],
                onChanged: (v) => setD(() => sel = v),
              ),
              if (orgs.isEmpty)
                const Padding(
                  padding: EdgeInsets.only(top: 8),
                  child: Text(
                    'У клиента нет организаций — доступно только «Физлицо».',
                    style: TextStyle(fontSize: 11),
                  ),
                ),
            ],
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('Отмена'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('Сохранить'),
            ),
          ],
        ),
      ),
    );
    if (ok != true) return;
    await _patchAndReload(o.id, {'organization_id': sel});
  }

  Future<void> _cancelOrder(OrderDetail order) async {
    final commentCtrl = TextEditingController();
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Отменить заявку'),
        content: TextField(
          controller: commentCtrl,
          decoration: const InputDecoration(
            labelText: 'Причина отмены (необязательно)',
            border: OutlineInputBorder(),
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: const Text('Нет'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(ctx).pop(true),
            child: const Text('Отменить'),
          ),
        ],
      ),
    );
    if (confirmed != true) return;
    await _run(() async {
      await OrdersRepository.instance.transition(
        order.id,
        'cancelled',
        comment: commentCtrl.text.isNotEmpty ? commentCtrl.text : null,
      );
      _reload();
    });
  }

  Future<void> _reschedule(OrderDetail order) async {
    DateTime? picked;
    final now = DateTime.now();
    picked = await showDatePicker(
      context: context,
      initialDate: order.desiredDate ?? now,
      firstDate: now,
      lastDate: now.add(const Duration(days: 365)),
      helpText: 'Выберите новую дату',
    );
    if (picked == null) return;
    await _run(() async {
      await OrdersRepository.instance.reschedule(order.id, desiredDate: picked);
      _reload();
    });
  }

  Future<void> _recordPaymentManager(OrderDetail order) async {
    final debtAmount = order.debtAmount;
    final amountCtrl = TextEditingController(
      text: paymentAmountPrefill(debtAmount),
    );
    String method = 'cash';
    const methodLabels = {
      'cash': 'Наличные',
      'card': 'Карта',
      'bank_transfer': 'Банковский перевод',
    };
    final confirmed = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setDialogState) => AlertDialog(
          title: const Text('Зафиксировать оплату'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              if (debtAmount > 0)
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(10),
                  margin: const EdgeInsets.only(bottom: 16),
                  decoration: BoxDecoration(
                    color: const Color(0xFFD97706).withValues(alpha: 0.12),
                    borderRadius: BorderRadius.circular(8),
                  ),
                  child: Text(
                    'Долг: ${debtAmount.toStringAsFixed(2)} ₽',
                    textAlign: TextAlign.center,
                    style: const TextStyle(
                      color: Color(0xFFD97706),
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
              TextField(
                controller: amountCtrl,
                keyboardType: TextInputType.number,
                decoration: const InputDecoration(
                  labelText: 'Сумма, ₽ *',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 12),
              DropdownButtonFormField<String>(
                initialValue: method,
                items: [
                  for (final e in methodLabels.entries)
                    DropdownMenuItem(value: e.key, child: Text(e.value)),
                ],
                onChanged: (v) => setDialogState(() => method = v ?? 'cash'),
                decoration: const InputDecoration(
                  labelText: 'Метод оплаты *',
                  border: OutlineInputBorder(),
                ),
              ),
            ],
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.of(ctx).pop(false),
              child: const Text('Отмена'),
            ),
            FilledButton(
              onPressed: () => Navigator.of(ctx).pop(true),
              child: const Text('Зафиксировать'),
            ),
          ],
        ),
      ),
    );
    if (confirmed != true) return;
    final amount = double.tryParse(amountCtrl.text.replaceAll(',', '.'));
    if (amount == null || amount <= 0) {
      _snack('Некорректная сумма — оплата не записана');
      return;
    }
    await _run(() async {
      await OrdersRepository.instance.recordPaymentManager(
        orderId: order.id,
        amount: amount,
        method: method,
      );
      _snack('Оплата зафиксирована');
      _reload();
    });
  }

  /// Менеджер/админ: переключить режим отгрузки (правки 2026-07-25).
  Future<void> _setShipment(OrderDetail order, String mode) => _run(() async {
    await OrdersRepository.instance.setShipment(order.id, mode);
    _snack('Режим отгрузки обновлён');
    _reload();
  });

  /// Водитель: подтвердить, что видел комментарий (правки 2026-07-25).
  Future<void> _driverAckComment(OrderDetail order) => _run(() async {
    await OrdersRepository.instance.ackComment(order.id);
    _snack('Комментарий подтверждён');
    _reload();
  });

  // Driver actions (reusing same repo calls as driver_orders_screen)

  Future<void> _driverClaim(OrderDetail order) => _run(() async {
    await OrdersRepository.instance.claim(order.id);
    _snack('Заявка №${order.orderNumber} принята');
    _reload();
  });

  Future<void> _driverAccept(OrderDetail order) => _run(() async {
    await OrdersRepository.instance.accept(order.id);
    _snack('Заявка принята');
    _reload();
  });

  Future<void> _driverAck(OrderDetail order) => _run(() async {
    await OrdersRepository.instance.ackChanges(order.id);
    _snack('Изменения подтверждены');
    _reload();
  });

  /// CRM-38: то же единое окно, что и в списке водителя (delivery_dialog.dart):
  /// литры, ёмкость/счётчик и — для физлица — полученная сумма со способом
  /// оплаты. Отправку делает сам диалог.
  Future<void> _driverDeliver(OrderDetail order) async {
    if (_busy) return;
    // Перевозка (ТЗ 09.2026): своё окно — маршрут и дата вместо литров и денег.
    if (order.isTransport) return _driverDeliverTransport(order);
    setState(() => _busy = true);
    DeliveryResult? res;
    try {
      res = await showDeliveryDialog(
        context,
        orderId: order.id,
        orderNumber: order.orderNumber,
        requestedVolume: order.volumeRequested,
        fuelType: order.fuelType,
        // Д5: у юрлиц водитель денег не видит.
        collectPayment: order.isIndividual,
        expectedAmount: order.finalAmount ?? order.expectedAmount,
      );
    } finally {
      if (mounted) setState(() => _busy = false);
    }
    if (!mounted || res == null) return;
    final warning = res.warning;
    if (warning != null) _snack(warning);
    _snack(
      res.paymentRecorded
          ? 'Доставлена, оплата зафиксирована'
          : 'Статус изменён → Доставлена',
    );
    _reload();
  }

  /// Перевозка: подтверждение маршрута и даты (ТЗ 09.2026, п. 3).
  Future<void> _driverDeliverTransport(OrderDetail order) async {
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

  // ── Build ─────────────────────────────────────────────────────────────────

  @override
  Widget build(BuildContext context) {
    final c = context.colors;
    return Scaffold(
      backgroundColor: c.bg,
      appBar: AppBar(
        backgroundColor: c.bg,
        title: const Text('Заявка'),
        actions: [
          IconButton(
            icon: const Icon(Icons.refresh),
            tooltip: 'Обновить',
            onPressed: _busy ? null : _reload,
          ),
        ],
      ),
      body: FutureBuilder<OrderDetail>(
        future: _future,
        builder: (context, snap) {
          if (snap.connectionState != ConnectionState.done) {
            return const Center(child: CircularProgressIndicator());
          }
          if (snap.hasError) {
            return Center(
              child: Padding(
                padding: const EdgeInsets.all(24),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(
                      apiErrorMessage(snap.error!),
                      textAlign: TextAlign.center,
                      style: TextStyle(color: c.red),
                    ),
                    const SizedBox(height: 16),
                    OutlinedButton(
                      onPressed: _reload,
                      child: const Text('Повторить'),
                    ),
                  ],
                ),
              ),
            );
          }
          final order = snap.data!;
          return _buildBody(context, order, c);
        },
      ),
    );
  }

  Widget _buildBody(BuildContext context, OrderDetail order, AppColors c) {
    return RefreshIndicator(
      onRefresh: () async => _reload(),
      child: ListView(
        padding: const EdgeInsets.fromLTRB(12, 12, 12, 80),
        children: [
          _buildHeader(context, order, c),
          const SizedBox(height: 12),
          _buildDetailsGrid(context, order, c),
          // Комментарий для водителя (правки 2026-07-25): янтарный блок
          // с кнопкой подтверждения, пока водитель не нажал «увидел».
          if (_driverAckNeeded(order)) ...[
            const SizedBox(height: 12),
            _buildCommentAckBlock(context, order, c),
          ],
          // Перевозка: маршрут и служебный блок вместо оплаты (ТЗ 09.2026).
          if (order.isTransport) ...[
            const SizedBox(height: 12),
            _buildTransportBlock(context, order, c),
          ] else ...[
            const SizedBox(height: 12),
            _buildPaymentSummary(context, order, c),
          ],
          // Блок «Отгрузка» для staff (правки 2026-07-25).
          if (_isStaff) ...[
            const SizedBox(height: 12),
            _buildShipmentBlock(context, order, c),
          ],
          const SizedBox(height: 12),
          _buildActionBar(context, order, c),
          const SizedBox(height: 16),
          _buildTimeline(context, order, c),
          // CRM-44: поимённый журнал действий — только админу.
          if (widget.user.role == 'admin') ...[
            const SizedBox(height: 16),
            OrderAuditSection(orderId: order.id, revision: order),
          ],
          if (_docsAllowed(order)) ...[
            const SizedBox(height: 16),
            _buildDocuments(context, order, c),
          ],
        ],
      ),
    );
  }

  // ── Header (order number + status chip) ──────────────────────────────────

  Widget _buildHeader(BuildContext context, OrderDetail order, AppColors c) {
    final statusColor = c.statusColor(order.status);
    final label = kStatusLabels[order.status] ?? order.status;
    return Row(
      children: [
        Expanded(
          child: Text(
            'Заявка №${order.orderNumber}',
            style: TextStyle(
              fontSize: 20,
              fontWeight: FontWeight.w700,
              color: c.text,
            ),
          ),
        ),
        _StatusBadge(label: label, color: statusColor),
      ],
    );
  }

  // ── Details grid ─────────────────────────────────────────────────────────

  Widget _buildDetailsGrid(
    BuildContext context,
    OrderDetail order,
    AppColors c,
  ) {
    final isDriver = widget.user.role == 'driver';
    final driverHidesMoney = isDriver && order.orderKind != 'individual';

    final rows = <_DetailRow>[];

    if (_isStaff) {
      rows.add(
        _DetailRow(
          label: 'ID заявки',
          child: _UuidCell(value: order.id, onSnack: _snack),
        ),
      );
      if (order.clientId != null) {
        rows.add(
          _DetailRow(
            label: 'Клиент (ID)',
            child: _UuidCell(value: order.clientId!, onSnack: _snack),
          ),
        );
      }
    }

    // Заказчик — имя организации/клиента, как на вебе (d29807a).
    if (order.buyerName != null || _isStaff) {
      rows.add(
        _DetailRow(
          label: 'Заказчик',
          text: order.buyerName ?? 'Физлицо',
          onEdit: _editIf(
            order,
            'organization_id',
            () => _changeCustomer(order),
          ),
        ),
      );
    }

    rows.add(
      _DetailRow(
        label: 'Топливо',
        text: FuelCatalog.label(order.fuelType),
        onEdit: _editIf(order, 'fuel_type', () => _editFuelType(order)),
      ),
    );

    rows.add(
      _DetailRow(
        label: 'Объём заказан',
        text: '${_fmtNum(order.volumeRequested)} л',
        onEdit: _editIf(
          order,
          'volume_requested',
          () => _editField(
            order,
            title: 'Изменить объём',
            field: 'volume_requested',
            initial: order.volumeRequested.toStringAsFixed(0),
            number: true,
            hint: 'литры',
          ),
        ),
      ),
    );

    if (order.volumeDelivered != null) {
      rows.add(
        _DetailRow(
          label: 'Объём доставлен',
          text: '${_fmtNum(order.volumeDelivered!)} л',
        ),
      );
    }

    // CRM-37: сотрудник и водитель могут оформить заявку без адреса —
    // тогда вместо пустоты «Адрес уточняется» с карандашом.
    rows.add(
      _DetailRow(
        label: 'Адрес доставки',
        text: order.deliveryAddress.trim().isEmpty
            ? null
            : order.deliveryAddress,
        child: order.deliveryAddress.trim().isEmpty
            ? Text('Адрес уточняется', style: TextStyle(color: c.text3))
            : null,
        onEdit: _editIf(
          order,
          'delivery_address',
          () => _editField(
            order,
            title: 'Изменить адрес доставки',
            field: 'delivery_address',
            initial: order.deliveryAddress,
          ),
        ),
      ),
    );

    if (order.deliveryZoneName != null && order.deliveryZoneName!.isNotEmpty) {
      rows.add(
        _DetailRow(label: 'Зона доставки', text: order.deliveryZoneName!),
      );
    }

    // Стоимость доставки: staff видит/правит даже когда пусто (веб _editPencilStaff).
    if (order.deliveryCost != null || _can(order, 'delivery_cost')) {
      rows.add(
        _DetailRow(
          label: 'Стоимость доставки',
          text: order.deliveryCost != null
              ? '${_fmtNum(order.deliveryCost!)} ₽'
              : '—',
          onEdit: _editIf(
            order,
            'delivery_cost',
            () => _editDeliveryCost(order),
          ),
        ),
      );
    }

    rows.add(
      _DetailRow(
        label: 'Желаемая дата',
        text: order.desiredDate != null ? _fmtDate(order.desiredDate!) : '—',
        onEdit: _editIf(order, 'desired_date', () => _editDesiredDate(order)),
      ),
    );

    // CRM-45: строка есть и у пустого контакта — иначе его нечем добавить.
    final hasContact =
        (order.contactPersonName?.isNotEmpty ?? false) ||
        (order.contactPersonPhone?.isNotEmpty ?? false);
    final canEditContact = _can(order, 'contact_person_name');
    if (hasContact || canEditContact) {
      rows.add(
        _DetailRow(
          label: 'Контакт для приёмки',
          child: hasContact
              ? _ContactCell(
                  name: order.contactPersonName,
                  phone: order.contactPersonPhone,
                  accentColor: c.accent,
                  onSnack: _snack,
                )
              : Text('не указан', style: TextStyle(color: c.text3)),
          onEdit: canEditContact ? () => _editContact(order) : null,
        ),
      );
    }

    if (_isStaff && order.ttnNumber != null) {
      rows.add(
        _DetailRow(
          label: 'Номер ТТН',
          child: Text(
            order.ttnNumber!,
            style: const TextStyle(fontFamily: 'monospace'),
          ),
        ),
      );
    }

    if (!driverHidesMoney && order.paymentType != null) {
      rows.add(
        _DetailRow(
          label: 'Оплата',
          text: _kPaymentLabels[order.paymentType!] ?? order.paymentType!,
        ),
      );
    }

    if (!driverHidesMoney &&
        (order.expectedAmount != null || order.finalAmount != null)) {
      final parts = <String>[];
      if (order.expectedAmount != null) {
        parts.add('Ожидалось: ${_fmtMoney(order.expectedAmount!)} ₽');
      }
      if (order.finalAmount != null) {
        parts.add('Факт: ${_fmtMoney(order.finalAmount!)} ₽');
      }
      rows.add(
        _DetailRow(
          label: 'Суммы',
          text: parts.join('  '),
          // Правка стоимости топлива (без доставки) — например скидка клиенту.
          onEdit: _editIf(order, 'fuel_cost', () => _editFuelCost(order)),
        ),
      );
      // Формула цены — как в вебе (priceFormulaHTML); у перевозки топливной формулы нет.
      final formula = order.isTransport ? null : _priceFormula(order);
      if (formula != null) {
        rows.add(_DetailRow(label: 'Расчёт цены', text: formula));
      }
    }

    if (_isStaff && order.driverId != null) {
      // ФИО водителя (правки 2026-07-25) — из справочника listByRole('driver');
      // пока не загрузился или не нашёлся — первые 8 символов id.
      rows.add(
        _DetailRow(label: 'Водитель', text: _driverName(order.driverId!)),
      );
      rows.add(
        _DetailRow(
          label: 'Водитель (ID)',
          child: _UuidCell(value: order.driverId!, onSnack: _snack),
        ),
      );
    }

    // Комментарии: у водителя до подтверждения показываются в янтарном
    // блоке с кнопкой (правки 2026-07-25) — тут не дублируем.
    final inAckBlock = _driverAckNeeded(order);

    // Пустой комментарий тоже показываем тем, кто может его добавить (CRM-45).
    Widget commentText(String? v) => v?.isNotEmpty == true
        ? Text(v!, style: TextStyle(fontSize: 13, color: c.text))
        : Text('—', style: TextStyle(color: c.text3));

    final canClientComment = _can(order, 'client_comment');
    if (!inAckBlock &&
        (order.clientComment?.isNotEmpty == true || canClientComment)) {
      rows.add(
        _DetailRow(
          label: 'Комментарий клиента',
          child: commentText(order.clientComment),
          onEdit: canClientComment
              ? () => _editComment(order, manager: false)
              : null,
        ),
      );
    }

    final canManagerComment = _can(order, 'manager_comment');
    if (!inAckBlock &&
        !_isClient &&
        (order.managerComment?.isNotEmpty == true || canManagerComment)) {
      rows.add(
        _DetailRow(
          label: 'Комментарий менеджера',
          child: commentText(order.managerComment),
          onEdit: canManagerComment
              ? () => _editComment(order, manager: true)
              : null,
        ),
      );
    }

    if (order.rejectionReason?.isNotEmpty == true) {
      rows.add(
        _DetailRow(
          label: 'Причина отклонения',
          child: Text(order.rejectionReason!, style: TextStyle(color: c.red)),
        ),
      );
    }

    return _Card(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: rows.map((r) => _DetailsGridRow(row: r, colors: c)).toList(),
      ),
    );
  }

  // ── Перевозка (ТЗ 09.2026) ────────────────────────────────────────────────

  /// Маршрут, количество и дата перевозки. Служебный блок («куплено» /
  /// «оплаты») показываем только staff — водителю бэкенд его не отдаёт.
  Widget _buildTransportBlock(
    BuildContext context,
    OrderDetail order,
    AppColors c,
  ) {
    final d = _transport;
    if (d == null) {
      return _Section(
        title: 'Перевозка',
        colors: c,
        child: const Padding(
          padding: EdgeInsets.symmetric(vertical: 8),
          child: Center(
            child: SizedBox(
              width: 18,
              height: 18,
              child: CircularProgressIndicator(strokeWidth: 2),
            ),
          ),
        ),
      );
    }

    String money(double? v) => v == null ? '—' : '$v ₽';
    final rows = <_DetailRow>[
      _DetailRow(label: 'Тип', text: TransportType.label(d.transportType)),
      // Маршрут бэкенд кладёт в адрес доставки как «А → Б», поэтому названия
      // точек видны и без доступа к справочникам.
      _DetailRow(label: 'Маршрут', text: order.deliveryAddress),
      if (d.amountKg != null)
        _DetailRow(label: 'Количество, кг', text: '${d.amountKg}'),
      if (d.amountL != null)
        _DetailRow(label: 'Количество, л', text: '${d.amountL}'),
      _DetailRow(label: 'Дата', text: d.desiredDateText ?? '—'),
    ];

    final financeRows = <_DetailRow>[
      if (d.pricePerKg != null)
        _DetailRow(label: 'Цена, ₽/кг', text: '${d.pricePerKg}'),
      if (d.pricePerL != null)
        _DetailRow(label: 'Цена, ₽/л', text: '${d.pricePerL}'),
      if (d.density != null)
        _DetailRow(label: 'Плотность', text: '${d.density}'),
      if (d.totalAmount != null)
        _DetailRow(label: 'Итого', text: money(d.totalAmount)),
      for (var i = 0; i < d.supplierPayments.length; i++)
        _DetailRow(
          label: 'Поставщику ${i + 1}',
          text:
              '${money(d.supplierPayments[i].amount)}'
              '${d.supplierPayments[i].date != null ? ' от ${d.supplierPayments[i].date}' : ''}',
        ),
      if (d.deliveryPrice != null)
        _DetailRow(label: 'Стоимость доставки', text: money(d.deliveryPrice)),
      if (d.deliveryPrice != null)
        _DetailRow(
          label: 'Оплата получена',
          text: d.deliveryPaid ? 'да' : 'нет',
        ),
      if (d.driverPaymentAmount != null)
        _DetailRow(label: 'Водителю', text: money(d.driverPaymentAmount)),
    ];

    return Column(
      children: [
        _Section(
          title: 'Перевозка',
          colors: c,
          child: Column(
            children: [
              for (final r in rows) _DetailsGridRow(row: r, colors: c),
            ],
          ),
        ),
        if (_isStaff && financeRows.isNotEmpty) ...[
          const SizedBox(height: 12),
          _Section(
            title: 'Финансы перевозки',
            colors: c,
            child: Column(
              children: [
                for (final r in financeRows) _DetailsGridRow(row: r, colors: c),
              ],
            ),
          ),
        ],
        // ТЗ, п. 3: после отправки заявки правятся все поля перевозки.
        if (_isStaff) ...[
          const SizedBox(height: 12),
          Align(
            alignment: Alignment.centerLeft,
            child: OutlinedButton.icon(
              onPressed: () => _editTransport(order),
              icon: const Icon(Icons.edit_outlined, size: 18),
              label: const Text('Изменить перевозку'),
            ),
          ),
        ],
      ],
    );
  }

  Future<void> _editTransport(OrderDetail order) async {
    final changed = await Navigator.of(context).push<bool>(
      MaterialPageRoute(
        builder: (_) =>
            TransportCreateScreen(user: widget.user, orderId: order.id),
      ),
    );
    if (changed == true) _reload();
  }

  // ── Payment summary ───────────────────────────────────────────────────────

  Widget _buildPaymentSummary(
    BuildContext context,
    OrderDetail order,
    AppColors c,
  ) {
    final isDriver = widget.user.role == 'driver';
    if (isDriver && order.orderKind != 'individual') {
      return const SizedBox.shrink();
    }

    final target = order.finalAmount ?? order.expectedAmount;
    final paid = order.paidTotal;
    final debt = order.debtAmount;
    final ps = order.paymentStatus;
    final isPaid = ps == 'paid' || ps == 'overpaid';
    final psLabel = isPaid ? 'Оплачено' : 'Не оплачено';
    final psColor = isPaid ? c.green : c.red;

    final isClient = widget.user.role == 'client';
    final showUnpaidAlert =
        isClient &&
        !isPaid &&
        !order.allowDeliveryUnpaid &&
        order.orderKind != 'ttn_l' &&
        order.status != 'cancelled';

    return _Card(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Wrap(
                  spacing: 18,
                  runSpacing: 4,
                  children: [
                    _MoneyChip(
                      label: 'Ожидается',
                      value: target != null ? '${_fmtMoney(target)} ₽' : '—',
                      colors: c,
                    ),
                    _MoneyChip(
                      label: 'Оплачено',
                      value: '${_fmtMoney(paid)} ₽',
                      valueColor: paid > 0 ? c.green : null,
                      colors: c,
                    ),
                    _MoneyChip(
                      label: 'Долг',
                      value: '${_fmtMoney(debt)} ₽',
                      valueColor: debt > 0 ? c.red : null,
                      colors: c,
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 8),
              Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: 10,
                  vertical: 4,
                ),
                decoration: BoxDecoration(
                  border: Border.all(color: psColor),
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Text(
                  psLabel,
                  style: TextStyle(
                    fontSize: 11,
                    fontWeight: FontWeight.w600,
                    color: psColor,
                  ),
                ),
              ),
            ],
          ),
          if (order.pricingWarning) ...[
            const SizedBox(height: 8),
            Container(
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: c.primary.withValues(alpha: 0.08),
                border: Border.all(color: c.primary),
                borderRadius: BorderRadius.circular(6),
              ),
              child: Row(
                children: [
                  Icon(Icons.warning_rounded, size: 14, color: c.primary),
                  const SizedBox(width: 6),
                  Expanded(
                    child: Text(
                      'Сумма не определена — назначьте тариф для клиента.',
                      style: TextStyle(fontSize: 12, color: c.primary),
                    ),
                  ),
                ],
              ),
            ),
          ],
          if (showUnpaidAlert) ...[
            const SizedBox(height: 8),
            Container(
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: c.red.withValues(alpha: 0.06),
                border: Border.all(color: c.red.withValues(alpha: 0.4)),
                borderRadius: BorderRadius.circular(6),
              ),
              child: Row(
                children: [
                  Icon(Icons.warning_rounded, size: 16, color: c.red),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      'Заявку необходимо оплатить. Свяжитесь с менеджером.',
                      style: TextStyle(
                        fontSize: 13,
                        fontWeight: FontWeight.w500,
                        color: c.red,
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ],
        ],
      ),
    );
  }

  // ── Отгрузка (staff, правки 2026-07-25) ──────────────────────────────────

  static const _kShipGreen = Color(0xFF10B981);

  Widget _buildShipmentBlock(
    BuildContext context,
    OrderDetail order,
    AppColors c,
  ) {
    final allowed = order.shipmentAllowed;
    final color = allowed ? _kShipGreen : c.red;
    final manual = order.shipmentOverride != null;
    return _Section(
      title: 'Отгрузка',
      colors: c,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(
                allowed ? Icons.check_circle_outline : Icons.hourglass_top,
                size: 16,
                color: color,
              ),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  '${allowed ? 'Отгрузка разрешена' : 'Ждём оплату'} '
                  '${manual ? '(вручную)' : '(авто)'}',
                  style: TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w600,
                    color: color,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 10),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              if (order.shipmentOverride != 'allow')
                _ActionBtn(
                  label: 'Разрешить отгрузку',
                  icon: Icons.check,
                  color: _kShipGreen,
                  onTap: _busy ? null : () => _setShipment(order, 'allow'),
                ),
              if (order.shipmentOverride != 'hold')
                _ActionBtn(
                  label: 'Ждём оплату',
                  icon: Icons.front_hand,
                  color: c.red,
                  onTap: _busy ? null : () => _setShipment(order, 'hold'),
                ),
              if (order.shipmentOverride != null)
                _ActionBtn(
                  label: 'Авто',
                  icon: Icons.autorenew,
                  color: c.text2,
                  onTap: _busy ? null : () => _setShipment(order, 'auto'),
                ),
            ],
          ),
        ],
      ),
    );
  }

  // ── Комментарий для водителя (правки 2026-07-25) ─────────────────────────

  static const _kAmber = Color(0xFFF59E0B);

  /// Водителю нужно подтвердить комментарий: есть непустой комментарий
  /// клиента/менеджера и driver_comment_ack_at ещё пуст.
  bool _driverAckNeeded(OrderDetail order) =>
      widget.user.role == 'driver' && order.needsCommentAck;

  Widget _buildCommentAckBlock(
    BuildContext context,
    OrderDetail order,
    AppColors c,
  ) {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: _kAmber.withValues(alpha: 0.10),
        border: Border.all(color: _kAmber),
        borderRadius: BorderRadius.circular(8),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Row(
            children: [
              Icon(Icons.priority_high, size: 16, color: _kAmber),
              SizedBox(width: 6),
              Text(
                'Комментарий к заявке',
                style: TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w700,
                  color: _kAmber,
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          if (order.clientComment?.isNotEmpty == true)
            Padding(
              padding: const EdgeInsets.only(bottom: 4),
              child: Text(
                'Клиент: ${order.clientComment}',
                style: TextStyle(fontSize: 13, color: c.text),
              ),
            ),
          if (order.managerComment?.isNotEmpty == true)
            Padding(
              padding: const EdgeInsets.only(bottom: 4),
              child: Text(
                'Менеджер: ${order.managerComment}',
                style: TextStyle(fontSize: 13, color: c.text),
              ),
            ),
          Align(
            alignment: Alignment.centerRight,
            child: FilledButton.icon(
              style: FilledButton.styleFrom(
                backgroundColor: _kAmber,
                foregroundColor: Colors.white,
              ),
              onPressed: _busy ? null : () => _driverAckComment(order),
              icon: const Icon(Icons.visibility_outlined, size: 16),
              label: const Text('! Комментарий увидел'),
            ),
          ),
        ],
      ),
    );
  }

  // ── Action bar ───────────────────────────────────────────────────────────

  Widget _buildActionBar(BuildContext context, OrderDetail order, AppColors c) {
    final role = widget.user.role;
    final s = order.status;
    final btns = <Widget>[];

    // Ack banner for driver
    Widget? ackBanner;
    if (role == 'driver' && order.pendingDriverAck) {
      final fields = order.pendingChangedFields
          .map((k) => _kChangedFieldLabels[k] ?? k)
          .join(', ');
      final whatText = fields.isNotEmpty ? ' Изменено: $fields.' : '';
      ackBanner = Container(
        margin: const EdgeInsets.only(bottom: 8),
        padding: const EdgeInsets.all(10),
        decoration: BoxDecoration(
          color: c.primary.withValues(alpha: 0.10),
          border: Border.all(color: c.primary),
          borderRadius: BorderRadius.circular(6),
        ),
        child: Row(
          children: [
            Icon(Icons.warning_rounded, size: 16, color: c.primary),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                'Заявка изменена — подтвердите получение изменений.$whatText',
                style: TextStyle(fontSize: 12, color: c.primary),
              ),
            ),
            const SizedBox(width: 8),
            TextButton(
              onPressed: _busy ? null : () => _driverAck(order),
              child: const Text('Подтвердить'),
            ),
          ],
        ),
      );
    }

    // Manager / admin buttons
    if (role == 'manager' || role == 'admin') {
      if (s == 'awaiting_manager') {
        btns.add(
          _ActionBtn(
            label: 'Согласовать',
            icon: Icons.check,
            color: c.green,
            onTap: _busy ? null : () => _approve(order),
          ),
        );
      }
      if (s == 'new' || s == 'accepted' || s == 'awaiting_manager') {
        btns.add(
          _ActionBtn(
            label: 'Отменить',
            icon: Icons.close,
            color: c.red,
            onTap: _busy ? null : () => _cancelOrder(order),
          ),
        );
      }
      if (s == 'new' || s == 'accepted') {
        btns.add(
          _ActionBtn(
            label: 'Перенести',
            icon: Icons.calendar_month,
            color: c.text2,
            onTap: _busy ? null : () => _reschedule(order),
          ),
        );
      }
      // CRM-61: кнопка не пропадает после первой оплаты.
      if (canRecordPayment(s)) {
        btns.add(
          _ActionBtn(
            label: recordPaymentLabel(
              paidTotal: order.paidTotal,
              paymentStatus: order.paymentStatus,
            ),
            icon: Icons.account_balance_wallet_outlined,
            color: c.green,
            onTap: _busy ? null : () => _recordPaymentManager(order),
          ),
        );
      }
      // Дублировать (веб F1, 2026-06-24): открыть форму создания с
      // предзаполненными полями — например, разбить заявку >3000 л на две.
      btns.add(
        _ActionBtn(
          label: 'Дублировать',
          icon: Icons.copy,
          color: c.text2,
          onTap: _busy
              ? null
              : () async {
                  final created = await Navigator.of(context).push<bool>(
                    MaterialPageRoute(
                      builder: (_) => OrderCreateScreen(
                        user: widget.user,
                        duplicateFrom: order,
                      ),
                    ),
                  );
                  if (created == true && mounted) _reload();
                },
        ),
      );
    }

    // Driver buttons
    if (role == 'driver') {
      if (s == 'new' && order.driverId == null) {
        btns.add(
          _ActionBtn(
            label: 'Взять заявку',
            icon: Icons.front_hand,
            color: c.accent,
            onTap: _busy ? null : () => _driverClaim(order),
          ),
        );
      }
      if (s == 'new' && order.driverId == widget.user.id) {
        btns.add(
          _ActionBtn(
            label: 'Принять',
            icon: Icons.check,
            color: c.accent,
            onTap: _busy ? null : () => _driverAccept(order),
          ),
        );
      }
      if (s == 'accepted' && order.driverId == widget.user.id) {
        btns.add(
          _ActionBtn(
            label: 'Доставлена',
            icon: Icons.local_shipping,
            color: c.primary,
            onTap: _busy ? null : () => _driverDeliver(order),
          ),
        );
      }
      if (s == 'new' || s == 'accepted') {
        btns.add(
          _ActionBtn(
            label: 'Перенести дату',
            icon: Icons.calendar_month,
            color: c.text2,
            onTap: _busy ? null : () => _reschedule(order),
          ),
        );
      }
      // Individual: can-deliver hint
      if (order.orderKind == 'individual' && (s == 'new' || s == 'accepted')) {
        final ps = order.paymentStatus;
        final canDeliver =
            (ps == 'paid' || ps == 'overpaid') || order.allowDeliveryUnpaid;
        if (canDeliver) {
          btns.add(
            Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(Icons.check_circle_outline, size: 14, color: c.green),
                const SizedBox(width: 4),
                Text(
                  'Можно доставлять',
                  style: TextStyle(fontSize: 12, color: c.green),
                ),
              ],
            ),
          );
        }
      }
    }

    // Client buttons
    if (role == 'client') {
      if (s == 'awaiting_manager') {
        btns.add(
          Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(Icons.access_time, size: 13, color: c.primary),
              const SizedBox(width: 4),
              Flexible(
                child: Text(
                  'Объём ≥ 3000 л — на согласовании',
                  style: TextStyle(fontSize: 12, color: c.primary),
                ),
              ),
            ],
          ),
        );
      }
      if (s == 'new' || s == 'accepted' || s == 'awaiting_manager') {
        btns.add(
          _ActionBtn(
            label: 'Перенести дату',
            icon: Icons.calendar_month,
            color: c.text2,
            onTap: _busy ? null : () => _reschedule(order),
          ),
        );
      }
      btns.add(
        _ActionBtn(
          label: 'Написать менеджеру',
          icon: Icons.chat_bubble_outline,
          color: c.primary,
          onTap: () => _snack('TODO: открыть чат с менеджером'),
          outlined: true,
        ),
      );
    }

    if (ackBanner == null && btns.isEmpty) {
      return const SizedBox.shrink();
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (ackBanner != null) ackBanner,
        if (btns.isNotEmpty) Wrap(spacing: 8, runSpacing: 8, children: btns),
      ],
    );
  }

  // ── Status timeline ───────────────────────────────────────────────────────

  Widget _buildTimeline(BuildContext context, OrderDetail order, AppColors c) {
    final logs = List<OrderStatusLog>.from(order.statusLogs)
      ..sort((a, b) {
        final ta = a.createdAt;
        final tb = b.createdAt;
        if (ta == null && tb == null) return 0;
        if (ta == null) return 1;
        if (tb == null) return -1;
        return tb.compareTo(ta); // newest first
      });

    return _Section(
      title: 'История статусов',
      colors: c,
      child: logs.isEmpty
          ? Text('Нет записей', style: TextStyle(fontSize: 12, color: c.text3))
          : Column(
              children: logs
                  .map((l) => _TimelineItem(log: l, colors: c))
                  .toList(),
            ),
    );
  }

  // ── Documents (staff only) ────────────────────────────────────────────────

  Widget _buildDocuments(BuildContext context, OrderDetail order, AppColors c) {
    return _Section(
      title: 'Документы',
      colors: c,
      child: FutureBuilder<List<OrderDocument>>(
        future: _docsFuture,
        builder: (context, snap) {
          if (snap.connectionState != ConnectionState.done) {
            return const Padding(
              padding: EdgeInsets.all(8),
              child: Center(child: CircularProgressIndicator()),
            );
          }
          if (snap.hasError) {
            return Text(
              apiErrorMessage(snap.error!),
              style: TextStyle(fontSize: 12, color: c.red),
            );
          }
          final docs = snap.data ?? const [];
          return Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              // Generate invoice bar — единый счёт как на вебе (059de77):
              // вместо предварительного/финального одна кнопка doc_type=invoice.
              Row(
                children: [
                  _SmallBtn(
                    label: 'Выставить счёт',
                    onTap: _busy
                        ? null
                        : () => _generateInvoice(order.id, 'invoice'),
                  ),
                ],
              ),
              const SizedBox(height: 8),
              if (docs.isEmpty)
                Text(
                  'Документов ещё нет',
                  style: TextStyle(fontSize: 12, color: c.text3),
                )
              else
                ...docs.map(
                  (d) => _DocumentRow(
                    doc: d,
                    colors: c,
                    onDownload: () => _snack(
                      'TODO: скачать PDF — '
                      'GET /orders/${order.id}'
                      '/documents/${d.id}/download',
                    ),
                    onSendToChat: d.status == 'ready'
                        ? () => _sendDocToChat(order.id, d.id)
                        : null,
                  ),
                ),
            ],
          );
        },
      ),
    );
  }

  Future<void> _generateInvoice(String orderId, String docType) =>
      _run(() async {
        await OrdersRepository.instance.generateInvoice(orderId, docType);
        _snack('Счёт выставлен');
        setState(() {
          _docsFuture = OrdersRepository.instance.listDocuments(orderId);
        });
      });

  Future<void> _sendDocToChat(String orderId, String docId) => _run(() async {
    await OrdersRepository.instance.sendDocToChat(orderId, docId);
    _snack('Документ отправлен в чат');
    setState(() {
      _docsFuture = OrdersRepository.instance.listDocuments(orderId);
    });
  });
}

// ---------------------------------------------------------------------------
// Small helpers / formatters
// ---------------------------------------------------------------------------

String _fmtDate(DateTime dt) =>
    '${dt.day.toString().padLeft(2, '0')}.${dt.month.toString().padLeft(2, '0')}.${dt.year}';

String _fmtNum(double v) {
  if (v == v.truncateToDouble()) {
    return v
        .toStringAsFixed(0)
        .replaceAllMapped(RegExp(r'(\d)(?=(\d{3})+$)'), (m) => '${m[1]} ');
  }
  return v.toString();
}

String _perLiter(double v, {int maxDecimals = 2}) {
  var s = v.toStringAsFixed(maxDecimals);
  if (maxDecimals > 2) s = s.replaceFirst(RegExp(r'0{1,2}$'), '');
  return s
      .replaceAllMapped(RegExp(r'(\d)(?=(\d{3})+(?=\.))'), (m) => '${m[1]} ')
      .replaceFirst('.', ',');
}

/// «цена/л × литры + доставка = сумма» (веб priceFormulaHTML). Итог заявки
/// считается от цены за литр с доставкой, округлённой до копейки (CRM-27), поэтому
/// запись «цена × литры + доставка» не всегда сходится: тогда показываем точную
/// «цена с доставкой × литры» и топливо/доставку справкой.
String? _priceFormula(OrderDetail o) {
  final amount = o.finalAmount ?? o.expectedAmount;
  final volume = o.finalAmount != null && o.volumeDelivered != null
      ? o.volumeDelivered!
      : o.volumeRequested;
  if (amount == null || volume <= 0) return null;
  final delivery = o.deliveryCost ?? 0;
  final perLiter = (amount - delivery) / volume;
  if (perLiter <= 0) return null;
  final perLiterAll = (amount / volume * 100).round() / 100;
  final rounded = (perLiter * 100).round() / 100;
  final vol = _fmtNum(volume);
  if ((rounded * volume + delivery - amount).abs() <= 0.01) {
    return '${_perLiter(perLiter)} ₽/л × $vol л'
        '${delivery > 0 ? ' + ${_fmtNum(delivery)} ₽ доставка' : ''}'
        ' = ${_fmtMoney(amount)} ₽\n'
        'Цена за литр с учётом доставки: ${_perLiter(perLiterAll)} ₽';
  }
  return '${_perLiter(perLiterAll)} ₽/л × $vol л = ${_fmtMoney(amount)} ₽\n'
      'Цена за литр с доставкой округляется до копейки, от неё считается итог. '
      'В том числе топливо ≈ ${_perLiter(perLiter, maxDecimals: 4)} ₽/л'
      '${delivery > 0 ? ' и доставка ${_fmtNum(delivery)} ₽' : ''}.';
}

String _fmtMoney(double v) => v
    .toStringAsFixed(2)
    .replaceAllMapped(RegExp(r'(\d)(?=(\d{3})+(?=\.))'), (m) => '${m[1]} ');

// ---------------------------------------------------------------------------
// Private reusable widgets
// ---------------------------------------------------------------------------

class _Card extends StatelessWidget {
  const _Card({required this.child});

  final Widget child;

  @override
  Widget build(BuildContext context) {
    final c = context.colors;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: c.bg2,
        border: Border.all(color: c.border),
        borderRadius: BorderRadius.circular(8),
      ),
      child: child,
    );
  }
}

class _Section extends StatelessWidget {
  const _Section({
    required this.title,
    required this.colors,
    required this.child,
  });

  final String title;
  final AppColors colors;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    return _Card(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            title,
            style: TextStyle(
              fontSize: 13,
              fontWeight: FontWeight.w700,
              color: colors.text2,
              letterSpacing: 0.3,
            ),
          ),
          const SizedBox(height: 10),
          child,
        ],
      ),
    );
  }
}

// Detail grid row model
class _DetailRow {
  const _DetailRow({required this.label, this.text, this.child, this.onEdit})
    : assert(text != null || child != null, 'Provide text or child');

  final String label;
  final String? text;
  final Widget? child;

  /// Карандаш-правка (staff): веб _editPencilStaff / _orgEditPencil.
  final VoidCallback? onEdit;
}

class _DetailsGridRow extends StatelessWidget {
  const _DetailsGridRow({required this.row, required this.colors});

  final _DetailRow row;
  final AppColors colors;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 5),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(
            width: 150,
            child: Text(
              row.label,
              style: TextStyle(fontSize: 12, color: colors.text3),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(
            child:
                row.child ??
                Text(
                  row.text!,
                  style: TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w500,
                    color: colors.text,
                  ),
                ),
          ),
          if (row.onEdit != null)
            InkWell(
              onTap: row.onEdit,
              child: Padding(
                padding: const EdgeInsets.only(left: 4),
                child: Icon(Icons.edit, size: 15, color: colors.text3),
              ),
            ),
        ],
      ),
    );
  }
}

class _StatusBadge extends StatelessWidget {
  const _StatusBadge({required this.label, required this.color});

  final String label;
  final Color color;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Text(
        label,
        style: TextStyle(
          fontSize: 12,
          fontWeight: FontWeight.w600,
          color: color,
        ),
      ),
    );
  }
}

class _UuidCell extends StatelessWidget {
  const _UuidCell({required this.value, required this.onSnack});

  final String value;
  final void Function(String) onSnack;

  @override
  Widget build(BuildContext context) {
    final c = context.colors;
    return GestureDetector(
      onTap: () {
        Clipboard.setData(ClipboardData(text: value));
        onSnack('UUID скопирован');
      },
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Flexible(
            child: Text(
              '${value.substring(0, 8)}…',
              style: TextStyle(
                fontSize: 12,
                fontFamily: 'monospace',
                color: c.text2,
              ),
            ),
          ),
          const SizedBox(width: 4),
          Icon(Icons.copy_rounded, size: 13, color: c.text3),
        ],
      ),
    );
  }
}

class _ContactCell extends StatelessWidget {
  const _ContactCell({
    required this.accentColor,
    required this.onSnack,
    this.name,
    this.phone,
  });

  final String? name;
  final String? phone;
  final Color accentColor;
  final void Function(String) onSnack;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: [
        if (name != null && name!.isNotEmpty)
          Text(name!, style: const TextStyle(fontSize: 13)),
        if (phone != null && phone!.isNotEmpty)
          CopyablePhone(
            phone,
            style: TextStyle(fontSize: 13, color: accentColor),
          ),
      ],
    );
  }
}

class _MoneyChip extends StatelessWidget {
  const _MoneyChip({
    required this.label,
    required this.value,
    required this.colors,
    this.valueColor,
  });

  final String label;
  final String value;
  final Color? valueColor;
  final AppColors colors;

  @override
  Widget build(BuildContext context) {
    return RichText(
      text: TextSpan(
        children: [
          TextSpan(
            text: '$label: ',
            style: TextStyle(fontSize: 12, color: colors.text3),
          ),
          TextSpan(
            text: value,
            style: TextStyle(
              fontSize: 12,
              fontWeight: FontWeight.w700,
              color: valueColor ?? colors.text,
            ),
          ),
        ],
      ),
    );
  }
}

class _ActionBtn extends StatelessWidget {
  const _ActionBtn({
    required this.label,
    required this.icon,
    required this.color,
    required this.onTap,
    this.outlined = false,
  });

  final String label;
  final IconData icon;
  final Color color;
  final VoidCallback? onTap;
  final bool outlined;

  @override
  Widget build(BuildContext context) {
    if (outlined) {
      return OutlinedButton.icon(
        onPressed: onTap,
        icon: Icon(icon, size: 16),
        label: Text(label),
        style: OutlinedButton.styleFrom(
          foregroundColor: color,
          side: BorderSide(color: color),
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
          textStyle: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600),
          shape: const StadiumBorder(),
        ),
      );
    }
    return FilledButton.icon(
      onPressed: onTap,
      icon: Icon(icon, size: 16),
      label: Text(label),
      style: FilledButton.styleFrom(
        backgroundColor: color,
        foregroundColor: Colors.white,
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
        textStyle: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600),
        shape: const StadiumBorder(),
      ),
    );
  }
}

class _SmallBtn extends StatelessWidget {
  const _SmallBtn({required this.label, required this.onTap});

  final String label;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return OutlinedButton(
      onPressed: onTap,
      style: OutlinedButton.styleFrom(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
        textStyle: const TextStyle(fontSize: 11, fontWeight: FontWeight.w500),
        minimumSize: Size.zero,
        tapTargetSize: MaterialTapTargetSize.shrinkWrap,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(6)),
      ),
      child: Text(label),
    );
  }
}

class _TimelineItem extends StatelessWidget {
  const _TimelineItem({required this.log, required this.colors});

  final OrderStatusLog log;
  final AppColors colors;

  @override
  Widget build(BuildContext context) {
    final fromLabel = kStatusLabels[log.fromStatus] ?? log.fromStatus ?? '';
    final toLabel = kStatusLabels[log.toStatus] ?? log.toStatus;
    final toColor = colors.statusColor(log.toStatus);
    final roleLabel =
        _kRoleLabels[log.changedByRole] ?? log.changedByRole ?? '';

    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 6),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(
            width: 68,
            child: Text(
              log.createdAt != null
                  ? '${_fmtDate(log.createdAt!)}\n'
                        '${log.createdAt!.hour.toString().padLeft(2, '0')}:'
                        '${log.createdAt!.minute.toString().padLeft(2, '0')}'
                  : '',
              style: TextStyle(fontSize: 10, color: colors.text3, height: 1.4),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Wrap(
                  spacing: 4,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    if (fromLabel.isNotEmpty) ...[
                      Text(
                        fromLabel,
                        style: TextStyle(fontSize: 11, color: colors.text3),
                      ),
                      const Text('→', style: TextStyle(fontSize: 11)),
                    ],
                    _StatusBadge(label: toLabel, color: toColor),
                  ],
                ),
                if (log.comment?.isNotEmpty == true) ...[
                  const SizedBox(height: 2),
                  Text(
                    log.comment!,
                    style: TextStyle(fontSize: 11, color: colors.text2),
                  ),
                ],
              ],
            ),
          ),
          const SizedBox(width: 8),
          Text(
            roleLabel,
            style: TextStyle(
              fontSize: 10,
              color: colors.roleColor(log.changedByRole ?? ''),
            ),
          ),
        ],
      ),
    );
  }
}

class _DocumentRow extends StatelessWidget {
  const _DocumentRow({
    required this.doc,
    required this.colors,
    required this.onDownload,
    this.onSendToChat,
  });

  final OrderDocument doc;
  final AppColors colors;
  final VoidCallback onDownload;
  final VoidCallback? onSendToChat;

  @override
  Widget build(BuildContext context) {
    final typeLabel = _kDocTypeLabels[doc.docType] ?? doc.docType;
    final statusLabel = _kDocStatusLabels[doc.status] ?? doc.status;
    final statusColor = switch (doc.status) {
      'ready' => colors.green,
      'sent' => colors.primary,
      'cancelled' => colors.red,
      _ => colors.text3,
    };
    final canDownload = doc.status == 'ready' || doc.status == 'sent';

    return Container(
      padding: const EdgeInsets.symmetric(vertical: 8),
      decoration: BoxDecoration(
        border: Border(bottom: BorderSide(color: colors.border)),
      ),
      child: Row(
        children: [
          Icon(Icons.description_outlined, size: 20, color: colors.text3),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '$typeLabel  ${doc.docNumber}',
                  style: const TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                Text(
                  statusLabel,
                  style: TextStyle(fontSize: 11, color: statusColor),
                ),
              ],
            ),
          ),
          if (canDownload) ...[
            _SmallBtn(label: 'PDF', onTap: onDownload),
            const SizedBox(width: 6),
          ],
          if (onSendToChat != null)
            _SmallBtn(label: 'В чат', onTap: onSendToChat),
        ],
      ),
    );
  }
}
