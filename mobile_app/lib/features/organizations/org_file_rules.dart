/// Ограничения файлов организации (CRM-63) — те же, что на сервере и в вебе.
library;

const kOrgFileMaxBytes = 10 * 1024 * 1024;

const kOrgFileExtensions = ['pdf', 'doc', 'docx', 'xls', 'xlsx'];

/// Имя с сервера не должно уводить запись за пределы временной папки.
String safeFileName(String name) {
  final cleaned = name.replaceAll(RegExp(r'[\\/:*?"<>|\x00-\x1F]'), '_').trim();
  return cleaned.isEmpty || RegExp(r'^\.+$').hasMatch(cleaned)
      ? 'file'
      : cleaned;
}

String formatFileSize(int bytes) {
  if (bytes >= 1024 * 1024) {
    final mb = (bytes / 1024 / 1024).toStringAsFixed(1);
    return '${mb.replaceAll('.', ',')} МБ';
  }
  final kb = (bytes / 1024).round();
  return '${kb < 1 ? 1 : kb} КБ';
}
