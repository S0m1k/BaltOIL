/// Правила списка заявок и оплат — зеркало веба (frontend/index.html).
library;

/// Короче двух символов бэкенд поиск отклоняет (веб ORDERS_SEARCH_MIN_LEN).
const kOrderSearchMinLen = 2;

/// Сколько заявок запрашиваем за раз — как веб (`limit=200`).
const kOrderListLimit = 200;

/// Поисковый запрос, который можно отправить; null — поиска нет.
String? activeOrderSearch(String input) {
  final text = input.trim();
  return text.length < kOrderSearchMinLen ? null : text;
}

/// Параметры GET /orders. CRM-57: поиск идёт по всем статусам сразу. Без поиска
/// статус вкладки уходит на сервер — «доставленные» он сортирует по хронологии
/// отгрузок (правка 09.11.2026), на клиенте этот порядок не восстановить.
Map<String, dynamic> orderListQuery({String? status, String? search}) => {
  'offset': 0,
  'limit': kOrderListLimit,
  if (search != null) 'q': search else if (status != null) 'status': status,
};

/// CRM-61: клиент платит за 2–3 раза — оплату можно вносить в любой не
/// отменённой заявке, в том числе после того, как долг закрыт.
bool canRecordPayment(String orderStatus) => orderStatus != 'cancelled';

String recordPaymentLabel({
  required double paidTotal,
  required String paymentStatus,
}) {
  final alreadyPaid =
      paidTotal > 0 || paymentStatus == 'paid' || paymentStatus == 'overpaid';
  return alreadyPaid ? 'Внести ещё оплату' : 'Зафиксировать оплату';
}

/// Сумма по умолчанию в окне оплаты: остаток долга, без долга — пустое поле.
String paymentAmountPrefill(double debt) =>
    debt > 0 ? debt.toStringAsFixed(2) : '';
