/// Отправка нескольких фото за один выбор (просьба 08.12.2026).
library;

/// Каждое фото — отдельное сообщение, а сервер принимает не больше
/// 60 сообщений в минуту на чат (chat_service, _MSG_RATE_LIMIT).
const kMaxPhotosPerSend = 20;

class PhotoBatchResult {
  const PhotoBatchResult({
    required this.total,
    required this.failed,
    required this.skipped,
    this.firstError,
  });

  /// Сколько фото пытались отправить.
  final int total;
  final int failed;

  /// Выбраны сверх [kMaxPhotosPerSend] и не отправлялись.
  final int skipped;
  final Object? firstError;

  /// Что сказать пользователю; null — всё ушло.
  String? get message {
    final parts = [
      if (failed > 0) 'Не отправлено фото: $failed из $total',
      if (skipped > 0)
        'За раз отправляется до $kMaxPhotosPerSend фото, лишние: $skipped',
    ];
    return parts.isEmpty ? null : parts.join('. ');
  }
}

/// Отправляет по очереди (порядок в чате = порядок выбора). Сбой на одном
/// фото не останавливает остальные.
Future<PhotoBatchResult> sendPhotoBatch<T>(
  List<T> photos,
  Future<void> Function(T photo) send,
) async {
  final batch = photos.take(kMaxPhotosPerSend).toList();
  var failed = 0;
  Object? firstError;
  for (final photo in batch) {
    try {
      await send(photo);
    } on Object catch (e) {
      failed++;
      firstError ??= e;
    }
  }
  return PhotoBatchResult(
    total: batch.length,
    failed: failed,
    skipped: photos.length - batch.length,
    firstError: firstError,
  );
}
