// Правки заказчицы, перенесённые в приложение 27.11.2026:
// CRM-57 поиск по заявкам, CRM-61 несколько оплат, жалоба 25.11.2026
// «дублировала заявку на юрлицо — организация опять не прикрепилась».
import 'package:baltoil_mobile/features/orders/duplicate_rules.dart';
import 'package:baltoil_mobile/features/orders/order_list_rules.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  group('поиск по заявкам', () {
    test('короче двух символов запрос не отправляется', () {
      expect(activeOrderSearch(''), isNull);
      expect(activeOrderSearch(' 2 '), isNull);
    });

    test('лишние пробелы обрезаются', () {
      expect(activeOrderSearch('  Лесная 5 '), 'Лесная 5');
    });

    test('поиск идёт по всем статусам, а не по выбранной вкладке', () {
      expect(orderListQuery(status: 'delivered', search: 'ю25'), {
        'offset': 0,
        'limit': 200,
        'q': 'ю25',
      });
    });

    test('вкладка статуса уходит на сервер — он задаёт порядок отгрузок', () {
      expect(orderListQuery(status: 'delivered'), {
        'offset': 0,
        'limit': 200,
        'status': 'delivered',
      });
    });
  });

  group('несколько оплат (CRM-61)', () {
    test('кнопка остаётся после того, как долг закрыт', () {
      expect(canRecordPayment('delivered'), isTrue);
      expect(
        recordPaymentLabel(paidTotal: 100, paymentStatus: 'paid'),
        'Внести ещё оплату',
      );
    });

    test('до первой оплаты — обычная подпись', () {
      expect(
        recordPaymentLabel(paidTotal: 0, paymentStatus: 'unpaid'),
        'Зафиксировать оплату',
      );
    });

    test('по отменённой заявке оплату не вносят', () {
      expect(canRecordPayment('cancelled'), isFalse);
    });

    test('без долга сумма не подставляется нулём', () {
      expect(paymentAmountPrefill(0), '');
      expect(paymentAmountPrefill(1500.5), '1500.50');
    });
  });

  group('дублирование заявки', () {
    test('клиент из списка сохраняется', () {
      expect(
        duplicateClientChoice(
          sourceClientId: 'c1',
          knownClientIds: ['c1', 'c2'],
          organizationId: 'o1',
          noClientMarker: '__none__',
          currentUserId: 'admin-1',
        ),
        'c1',
      );
    });

    test('заявка «от организации» (клиент — сотрудник) → «без клиента»', () {
      expect(
        duplicateClientChoice(
          sourceClientId: 'admin-1',
          knownClientIds: ['c1'],
          organizationId: 'o1',
          noClientMarker: '__none__',
          currentUserId: 'admin-1',
        ),
        '__none__',
      );
    });

    test('неизвестный клиент без организации — выбор пустой', () {
      expect(
        duplicateClientChoice(
          sourceClientId: 'x',
          knownClientIds: ['c1'],
          organizationId: null,
          noClientMarker: '__none__',
          currentUserId: 'admin-1',
        ),
        isNull,
      );
    });

    test('клиент за пределами обрезанного списка не заменяется молча', () {
      expect(
        duplicateClientChoice(
          sourceClientId: 'c201',
          knownClientIds: ['c1'],
          organizationId: 'o1',
          noClientMarker: '__none__',
          currentUserId: 'admin-1',
          listTruncated: true,
        ),
        isNull,
      );
    });

    test('топливо исходной заявки не заменяется первым из каталога', () {
      expect(keptFuelCode('b', ['a', 'b']), 'b');
      expect(keptFuelCode('x', ['a', 'b']), 'a');
      expect(keptFuelCode(null, []), isNull);
    });

    test('организация проставляется после загрузки списка', () {
      expect(keptOrganizationId('o1', ['o1', 'o2']), 'o1');
    });

    test('организации нет в списке — не подставляем чужую', () {
      expect(keptOrganizationId('o9', ['o1']), isNull);
      expect(keptOrganizationId(null, ['o1']), isNull);
    });
  });
}
