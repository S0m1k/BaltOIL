/// Создание пользователя (CRM-59) — те же правила, что на сервере и в вебе:
/// клиента можно завести по телефону без пароля, он зарегистрируется сам.
library;

/// Нужен ли вход: телефон или email, а пароль — всем, кроме клиента.
/// Возвращает текст ошибки или null.
String? newUserError({
  required String role,
  required String email,
  required String phone,
  required String password,
}) {
  if (email.trim().isEmpty && phone.trim().isEmpty) {
    return 'Укажите телефон или email';
  }
  if (password.isEmpty) {
    if (role != 'client') return 'Сотруднику нужен пароль';
    if (phone.trim().isEmpty) return 'Клиенту без пароля нужен телефон';
  }
  return null;
}

/// Требования к паролю; пустой проверяет [newUserError].
String? passwordStrengthError(String password) {
  if (password.isEmpty) return null;
  if (password.length < 8) return 'Минимум 8 символов';
  if (!password.contains(RegExp(r'\d'))) return 'Нужна хотя бы одна цифра';
  if (!password.contains(RegExp(r'[a-zA-Zа-яА-ЯёЁ]'))) {
    return 'Нужна хотя бы одна буква';
  }
  return null;
}
