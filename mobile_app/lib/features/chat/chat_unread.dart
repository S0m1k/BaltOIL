import 'dart:async';

import 'package:flutter/widgets.dart';

import 'chat_models.dart';
import 'chat_repository.dart';

/// Сколько непросмотренных сообщений во всех диалогах.
int totalUnread(Iterable<Conversation> conversations) =>
    conversations.fold(0, (sum, c) => sum + c.unreadCount);

/// Счётчик для значка «Чат» на главной (жалоба 25.11.2026: значок не загорался,
/// пока не откроешь чат). Опрос раз в 20 с, как на вебе; в фоне не работает.
class ChatUnreadPoller extends ValueNotifier<int> with WidgetsBindingObserver {
  ChatUnreadPoller({
    Future<List<Conversation>> Function()? load,
    this.interval = const Duration(seconds: 20),
  }) : _load = load ?? ChatRepository.instance.listConversations,
       super(0);

  final Future<List<Conversation>> Function() _load;
  final Duration interval;

  Timer? _timer;
  bool _disposed = false;

  void start() {
    WidgetsBinding.instance.addObserver(this);
    _resume();
  }

  Future<void> refresh() async {
    try {
      final count = totalUnread(await _load());
      if (!_disposed) value = count;
    } on Exception {
      // Значок некритичен: при обрыве сети остаётся прежнее число.
    }
  }

  void _resume() {
    _timer?.cancel();
    _timer = Timer.periodic(interval, (_) => refresh());
    refresh();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      _resume();
    } else if (state == AppLifecycleState.paused) {
      _timer?.cancel();
    }
  }

  @override
  void dispose() {
    _disposed = true;
    _timer?.cancel();
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }
}
