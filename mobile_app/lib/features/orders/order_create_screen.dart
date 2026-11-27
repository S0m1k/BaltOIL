import 'package:flutter/material.dart';

import '../../core/api_client.dart';
import '../auth/auth_repository.dart';
import '../organizations/organizations_repository.dart';
import 'duplicate_rules.dart';
import 'order_models.dart';
import 'order_edit_rules.dart';
import 'orders_repository.dart';
import 'payment_context.dart';

/// Подписи типов оплаты (веб PAYMENT_TYPE_LABELS_ALL).
const _kPaymentLabels = <String, String>{
  'on_delivery': 'По факту (при прибытии)',
  'prepaid': 'Предоплата',
  'trade_credit': 'Товарный кредит',
  'postpaid': 'Постоплата (по счёту)',
  'debt': 'В долг',
};

class OrderCreateScreen extends StatefulWidget {
  const OrderCreateScreen({super.key, required this.user, this.duplicateFrom});

  final CurrentUser user;

  /// Заявка-исходник для дублирования (веб duplicateOrder, F1 2026-06-24):
  /// форма открывается с предзаполненными полями — например, чтобы разбить
  /// крупную заявку на две.
  final OrderDetail? duplicateFrom;

  @override
  State<OrderCreateScreen> createState() => _OrderCreateScreenState();
}

class _OrderCreateScreenState extends State<OrderCreateScreen> {
  final _formKey = GlobalKey<FormState>();
  final _volume = TextEditingController();
  final _address = TextEditingController();
  final _comment = TextEditingController();
  final _contactName = TextEditingController();
  final _contactPhone = TextEditingController();
  final _managerComment = TextEditingController();

  List<FuelType>? _fuelTypes;
  String? _fuelCode;
  DateTime? _desiredDate;
  String _paymentType = 'on_delivery'; // как на вебе: «По факту» по умолчанию
  bool _busy = false;
  String? _error;

  // Тип оплаты (веб renderPaymentRadios): для клиентов individual/company
  // выбор скрыт — первый доступный тип подставляется автоматически.
  List<String> _paymentChoices = const ['on_delivery', 'prepaid'];
  bool _paymentHidden = false;

  /// Для каких клиента+организации загружены варианты оплаты. Пока не совпадает
  /// с текущим выбором, тип оплаты на сервер не шлём — его выбирает сервер
  /// (юрлицо с кредитом → «в долг»). Жалоба 19.11.2026: статичное «По факту»
  /// уводило заявки кредитных организаций в «ждём оплату».
  String? _paymentCtxKey;
  int _paymentSeq = 0;

  String? get _expectedPaymentKey =>
      paymentCtxKey(_paymentClientId(), _organizationId);

  String? _paymentClientId() => paymentOptionsClientId(
    isStaff: _isStaff,
    userId: widget.user.id,
    selectedClientId: _clientId,
    organizationId: _organizationId,
    noClientMarker: _kNoClientId,
    oneOffMarker: _kOneOffClientId,
  );

  // «Оформить от имени» — организации клиента (веб c-organization).
  List<Organization> _orgs = const [];
  String? _organizationId; // null = «Физлицо (на себя)»

  /// Организация дублируемой заявки: проставляется, когда загрузится список
  /// (жалоба 25.11.2026). Сбрасывается, если пользователь сам меняет выбор.
  String? _wantedOrgId;
  int _orgSeq = 0;

  /// Пока организации грузятся или не загрузились, заявку не отправляем: она
  /// ушла бы без организации, а у кредитных — не в долг.
  bool _orgsLoading = false;
  bool _orgsFailed = false;

  // Сохранённые объекты доставки (веб c-saved-object).
  List<ClientObject> _savedObjects = const [];

  // Поля менеджера/админа.
  bool get _isStaff =>
      widget.user.role == 'manager' || widget.user.role == 'admin';

  /// CRM-37: водитель оформляет заявку «с колёс» и адрес может не знать —
  /// поле необязательное, пустое уходит как "" (менеджер уточнит).
  bool get _isDriver => widget.user.role == 'driver';

