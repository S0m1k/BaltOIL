import 'dart:async';

import 'package:flutter/material.dart';

import 'order_list_rules.dart';

/// Поле поиска по заявкам (CRM-57): номер, ТТН, адрес, название, телефон.
///
/// [onChanged] получает запрос, который можно отправлять, или null — поиск
/// выключен. Срабатывает после паузы в наборе и только когда запрос изменился.
class OrderSearchField extends StatefulWidget {
  const OrderSearchField({super.key, required this.onChanged});

  final ValueChanged<String?> onChanged;

  @override
  State<OrderSearchField> createState() => _OrderSearchFieldState();
}

class _OrderSearchFieldState extends State<OrderSearchField> {
  static const _debounceDelay = Duration(milliseconds: 350);

  final _controller = TextEditingController();
  Timer? _debounce;
  String? _sent;

  @override
  void dispose() {
    _debounce?.cancel();
    _controller.dispose();
    super.dispose();
  }

  void _emit(String text) {
    final query = activeOrderSearch(text);
    if (query == _sent) return;
    _sent = query;
    widget.onChanged(query);
  }

  void _onTyped(String text) {
    setState(() {}); // крестик зависит от текста поля
    _debounce?.cancel();
    _debounce = Timer(_debounceDelay, () {
      if (mounted) _emit(text);
    });
  }

  void _clear() {
    _debounce?.cancel();
    _controller.clear();
    setState(() {});
    _emit('');
  }

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(12, 8, 12, 4),
      child: TextField(
        controller: _controller,
        onChanged: _onTyped,
        textInputAction: TextInputAction.search,
        decoration: InputDecoration(
          isDense: true,
          hintText: 'Поиск: номер, ТТН, адрес, название, телефон',
          prefixIcon: const Icon(Icons.search),
          suffixIcon: _controller.text.isEmpty
              ? null
              : IconButton(
                  tooltip: 'Сбросить поиск',
                  icon: const Icon(Icons.close),
                  onPressed: _clear,
                ),
        ),
      ),
    );
  }
}
