/// Дублирование заявки — зеркало веб-функции duplicateOrder / `@pure:org-keep`.
///
/// Жалоба 25.11.2026: «дублировала заявку на юрлицо — организация опять не
/// прикрепилась». Форма должна открыться с тем же заказчиком и организацией.
library;

/// Какого клиента выбрать в форме. Заявка «от организации» записана на самого
/// сотрудника, которого в списке клиентов нет, — это режим «без клиента».
String? duplicateClientChoice({
  required String? sourceClientId,
  required Iterable<String> knownClientIds,
  required String? organizationId,
  required String noClientMarker,
  required String currentUserId,
  bool listTruncated = false,
}) {
  if (sourceClientId != null && knownClientIds.contains(sourceClientId)) {
    return sourceClientId;
  }
  if (organizationId == null) return null;
  // Список обрезан сервером: клиент может существовать, но в него не попасть —
  // молча заменять его на «без клиента» нельзя, пусть выберет сотрудник.
  final mayBeMissing =
      listTruncated &&
      sourceClientId != null &&
      sourceClientId != currentUserId;
  return mayBeMissing ? null : noClientMarker;
}

/// Топливо после загрузки каталога: уже выбранное (из дубля) сохраняется.
String? keptFuelCode(String? current, List<String> codes) =>
    current != null && codes.contains(current) ? current : codes.firstOrNull;

/// Организация после загрузки списка: нужная — только если она в нём есть.
String? keptOrganizationId(String? wanted, Iterable<String> available) =>
    wanted != null && available.contains(wanted) ? wanted : null;
