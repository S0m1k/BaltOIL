import 'package:flutter/material.dart';

import '../../core/api_client.dart';
import '../../core/theme.dart';
import 'order_models.dart';
import 'orders_repository.dart';

/// «История изменений» заявки (CRM-44, «показывать кто админ») — видна только
/// администратору: кто именно создал заявку, менял поля, отмечал оплату.
///
/// [revision] меняется при каждой перезагрузке карточки — журнал грузится
/// заново, и своя правка видна сразу.
class OrderAuditSection extends StatefulWidget {
  const OrderAuditSection({
    super.key,
    required this.orderId,
    required this.revision,
  });

  final String orderId;
  final Object revision;

  @override
  State<OrderAuditSection> createState() => _OrderAuditSectionState();
}

class _OrderAuditSectionState extends State<OrderAuditSection> {
  late Future<List<OrderAuditEntry>> _future;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void didUpdateWidget(OrderAuditSection old) {
    super.didUpdateWidget(old);
    if (old.revision != widget.revision || old.orderId != widget.orderId) {
      _load();
    }
  }

  void _load() {
    _future = OrdersRepository.instance.audit(widget.orderId);
  }

  static String _time(DateTime? value) {
    if (value == null) return '';
    final t = value.toLocal();
    String two(int n) => n.toString().padLeft(2, '0');
    return '${two(t.day)}.${two(t.month)}.${t.year} '
        '${two(t.hour)}:${two(t.minute)}';
  }

  @override
  Widget build(BuildContext context) {
    final colors = context.colors;
    final muted = TextStyle(fontSize: 12, color: colors.text3);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          'История изменений',
          style: TextStyle(
            fontSize: 14,
            fontWeight: FontWeight.w700,
            color: colors.text,
          ),
        ),
        const SizedBox(height: 8),
        FutureBuilder<List<OrderAuditEntry>>(
          future: _future,
          builder: (context, snap) {
            if (snap.connectionState != ConnectionState.done) {
              return const LinearProgressIndicator();
            }
            if (snap.hasError) {
              return Text(
                apiErrorMessage(snap.error!),
                style: TextStyle(fontSize: 12, color: colors.red),
              );
            }
            final entries = snap.data ?? const [];
            if (entries.isEmpty) return Text('Нет записей', style: muted);
            return Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                for (final e in entries)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 8),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(_time(e.createdAt), style: muted),
                        Text(
                          e.message,
                          style: TextStyle(fontSize: 13, color: colors.text),
                        ),
                      ],
                    ),
                  ),
              ],
            );
          },
        ),
      ],
    );
  }
}