  /// Адрес обязателен только клиенту: сотрудник и водитель принимают заказ
  /// по телефону и могут не знать его (CRM-37).
  bool get _addressRequired => widget.user.role == 'client';
  List<UserBrief>? _clients;
  List<UserBrief>? _drivers;
  String? _clientId;
  String? _driverId; // null = пул («Все водители»)
  bool _isTtnL = false;
  bool _allowUnpaid = false;

  // Правки 2026-07-25 (только staff): «Ждём оплату» блокирует отгрузку
  // водителю (shipment_hold); ручная стоимость доставки — пусто = автосчёт.
  bool _shipmentHold = false;
  final _manualDeliveryCost = TextEditingController();

  /// «Добавить НДС» уже нажата для текущего значения ручной доставки —
  /// кнопка гаснет до ручной правки поля (правки 2026-09-28).
  bool _manualVatAdded = false;

  // Разовый клиент (веб __oneoff__, правки 2026-07-11): имя+телефон,
  // всегда физлицо с оплатой по факту; дедуп по номеру на бэке.
  static const _kOneOffClientId = '__oneoff__';

  /// «Без клиента» (правки 2026-07-22): заявка оформляется на организацию —
  /// в т.ч. «ничейную», созданную сотрудником без клиента-владельца.
  static const _kNoClientId = '__none__';
  final _oneOffName = TextEditingController();
  final _oneOffPhone = TextEditingController();
  bool get _isOneOff => _clientId == _kOneOffClientId;

  @override
  void initState() {
    super.initState();
    _loadFuelTypes();
    if (_isStaff) {
      _loadStaffLists();
    } else {
      // Клиент: свои организации/объекты/типы оплаты сразу.
      _loadClientContext(widget.user.id, isSelf: true);
    }
    // Дублирование: предзаполняем поля исходной заявки (веб duplicateOrder).
    final src = widget.duplicateFrom;
    if (src != null) {
      _fuelCode = src.fuelType;
      _volume.text = src.volumeRequested.toStringAsFixed(0);
      _address.text = src.deliveryAddress;
      _contactName.text = src.contactPersonName ?? '';
      _contactPhone.text = src.contactPersonPhone ?? '';
      _comment.text = src.clientComment ?? '';
      // Тип оплаты исходной заявки НЕ копируем: он берётся по условиям
      // организации («в долг» у кредитных), иначе ошибочная «предоплата»
      // размножалась бы из заявки в заявку.
      _wantedOrgId = src.organizationId;
      // Клиента выбираем после загрузки списка (_applyDuplicateClient).
      if (_isStaff) _managerComment.text = src.managerComment ?? '';
    }
  }

  /// Заказчик дублируемой заявки: клиент из списка или «без клиента».
  void _applyDuplicateClient(List<UserBrief> clients) {
    final src = widget.duplicateFrom;
    if (src == null || _clientId != null) return;
    final choice = duplicateClientChoice(
      sourceClientId: src.clientId,
      knownClientIds: clients.map((c) => c.id),
      organizationId: src.organizationId,
      noClientMarker: _kNoClientId,
      currentUserId: widget.user.id,
      listTruncated: clients.length >= kUserListLimit,
    );
    if (choice == null) return;
    setState(() => _clientId = choice);
    if (choice == _kNoClientId) {
      _loadAllOrgsForStaff();
    } else {
      _loadClientContext(choice, isSelf: false);
    }
  }

  /// Список организаций пришёл: выбираем нужную из дубля, если она есть.
  void _setOrgs(List<Organization> orgs) {
    setState(() {
      _orgsLoading = false;
      _orgs = orgs;
      _organizationId = keptOrganizationId(
        _wantedOrgId,
        orgs.map((o) => o.id),
      );
      if (_wantedOrgId != null && _organizationId == null) {
        _error =
            'Организацию исходной заявки выбрать не удалось — проверьте '
            'поле «Оформить от имени»';
      }
    });
  }

  /// Начало загрузки: прежние организация и список к новому выбору не относятся.
  int _beginOrgLoad() {
    setState(() {
      _orgs = const [];
      _organizationId = null;
      _paymentCtxKey = null;
      _orgsLoading = true;
      _orgsFailed = false;
    });
    return ++_orgSeq;
  }

