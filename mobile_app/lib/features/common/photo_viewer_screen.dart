import 'dart:io';

import 'package:flutter/material.dart';

import 'photo_saver.dart';

/// Полноэкранный просмотр фото с зумом (правки 2026-09-14).
///
/// Раньше фото в чате было только превью 200 px без реакции на нажатие —
/// разглядеть накладную или показания счётчика было нельзя. Здесь: щипок для
/// увеличения до ×5, двойной тап — приблизить в точку касания и обратно.
/// Для зума внешние пакеты не нужны: встроенного InteractiveViewer достаточно.
///
/// 08.12.2026: кнопка «Сохранить в галерею» — раньше фото из приложения нельзя
/// было скачать.
class PhotoViewerScreen extends StatefulWidget {
  const PhotoViewerScreen({
    super.key,
    required this.file,
    this.save = savePhotoToGallery,
  });

  final File file;

  /// Подменяется в тестах: галерея — это нативный код.
  final Future<void> Function(File file) save;

  // Hero-анимацию из превью намеренно не делаем: одно фото может оказаться в
  // ленте дважды (оптимистичное сообщение и эхо с сервера), а дубликат
  // Hero-тега роняет навигацию.
  static Future<void> open(BuildContext context, File file) {
    return Navigator.of(context).push(
      PageRouteBuilder<void>(
        opaque: false,
        barrierColor: Colors.black,
        pageBuilder: (_, _, _) => PhotoViewerScreen(file: file),
        transitionsBuilder: (_, animation, _, child) =>
            FadeTransition(opacity: animation, child: child),
      ),
    );
  }

  @override
  State<PhotoViewerScreen> createState() => _PhotoViewerScreenState();
}

class _PhotoViewerScreenState extends State<PhotoViewerScreen>
    with SingleTickerProviderStateMixin {
  static const _maxScale = 5.0;
  static const _doubleTapScale = 2.5;
  static final _buttonStyle = IconButton.styleFrom(
    backgroundColor: Colors.black54,
    foregroundColor: Colors.white,
  );

  final _transform = TransformationController();
  late final AnimationController _zoomAnim;
  Animation<Matrix4>? _zoomTween;
  Offset _doubleTapAt = Offset.zero;
  bool _saving = false;

  @override
  void initState() {
    super.initState();
    _zoomAnim =
        AnimationController(
          vsync: this,
          duration: const Duration(milliseconds: 220),
        )..addListener(() {
          final tween = _zoomTween;
          if (tween != null) _transform.value = tween.value;
        });
  }

  @override
  void dispose() {
    _zoomAnim.dispose();
    _transform.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    if (_saving) return;
    setState(() => _saving = true);
    final messenger = ScaffoldMessenger.of(context);
    var result = 'Фото сохранено в галерею';
    try {
      await widget.save(widget.file);
    } on Object catch (e) {
      debugPrint('Сохранение фото: $e');
      result = 'Не удалось сохранить фото';
    }
    messenger.showSnackBar(SnackBar(content: Text(result)));
    if (mounted) setState(() => _saving = false);
  }

  void _onDoubleTap() {
    final current = _transform.value;
    final zoomedIn = current.getMaxScaleOnAxis() > 1.01;
    final Matrix4 target;
    if (zoomedIn) {
      target = Matrix4.identity();
    } else {
      // Масштаб вокруг точки касания: сдвигаем так, чтобы она осталась
      // под пальцем, а не уезжала к левому верхнему углу.
      final p = _doubleTapAt;
      target = Matrix4.identity()
        ..setEntry(0, 0, _doubleTapScale)
        ..setEntry(1, 1, _doubleTapScale)
        ..setEntry(0, 3, -p.dx * (_doubleTapScale - 1))
        ..setEntry(1, 3, -p.dy * (_doubleTapScale - 1));
    }
    _zoomTween = Matrix4Tween(
      begin: current,
      end: target,
    ).animate(CurvedAnimation(parent: _zoomAnim, curve: Curves.easeOut));
    _zoomAnim.forward(from: 0);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: Colors.black,
      body: Stack(
        children: [
          Positioned.fill(
            child: GestureDetector(
              onDoubleTapDown: (d) => _doubleTapAt = d.localPosition,
              onDoubleTap: _onDoubleTap,
              child: InteractiveViewer(
                transformationController: _transform,
                maxScale: _maxScale,
                child: Center(
                  child: Image.file(widget.file, fit: BoxFit.contain),
                ),
              ),
            ),
          ),
          SafeArea(
            child: Align(
              alignment: Alignment.topRight,
              child: Padding(
                padding: const EdgeInsets.all(8),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    IconButton.filled(
                      style: _buttonStyle,
                      tooltip: 'Сохранить в галерею',
                      icon: const Icon(Icons.download),
                      onPressed: _saving ? null : _save,
                    ),
                    const SizedBox(width: 8),
                    IconButton.filled(
                      style: _buttonStyle,
                      tooltip: 'Закрыть',
                      icon: const Icon(Icons.close),
                      onPressed: () => Navigator.of(context).maybePop(),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}
