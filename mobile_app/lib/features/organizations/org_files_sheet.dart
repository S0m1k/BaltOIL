import 'package:dio/dio.dart';
import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:open_filex/open_filex.dart';
import 'package:path_provider/path_provider.dart';

import '../../core/api_client.dart';
import 'org_file_rules.dart';
import 'organizations_repository.dart';

/// Файлы организации — карточка реквизитов Word/PDF/Excel (CRM-63).
/// Открывается только сотрудникам, как на вебе.
class OrgFilesSheet extends StatefulWidget {
  const OrgFilesSheet({super.key, required this.org});

  final Organization org;

  @override
  State<OrgFilesSheet> createState() => _OrgFilesSheetState();
}

class _OrgFilesSheetState extends State<OrgFilesSheet> {
  late Future<List<OrganizationFile>> _future;
  bool _busy = false;

  /// Сообщение внутри листа: SnackBar под нижним листом не виден.
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  void _load() {
    _future = OrganizationsRepository.instance.files(widget.org.id);
  }

  Future<void> _run(Future<void> Function() action) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await action();
    } on Object catch (e) {
      if (mounted) setState(() => _error = apiErrorMessage(e));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _upload() => _run(() async {
    final picked = await FilePicker.platform.pickFiles(
      type: FileType.custom,
      allowedExtensions: kOrgFileExtensions,
    );
    final file = picked?.files.singleOrNull;
    final path = file?.path;
    if (file == null || path == null || !mounted) return;
    if (file.size > kOrgFileMaxBytes) {
      setState(() => _error = 'Файл больше 10 МБ');
      return;
    }
    await OrganizationsRepository.instance.uploadFile(
      widget.org.id,
      await MultipartFile.fromFile(path, filename: file.name),
    );
    if (mounted) setState(_load);
  });

  /// Скачивает во временную папку и открывает системным приложением.
  Future<void> _download(OrganizationFile file) => _run(() async {
    final dir = await getTemporaryDirectory();
    final path = '${dir.path}/${safeFileName(file.filename)}';
    await OrganizationsRepository.instance.downloadFile(
      widget.org.id,
      file.id,
      path,
    );
    final result = await OpenFilex.open(path);
    if (result.type != ResultType.done && mounted) {
      setState(() => _error = 'Не удалось открыть файл: ${result.message}');
    }
  });

  Future<void> _delete(OrganizationFile file) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Удалить файл?'),
        content: Text('«${file.filename}» — это нельзя отменить.'),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Отмена'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Удалить'),
          ),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    await _run(() async {
      await OrganizationsRepository.instance.deleteFile(widget.org.id, file.id);
      if (mounted) setState(_load);
    });
  }

  @override
  Widget build(BuildContext context) {
    final muted = Theme.of(context).textTheme.bodySmall;
    return SafeArea(
      child: FutureBuilder<List<OrganizationFile>>(
        future: _future,
        builder: (context, snap) {
          final files = snap.data ?? const <OrganizationFile>[];
          return ListView(
            shrinkWrap: true,
            padding: const EdgeInsets.all(16),
            children: [
              Text(
                'Файлы — ${widget.org.companyName}',
                style: Theme.of(context).textTheme.titleMedium,
              ),
              const SizedBox(height: 8),
              if (_busy || snap.connectionState != ConnectionState.done)
                const LinearProgressIndicator()
              else if (snap.hasError)
                Text(apiErrorMessage(snap.error!))
              else if (files.isEmpty)
                const Text('Файлов пока нет'),
              for (final f in files)
                ListTile(
                  contentPadding: EdgeInsets.zero,
                  leading: const Icon(Icons.description_outlined),
                  title: Text(
                    f.filename,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                  ),
                  subtitle: Text(formatFileSize(f.size)),
                  onTap: () => _download(f),
                  trailing: IconButton(
                    tooltip: 'Удалить',
                    icon: const Icon(Icons.delete_outline),
                    onPressed: _busy ? null : () => _delete(f),
                  ),
                ),
              if (_error != null) ...[
                const SizedBox(height: 8),
                Text(_error!, style: const TextStyle(color: Colors.red)),
              ],
              const SizedBox(height: 12),
              FilledButton.icon(
                onPressed: _busy ? null : _upload,
                icon: const Icon(Icons.attach_file),
                label: const Text('Прикрепить файл'),
              ),
              const SizedBox(height: 6),
              Text(
                'PDF, Word или Excel, до 10 МБ. Нажмите на файл, чтобы '
                'скачать и открыть.',
                style: muted,
              ),
            ],
          );
        },
      ),
    );
  }
}