  void _orgLoadFailed() {
    setState(() {
      _orgsLoading = false;
      _orgsFailed = true;
    });
  }

  void _retryOrgs() {
    if (!_isStaff) {
      _loadClientContext(widget.user.id, isSelf: true);
    } else if (_clientId == _kNoClientId) {
      _loadAllOrgsForStaff();
    } else if (_clientId != null && !_isOneOff) {
      _loadClientContext(_clientId!, isSelf: false);
    }
  }

  /// Все организации для staff без клиента (правки 2026-07-22) — включая
  /// «ничейные», созданные без клиента-владельца.
  Future<void> _loadAllOrgsForStaff() async {
    final seq = _beginOrgLoad();
    try {
      final orgs = await OrganizationsRepository.instance.list();
      if (!mounted || seq != _orgSeq) return;
      _setOrgs(orgs);
    } on Object catch (_) {
      if (!mounted || seq != _orgSeq) return;
      _orgLoadFailed();
      return;
    }
    if (_organizationId != null) {
      await _reloadSavedObjects();
      await _loadPaymentOptions();
    }
  }

  /// Сохранённые объекты для выбранных клиента и организации (веб
  /// loadSavedObjects, CRM-45): у организации свои объекты с контактами
  /// приёмки — они видны и без клиента.
  Future<void> _reloadSavedObjects() async {
    final cid = _clientId;
    final realClient =
        _isStaff &&
        cid != null &&
        cid != _kNoClientId &&
        cid != _kOneOffClientId;
    if (_isStaff && !realClient && _organizationId == null) {
      if (mounted) setState(() => _savedObjects = const []);
      return;
    }
    try {
      final objs = await OrdersRepository.instance.clientObjects(
        clientId: realClient ? cid : null,
        organizationId: _organizationId,
      );
      if (mounted) setState(() => _savedObjects = objs);
    } on Object catch (_) {
      if (mounted) setState(() => _savedObjects = const []);
    }
  }

  /// Выбор сохранённого объекта: адрес + контакт приёмки (CRM-45). Уже
  /// введённый контакт не перетираем — оператор мог знать другого.
  void _applySavedObject(ClientObject obj) {
    setState(() {
      _address.text = obj.deliveryAddress;
      if (_contactName.text.trim().isEmpty &&
          (obj.contactPersonName?.isNotEmpty ?? false)) {
        _contactName.text = obj.contactPersonName!;
      }
      if (_contactPhone.text.trim().isEmpty &&
          (obj.contactPersonPhone?.isNotEmpty ?? false)) {
        _contactPhone.text = obj.contactPersonPhone!;
      }
    });
  }

  /// Организации + сохранённые объекты + типы оплаты выбранного клиента.
  /// Ошибки не блокируют форму (как на вебе) — просто прячем блоки.
  Future<void> _loadClientContext(
    String clientId, {
    required bool isSelf,
  }) async {
    final seq = _beginOrgLoad();
    try {
      final orgs = await OrganizationsRepository.instance.list(
        userId: isSelf ? null : clientId,
      );
      // Пока грузили, выбрали другого клиента — ответ устарел.
      if (!mounted || seq != _orgSeq) return;
      _setOrgs(orgs);
    } on Object catch (_) {
      if (!mounted || seq != _orgSeq) return;
      _orgLoadFailed();
      return;
    }
    await _reloadSavedObjects();
    await _loadPaymentOptions();
  }

  /// Типы оплаты под выбранные клиента и организацию (веб renderPaymentRadios).
  /// Ошибка не блокирует форму: тип оплаты тогда не уходит, решает сервер.
  Future<void> _loadPaymentOptions() async {
    final seq = ++_paymentSeq;
    final cid = _paymentClientId();
    final orgId = _organizationId;
    if (mounted) setState(() => _paymentCtxKey = null);
    if (cid == null) return;
    try {
      final opts = await OrdersRepository.instance.paymentOptions(
        cid,
        organizationId: orgId,
      );
      // Клиента или организацию уже сменили — ответ устарел.
      if (!mounted || seq != _paymentSeq) return;
      setState(() {
        final types = opts.types.isEmpty ? const ['on_delivery'] : opts.types;
        _paymentChoices = types;
        // Веб: физ и юр лицам выбор скрыт, тип выбирается автоматически.
        _paymentHidden =
            opts.clientType == 'individual' || opts.clientType == 'company';
        if (_paymentHidden || !types.contains(_paymentType)) {
          _paymentType = defaultPaymentType(
            types: types,
            creditAllowed: opts.creditAllowed,
          );
        }
        _paymentCtxKey = paymentCtxKey(cid, orgId);
      });
    } on Object catch (_) {
      // Не блокируем создание заявки: тип оплаты не отправится.
    }
  }

