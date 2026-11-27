// Перенесено в приложение 27.11.2026: CRM-59 (клиент без пароля), CRM-62/63
// (комментарий и файлы организации), значок чата на главной (25.11.2026).
import 'package:baltoil_mobile/features/chat/chat_models.dart';
import 'package:baltoil_mobile/features/chat/chat_unread.dart';
import 'package:baltoil_mobile/features/organizations/org_file_rules.dart';
import 'package:baltoil_mobile/features/organizations/organizations_repository.dart';
import 'package:baltoil_mobile/features/users/user_rules.dart';
import 'package:baltoil_mobile/features/users/users_repository.dart';
import 'package:flutter_test/flutter_test.dart';

Conversation _conv(String id, int unread) => Conversation.fromJson({
  'id': id,
  'kind': 'direct',
  'unread_count': unread,
  'created_by_id': 'u1',
  'created_by_role': 'admin',
  'updated_at': '2026-11-27T10:00:00Z',
});

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('клиент без пароля', () {
    String? error(
      String role, {
      String email = '',
      String phone = '',
      String password = '',
    }) => newUserError(
      role: role,
      email: email,
      phone: phone,
      password: password,
    );

    test('клиенту хватает телефона', () {
      expect(error('client', phone: '+79990000000'), isNull);
    });

    test('без телефона и пароля клиента не завести', () {
      expect(error('client', email: 'a@b.ru'), isNotNull);
    });

    test('сотруднику пароль обязателен', () {
      expect(error('manager', phone: '+79990000000'), isNotNull);
    });

    test('пустой пароль не уходит на сервер', () {
      const payload = CreateUserPayload(
        fullName: 'Иван',
        role: 'client',
        password: '',
        phone: '+79990000000',
      );
      expect(payload.toJson().containsKey('password'), isFalse);
      expect(payload.toJson().containsKey('email'), isFalse);
    });

    test('«ждёт регистрации» только у клиента без пароля', () {
      UserItem user(String role, bool? set) => UserItem.fromJson({
        'id': '1',
        'full_name': 'x',
        'role': role,
        if (set != null) 'password_set': set,
      });
      expect(user('client', false).awaitsRegistration, isTrue);
      expect(user('client', null).awaitsRegistration, isFalse);
      expect(user('driver', false).awaitsRegistration, isFalse);
    });
  });

  group('организация', () {
    test('комментарий менеджера читается из ответа', () {
      final org = Organization.fromJson({
        'id': '1',
        'company_name': 'ООО',
        'manager_comment': 'платит с задержкой',
      });
      expect(org.managerComment, 'платит с задержкой');
    });

    test('имя файла не выходит за пределы папки', () {
      expect(safeFileName('../../etc/passwd'), '.._.._etc_passwd');
      expect(safeFileName('..'), 'file');
      expect(safeFileName('Карточка ООО.docx'), 'Карточка ООО.docx');
    });

    test('размер файла', () {
      expect(formatFileSize(10), '1 КБ');
      expect(formatFileSize(1572864), '1,5 МБ');
    });
  });

  group('значок чата', () {
    test('суммирует непрочитанные по всем диалогам', () {
      expect(totalUnread([_conv('a', 2), _conv('b', 0), _conv('c', 3)]), 5);
    });

    test('при ошибке сети остаётся прежнее число', () async {
      var fail = false;
      final poller = ChatUnreadPoller(
        load: () async {
          if (fail) throw Exception('offline');
          return [_conv('a', 4)];
        },
      );
      await poller.refresh();
      fail = true;
      await poller.refresh();
      expect(poller.value, 4);
      poller.dispose();
    });
  });
}
