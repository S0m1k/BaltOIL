import 'package:baltoil_mobile/features/chat/photo_batch.dart';
import 'package:flutter_test/flutter_test.dart';

/// Несколько фото за раз (просьба 08.12.2026): раньше выбирали по одной.
void main() {
  test('отправляет все фото по очереди, в порядке выбора', () async {
    final sent = <String>[];

    final result = await sendPhotoBatch(['a', 'b', 'c'], (p) async {
      sent.add(p);
    });

    expect(sent, ['a', 'b', 'c']);
    expect(result.failed, 0);
    expect(result.message, isNull);
  });

  test('сбой на одном фото не отменяет остальные', () async {
    final sent = <String>[];

    final result = await sendPhotoBatch(['a', 'b', 'c'], (p) async {
      if (p == 'b') throw Exception('нет сети');
      sent.add(p);
    });

    expect(sent, ['a', 'c']);
    expect(result.failed, 1);
    expect(result.message, startsWith('Не отправлено фото: 1 из 3'));
  });

  test('больше 20 фото — уходят первые 20, остальные названы', () async {
    final sent = <int>[];

    final result = await sendPhotoBatch(List.generate(23, (i) => i), (p) async {
      sent.add(p);
    });

    expect(sent, List.generate(20, (i) => i));
    expect(result.message, 'За раз отправляется до 20 фото, лишние: 3');
  });
}
