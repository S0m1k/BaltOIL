import 'dart:io';

import 'package:gal/gal.dart';

/// Кладёт фото в галерею телефона. Разрешение спрашивается только на старых
/// Android (≤ 10) и iOS — на новых Android доступ не нужен.
Future<void> savePhotoToGallery(File file) async {
  if (!await Gal.hasPermission()) {
    // Если откажут — putImage бросит GalException, экран покажет ошибку.
    await Gal.requestPermission();
  }
  await Gal.putImage(file.path);
}