  @override
  void dispose() {
    _volume.dispose();
    _address.dispose();
    _comment.dispose();
    _contactName.dispose();
    _contactPhone.dispose();
    _managerComment.dispose();
    _oneOffName.dispose();
    _oneOffPhone.dispose();
    _manualDeliveryCost.dispose();
    super.dispose();
  }

  Future<void> _loadFuelTypes() async {
    try {
      final types = await OrdersRepository.instance.fuelTypes();
      if (!mounted) return;
      setState(() {
        _fuelTypes = types;
        _fuelCode = keptFuelCode(_fuelCode, [for (final t in types) t.code]);
      });
    } on Object catch (e) {
      if (mounted) setState(() => _error = apiErrorMessage(e));
    }
  }

  Future<void> _loadStaffLists() async {
    try {
      final results = await Future.wait([
        AuthRepository.instance.listByRole('client'),
        AuthRepository.instance.listByRole('driver'),
      ]);
      if (!mounted) return;
      setState(() {
        _clients = results[0];
        _drivers = results[1];
      });
      _applyDuplicateClient(results[0]);
    } on Object catch (e) {
      if (mounted) setState(() => _error = apiErrorMessage(e));
    }
  }

  Future<void> _pickDate() async {
    final now = DateTime.now();
    final picked = await showDatePicker(
      context: context,
      initialDate: now.add(const Duration(days: 1)),
      firstDate: now,
      lastDate: now.add(const Duration(days: 60)),
    );
    if (picked != null) setState(() => _desiredDate = picked);
  }

