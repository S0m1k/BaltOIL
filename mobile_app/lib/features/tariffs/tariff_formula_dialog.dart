import 'package:flutter/material.dart';

import 'tariff_formula.dart';
import 'tariffs_repository.dart';

/// Панель над списком, когда тарифы отмечены галочками (CRM-60).
class TariffBulkBar extends StatelessWidget {
  const TariffBulkBar({
    super.key,
    required this.count,
    required this.onApply,
    required this.onClear,
  });

  final int count;
  final VoidCallback onApply;
  final VoidCallback onClear;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: Theme.of(context).colorScheme.surfaceContainerHighest,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
        child: Wrap(
          spacing: 8,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            Text('Выбрано тарифов: $count'),
            FilledButton(
              onPressed: onApply,
              child: const Text('Задать им одну цену…'),
            ),
            TextButton(onPressed: onClear, child: const Text('Снять выбор')),
          ],
        ),
      ),
    );
  }
}

/// Общая формула для выбранных тарифов. null — отмена.
Future<TariffFormula?> showTariffFormulaDialog(
  BuildContext context, {
  required List<Tariff> targets,
  required List<Tariff> all,
}) {
  return showDialog<TariffFormula>(
    context: context,
    builder: (_) => _FormulaDialog(targets: targets, all: all),
  );
}

class _FormulaDialog extends StatefulWidget {
  const _FormulaDialog({required this.targets, required this.all});

  final List<Tariff> targets;
  final List<Tariff> all;

  @override
  State<_FormulaDialog> createState() => _FormulaDialogState();
}

class _FormulaDialogState extends State<_FormulaDialog> {
  final _value = TextEditingController();
  late final List<Tariff> _bases = baseTariffCandidates(
    widget.all,
    widget.targets,
  );
  late String? _baseId = _initialBase();
  String _type = 'equal';
  double _roundTo = 0; // 0 — без округления
  String? _error;

  String? _initialBase() {
    final preferred = baseTariffFor(null, widget.all)?.id;
    if (_bases.any((t) => t.id == preferred)) return preferred;
    return _bases.firstOrNull?.id;
  }

  @override
  void dispose() {
    _value.dispose();
    super.dispose();
  }

  void _submit() {
    final baseId = _baseId;
    if (baseId == null) {
      setState(() => _error = 'Выберите базовый тариф, от которого считать');
      return;
    }
    final formula = tariffFormulaFromInput(
      baseTariffId: baseId,
      type: _type,
      valueText: _value.text,
      roundTo: _roundTo == 0 ? null : _roundTo,
    );
    if (formula == null) {
      setState(() => _error = 'Укажите величину наценки или скидки');
      return;
    }
    Navigator.pop(context, formula);
  }

  @override
  Widget build(BuildContext context) {
    final muted = Theme.of(context).textTheme.bodySmall;
    return AlertDialog(
      title: const Text('Одна цена для тарифов'),
      content: SizedBox(
        width: double.maxFinite,
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(widget.targets.map((t) => t.name).join(', '), style: muted),
              DropdownButtonFormField<String>(
                initialValue: _baseId,
                isExpanded: true,
                decoration: const InputDecoration(labelText: 'Считать от'),
                items: [
                  for (final t in _bases)
                    DropdownMenuItem(
                      value: t.id,
                      child: Text(t.name, overflow: TextOverflow.ellipsis),
                    ),
                ],
                onChanged: (v) => setState(() => _baseId = v),
              ),
              DropdownButtonFormField<String>(
                initialValue: _type,
                decoration: const InputDecoration(labelText: 'Формула'),
                items: const [
                  DropdownMenuItem(value: 'equal', child: Text('= базовый')),
                  DropdownMenuItem(value: 'percent', child: Text('%')),
                  DropdownMenuItem(value: 'fixed', child: Text('₽/л')),
                ],
                onChanged: (v) => setState(() => _type = v ?? 'equal'),
              ),
              if (_type != 'equal')
                TextField(
                  controller: _value,
                  keyboardType: const TextInputType.numberWithOptions(
                    decimal: true,
                    signed: true,
                  ),
                  decoration: const InputDecoration(
                    labelText: 'Величина',
                    hintText: '+5 наценка / −5 скидка',
                  ),
                ),
              DropdownButtonFormField<double>(
                initialValue: _roundTo,
                decoration: const InputDecoration(labelText: 'Округление'),
                items: const [
                  DropdownMenuItem(value: 0.0, child: Text('без округления')),
                  DropdownMenuItem(value: 0.5, child: Text('до 50 коп.')),
                  DropdownMenuItem(value: 1.0, child: Text('до 1 ₽')),
                ],
                onChanged: (v) => setState(() => _roundTo = v ?? 0),
              ),
              const SizedBox(height: 8),
              Text(
                'Формула заменит прежнюю у каждого выбранного тарифа. Свои '
                'цены тарифов не меняются.',
                style: muted,
              ),
              if (_error != null) ...[
                const SizedBox(height: 8),
                Text(_error!, style: const TextStyle(color: Colors.red)),
              ],
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: const Text('Отмена'),
        ),
        FilledButton(onPressed: _submit, child: const Text('Применить')),
      ],
    );
  }
}