  Future<void> _submit() async {
    if (!_formKey.currentState!.validate() || _fuelCode == null) return;
    if (_isStaff &&
        (_clientId == null || _clientId == _kNoClientId) &&
        _organizationId == null) {
      setState(() => _error = 'Выберите клиента или организацию');
      return;
    }
    if (_orgsLoading || _orgsFailed) {
      setState(
        () => _error = _orgsLoading
            ? 'Подождите — загружаются организации'
            : 'Организации не загрузились — нажмите «Повторить»',
      );
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      var clientId = _isStaff && _clientId != _kNoClientId ? _clientId : null;
      var contactName = _contactName.text.trim();
      var contactPhone = _contactPhone.text.trim();
      // Разовый клиент (веб __oneoff__): создаём/находим по телефону
      // перед заявкой; контакт приёмки по умолчанию — сам клиент.
      if (_isStaff && _isOneOff) {
        final ooName = _oneOffName.text.trim();
        final ooPhone = _oneOffPhone.text.trim();
        final oo = await AuthRepository.instance.createOneOffClient(
          fullName: ooName,
          phone: ooPhone,
        );
        clientId = oo['id'] as String;
        if (oo['is_one_off'] != true && mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(
              content: Text(
                'Телефон уже в базе — заявка на клиента ${oo['full_name']}',
              ),
            ),
          );
        }
        if (contactName.isEmpty) contactName = ooName;
        if (contactPhone.isEmpty) contactPhone = ooPhone;
      }
      // Ручная стоимость доставки (правки 2026-07-25): пусто = автосчёт.
      final manualCostRaw = _manualDeliveryCost.text.trim();
      final manualCost = manualCostRaw.isEmpty
          ? null
          : double.tryParse(manualCostRaw.replaceAll(',', '.'));
      await OrdersRepository.instance.create(
        fuelType: _fuelCode!,
        volume: double.parse(_volume.text.replaceAll(',', '.')),
        address: _address.text.trim(),
        paymentType: paymentRadiosMatch(_paymentCtxKey, _expectedPaymentKey)
            ? _paymentType
            : null,
        desiredDate: _desiredDate,
        comment: _comment.text.trim(),
        contactName: contactName,
        contactPhone: contactPhone,
        clientId: clientId,
        managerComment: _isStaff ? _managerComment.text.trim() : null,
        driverId: _isStaff ? _driverId : null,
        isTtnL: _isStaff && _isTtnL,
        allowDeliveryUnpaid: _isStaff && _allowUnpaid,
        organizationId: _organizationId,
        manualDeliveryCost: _isStaff ? manualCost : null,
        shipmentHold: _isStaff && _shipmentHold,
      );
      if (mounted) Navigator.of(context).pop(true);
    } on Object catch (e) {
      if (mounted) setState(() => _error = apiErrorMessage(e));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  void _addManualDeliveryVat() {
    final next = withDeliveryVat(_manualDeliveryCost.text);
    if (next == null) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('Сначала укажите стоимость доставки')),
      );
      return;
    }
    setState(() {
      _manualDeliveryCost.text = formatDeliveryCostInput(next);
      _manualVatAdded = true;
    });
  }

  @override
  Widget build(BuildContext context) {
    final types = _fuelTypes;
    return Scaffold(
      appBar: AppBar(
        title: Text(
          widget.duplicateFrom == null
              ? 'Новая заявка на топливо'
              : 'Новая заявка (дублирована из '
                    '№${widget.duplicateFrom!.orderNumber})',
        ),
      ),
      body: types == null
          ? Center(
              child: _error == null
                  ? const CircularProgressIndicator()
                  : Text(_error!),
            )
          : Form(
              key: _formKey,
              child: ListView(
                padding: const EdgeInsets.all(20),
                children: [
                  if (_isStaff) ..._staffSection(),
                  if (_orgsLoading) ...[
                    const LinearProgressIndicator(),
                    const SizedBox(height: 16),
                  ],
                  if (_orgsFailed) ...[
                    Row(
                      children: [
                        const Expanded(
                          child: Text(
                            'Не удалось загрузить организации',
                            style: TextStyle(color: Colors.red),
                          ),
                        ),
                        TextButton(
                          onPressed: _retryOrgs,
                          child: const Text('Повторить'),
                        ),
                      ],
                    ),
                    const SizedBox(height: 16),
                  ],
                  // «Оформить от имени» — показывается, если у клиента есть
                  // организации (веб c-org-group).
                  if (_orgs.isNotEmpty) ...[
                    DropdownButtonFormField<String?>(
                      key: ValueKey('org-${_orgs.length}-$_organizationId'),
                      initialValue: _organizationId,
                      isExpanded: true,
                      items: [
                        const DropdownMenuItem<String?>(
                          value: null,
                          child: Text('Физлицо (на себя)'),
                        ),
                        for (final o in _orgs)
                          DropdownMenuItem<String?>(
                            value: o.id,
                            child: Text(
                              o.inn == null
                                  ? o.companyName
                                  : '${o.companyName} (ИНН ${o.inn})',
                              overflow: TextOverflow.ellipsis,
                            ),
                          ),
                      ],
                      onChanged: (v) {
                        _wantedOrgId = null; // выбрали сами
                        setState(() => _organizationId = v);
                        _reloadSavedObjects();
                        // Кредит («в долг») задан на организации.
                        _loadPaymentOptions();
                      },
                      decoration: const InputDecoration(
                        labelText: 'Оформить от имени',
                      ),
                    ),
                    const SizedBox(height: 16),
                  ],
                  DropdownButtonFormField<String>(
                    initialValue: _fuelCode,
                    items: [
                      for (final t in types)
                        DropdownMenuItem(value: t.code, child: Text(t.label)),
                    ],
                    onChanged: (v) => setState(() => _fuelCode = v),
                    decoration: const InputDecoration(labelText: 'Вид топлива'),
                  ),
                  const SizedBox(height: 16),
                  TextFormField(
                    controller: _volume,
                    keyboardType: TextInputType.number,
                    // Staff не ограничен 300 л (веб-фикс 1980084) —
                    // минимум остаётся клиентам и водителям.
                    decoration: InputDecoration(
                      labelText: _isStaff
                          ? 'Объём (литры)'
                          : 'Объём (литры, min 300)',
                    ),
                    validator: (v) {
                      final n = double.tryParse((v ?? '').replaceAll(',', '.'));
                      if (n == null || n <= 0) return 'Укажите объём';
                      if (!_isStaff && n < 300) {
                        return 'Минимальный объём — 300 литров';
                      }
                      return null;
                    },
                  ),
                  const SizedBox(height: 16),
                  // Сохранённые объекты доставки клиента (веб c-saved-object):
                  // выбор подставляет адрес в поле ниже.
                  if (_savedObjects.isNotEmpty) ...[
                    DropdownButtonFormField<String?>(
                      key: ValueKey('obj-${_savedObjects.length}'),
                      initialValue: null,
                      isExpanded: true,
                      items: [
                        const DropdownMenuItem<String?>(
                          value: null,
                          child: Text('— сохранённые объекты —'),
                        ),
                        for (final o in _savedObjects)
                          DropdownMenuItem<String?>(
                            value: o.id,
                            child: Text(
                              o.label,
                              overflow: TextOverflow.ellipsis,
                            ),
                          ),
                      ],
                      onChanged: (id) {
                        if (id == null) return;
                        final obj = _savedObjects
                            .where((o) => o.id == id)
                            .firstOrNull;
                        if (obj != null) _applySavedObject(obj);
                      },
                      decoration: const InputDecoration(
                        labelText: 'Сохранённые объекты',
                      ),
                    ),
                    const SizedBox(height: 16),
                  ],
                  TextFormField(
                    controller: _address,
                    decoration: InputDecoration(
                      labelText: _addressRequired
                          ? 'Адрес доставки'
                          : 'Адрес доставки (необязательно)',
                      helperText: _isDriver
                          ? 'Адрес уточнит менеджер'
                          : (_addressRequired
                                ? null
                                : 'Можно добавить позже в карточке заявки'),
                    ),
                    validator: (v) {
                      if (!_addressRequired) return null;
                      return (v == null || v.trim().length < 5)
                          ? 'Укажите адрес'
                          : null;
                    },
                  ),
                  const SizedBox(height: 16),
                  OutlinedButton.icon(
                    onPressed: _pickDate,
                    icon: const Icon(Icons.calendar_today, size: 18),
                    label: Text(
                      _desiredDate == null
                          ? 'Желаемая дата доставки'
                          : 'Дата: ${_desiredDate!.day}.${_desiredDate!.month}.${_desiredDate!.year}',
                    ),
                  ),
                  const SizedBox(height: 16),
                  TextFormField(
                    controller: _contactName,
                    decoration: const InputDecoration(
                      labelText: 'Контактное лицо для приёмки',
                    ),
                  ),
                  const SizedBox(height: 16),
                  TextFormField(
                    controller: _contactPhone,
                    keyboardType: TextInputType.phone,
                    decoration: const InputDecoration(
                      labelText: 'Телефон контактного лица',
                    ),
                  ),
                  const SizedBox(height: 16),
                  // Тип оплаты: для физ/юр лиц скрыт (веб renderPaymentRadios) —
                  // первый доступный тип выбран автоматически.
                  if (!_paymentHidden) ...[
                    Text(
                      'Тип оплаты',
                      style: Theme.of(context).textTheme.bodySmall,
                    ),
                    RadioGroup<String>(
                      groupValue: _paymentType,
                      onChanged: (v) =>
                          setState(() => _paymentType = v ?? 'on_delivery'),
                      child: Column(
                        children: [
                          for (final pt in _paymentChoices)
                            RadioListTile<String>(
                              value: pt,
                              dense: true,
                              title: Text(_kPaymentLabels[pt] ?? pt),
                            ),
                        ],
                      ),
                    ),
                    const SizedBox(height: 8),
                  ],
                  TextFormField(
                    controller: _comment,
                    maxLines: 2,
                    decoration: const InputDecoration(
                      labelText: 'Комментарий',
                      hintText: 'Дополнительные пожелания...',
                    ),
                  ),
                  if (_error != null) ...[
                    const SizedBox(height: 12),
                    Text(_error!, style: const TextStyle(color: Colors.red)),
                  ],
                  const SizedBox(height: 24),
                  FilledButton(
                    onPressed: _busy ? null : _submit,
                    child: _busy
                        ? const SizedBox(
                            height: 20,
                            width: 20,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          )
                        : const Text('Отправить заявку'),
                  ),
                ],
              ),
            ),
    );
  }

  /// Блок полей, доступных только менеджеру/админу (как `#manager-create-fields`
  /// на вебе): клиент*, комментарий менеджера, водитель, ТТН-Л, долговая заявка.
  List<Widget> _staffSection() {
    final clients = _clients;
    final drivers = _drivers;
    return [
      Text(
        'Параметры менеджера',
        style: Theme.of(
          context,
        ).textTheme.titleSmall?.copyWith(fontWeight: FontWeight.w700),
      ),
      const SizedBox(height: 12),
      // Клиент — необязателен, если заявка на организацию (правки 2026-07-22:
      // «ничейные» организации без владельца ведёт сам сотрудник).
      // Первый пункт — «⭐ Разовый клиент» (веб __oneoff__).
      DropdownButtonFormField<String>(
        // Ключ пересоздаёт поле, когда клиента проставило дублирование.
        key: ValueKey('client-${clients?.length}-$_clientId'),
        initialValue: _clientId,
        isExpanded: true,
        items: [
          const DropdownMenuItem(
            value: _kNoClientId,
            child: Text('Без клиента (заявка на организацию)'),
          ),
          const DropdownMenuItem(
            value: _kOneOffClientId,
            child: Text('⭐ Разовый клиент (имя + телефон)'),
          ),
          for (final c in clients ?? const <UserBrief>[])
            DropdownMenuItem(
              value: c.id,
              child: Text(c.label, overflow: TextOverflow.ellipsis),
            ),
        ],
        onChanged: clients == null
            ? null
            : (v) {
                _wantedOrgId = null; // сменили клиента
                _orgSeq++; // ответы на прежнего клиента не применять
                setState(() {
                  _clientId = v;
                  _orgs = const [];
                  _organizationId = null;
                  _orgsLoading = false;
                  _orgsFailed = false;
                  _paymentCtxKey = null; // варианты оплаты — под нового клиента
                  if (v == _kOneOffClientId) {
                    // Разовый — всегда физлицо, оплата по факту;
                    // организаций и объектов у него ещё нет.
                    _orgs = const [];
                    _organizationId = null;
                    _savedObjects = const [];
                    _paymentChoices = const ['on_delivery'];
                    _paymentType = 'on_delivery';
                    _paymentHidden = true;
                  }
                });
                // Подгружаем организации/объекты/типы оплаты выбранного
                // клиента — как на вебе при смене c-client-id.
                if (v == _kNoClientId) {
                  // Без клиента: все организации (включая «ничейные»);
                  // объекты появятся после выбора организации.
                  setState(() => _savedObjects = const []);
                  _loadAllOrgsForStaff();
                } else if (v != null && v != _kOneOffClientId) {
                  _loadClientContext(v, isSelf: false);
                }
              },
        decoration: InputDecoration(
          labelText: 'Клиент *',
          hintText: clients == null ? 'Загрузка…' : 'Выберите клиента',
        ),
        validator: (v) => (_isStaff && v == null) ? 'Выберите клиента' : null,
      ),
      if (_isOneOff) ...[
        const SizedBox(height: 16),
        TextFormField(
          controller: _oneOffName,
          decoration: const InputDecoration(
            labelText: 'Имя разового клиента *',
            hintText: 'Иван Петров',
          ),
          validator: (v) => _isOneOff && (v ?? '').trim().isEmpty
              ? 'Укажите имя разового клиента'
              : null,
        ),
        const SizedBox(height: 16),
        TextFormField(
          controller: _oneOffPhone,
          keyboardType: TextInputType.phone,
          decoration: const InputDecoration(
            labelText: 'Телефон *',
            hintText: '+7 999 000 00 00',
          ),
          validator: (v) => _isOneOff && (v ?? '').trim().isEmpty
              ? 'Укажите телефон разового клиента'
              : null,
        ),
        const SizedBox(height: 6),
        Text(
          'Разовый клиент — всегда физлицо, оплата по факту. Если телефон '
          'уже есть в базе — заявка привяжется к существующему клиенту.',
          style: TextStyle(fontSize: 11, color: Theme.of(context).hintColor),
        ),
      ],
      const SizedBox(height: 16),
      TextFormField(
        controller: _managerComment,
        decoration: const InputDecoration(labelText: 'Комментарий менеджера'),
      ),
      const SizedBox(height: 16),
      // Назначить водителя — по умолчанию пул (null).
      DropdownButtonFormField<String?>(
        initialValue: _driverId,
        isExpanded: true,
        items: [
          const DropdownMenuItem<String?>(
            value: null,
            child: Text('Все водители (пул)'),
          ),
          for (final d in drivers ?? const <UserBrief>[])
            DropdownMenuItem<String?>(
              value: d.id,
              child: Text(d.label, overflow: TextOverflow.ellipsis),
            ),
        ],
        onChanged: drivers == null
            ? null
            : (v) => setState(() {
                _driverId = v;
                if (v == null) _isTtnL = false; // ТТН-Л только при водителе
              }),
        decoration: const InputDecoration(labelText: 'Назначить водителя'),
      ),
      // ТТН-Л показываем только если выбран конкретный водитель (как на вебе).
      if (_driverId != null)
        CheckboxListTile(
          value: _isTtnL,
          onChanged: (v) => setState(() => _isTtnL = v ?? false),
          dense: true,
          contentPadding: EdgeInsets.zero,
          controlAffinity: ListTileControlAffinity.leading,
          title: const Text('ТТН-Л (внутренняя заявка)'),
        ),
      CheckboxListTile(
        value: _allowUnpaid,
        onChanged: (v) => setState(() => _allowUnpaid = v ?? false),
        dense: true,
        contentPadding: EdgeInsets.zero,
        controlAffinity: ListTileControlAffinity.leading,
        title: const Text('Долговая заявка (доставка без оплаты)'),
      ),
      // «Ждём оплату» (правки 2026-07-25): заявка создаётся с
      // shipment_override='hold' — водитель видит красную плашку.
      CheckboxListTile(
        value: _shipmentHold,
        onChanged: (v) => setState(() => _shipmentHold = v ?? false),
        dense: true,
        contentPadding: EdgeInsets.zero,
        controlAffinity: ListTileControlAffinity.leading,
        title: const Text('Ждём оплату (заблокировать отгрузку)'),
      ),
      const SizedBox(height: 8),
      // Ручная стоимость доставки (правки 2026-07-25): пусто = автосчёт
      // по зоне; заданное число уходит как manual_delivery_cost.
      TextFormField(
        controller: _manualDeliveryCost,
        keyboardType: const TextInputType.numberWithOptions(decimal: true),
        onChanged: (_) {
          if (_manualVatAdded) setState(() => _manualVatAdded = false);
        },
        decoration: const InputDecoration(
          labelText: 'Стоимость доставки вручную, ₽',
          hintText: 'Пусто — автоматический расчёт',
        ),
        validator: (v) {
          final t = (v ?? '').trim();
          if (t.isEmpty) return null;
          final n = double.tryParse(t.replaceAll(',', '.'));
          if (n == null || n < 0) return 'Некорректная сумма';
          return null;
        },
      ),
      // «Добавить НДС» (правки 2026-09-28): одноразово ×1,22 к введённой
      // стоимости доставки — 3 500 → 4 270 в итоге заявки.
      Align(
        alignment: Alignment.centerLeft,
        child: TextButton(
          onPressed: _manualVatAdded ? null : _addManualDeliveryVat,
          child: Text(
            _manualVatAdded
                ? 'НДС $kDeliveryVatPercent% добавлен'
                : 'Добавить НДС',
          ),
        ),
      ),
      const Divider(height: 32),
    ];
  }
}
