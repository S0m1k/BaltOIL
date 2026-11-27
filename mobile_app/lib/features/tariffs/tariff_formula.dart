/// Формульные тарифы (CRM-60) — зеркало веб-функций `tariffFormulaLabel`,
/// `_baseTariffFor`, `_collectTariffFormula`, `_tariffFormulaPutBody`.
library;

import 'tariffs_repository.dart';

class TariffFormula {
  const TariffFormula({
    required this.baseTariffId,
    required this.type,
    this.value,
    this.roundTo,
  });

  final String baseTariffId;
  final String type; // percent | fixed | equal
  final double? value; // знаковая: +наценка / −скидка
  final double? roundTo; // 0.5 | 1 | null
}

/// Разбор величины наценки из поля ввода. null — ввод некорректен.
/// Для «= базовый» величина не нужна.
TariffFormula? tariffFormulaFromInput({
  required String baseTariffId,
  required String type,
  required String valueText,
  double? roundTo,
}) {
  if (type == 'equal') {
    return TariffFormula(
      baseTariffId: baseTariffId,
      type: type,
      roundTo: roundTo,
    );
  }
  final value = double.tryParse(
    valueText.trim().replaceAll(',', '.').replaceAll('−', '-'),
  );
  if (value == null || !value.isFinite) return null;
  return TariffFormula(
    baseTariffId: baseTariffId,
    type: type,
    value: value,
    roundTo: roundTo,
  );
}

/// Тело PUT: меняется только формула, скрытые виды топлива и ступени скидок
/// тарифа сохраняются.
Map<String, dynamic> tariffFormulaBody(Tariff tariff, TariffFormula formula) =>
    {
      'fuel_prices': tariff.fuelPrices.map((p) => p.toJson()).toList(),
      'volume_tiers': tariff.volumeTiers.map((t) => t.toJson()).toList(),
      'base_tariff_id': formula.baseTariffId,
      'formula_type': formula.type,
      'formula_value': formula.value,
      'formula_round_to': formula.roundTo,
    };

/// От какого тарифа можно считать формулу: действующие и без своей формулы.
List<Tariff> baseTariffCandidates(List<Tariff> all, Iterable<Tariff> targets) {
  final excluded = targets.map((t) => t.id).toSet();
  return all
      .where(
        (t) =>
            !t.isArchived && t.baseTariffId == null && !excluded.contains(t.id),
      )
      .toList();
}

/// Базовый для «= базовый»: тот, от которого тариф уже считается; иначе
/// базовый юрлиц (от него считает заказчица), иначе любой базовый.
Tariff? baseTariffFor(Tariff? tariff, List<Tariff> all) {
  final ownBase = tariff?.baseTariffId;
  if (ownBase != null) {
    return all.where((t) => t.id == ownBase).firstOrNull;
  }
  final defaults = all.where((t) => t.isDefault && !t.isArchived);
  return defaults.where((t) => t.clientType == 'company').firstOrNull ??
      defaults.firstOrNull;
}

String _number(double v) =>
    v == v.roundToDouble() ? v.toStringAsFixed(0) : v.toString();

/// Подпись формулы на карточке; пустая строка — у тарифа свои цены.
String tariffFormulaLabel(Tariff t) {
  if (t.baseTariffId == null) return '';
  final base = t.baseTariffName;
  if (t.formulaType == 'equal') return '= «${base ?? 'базовый'}»';
  final value = t.formulaValue;
  if (value == null) return '';
  final sign = value >= 0 ? '+' : '−';
  final unit = t.formulaType == 'fixed' ? ' ₽/л' : '%';
  final roundTo = t.formulaRoundTo;
  final rounding = roundTo == null
      ? ''
      : ', округл. до ${roundTo == 0.5 ? '50 коп.' : '${_number(roundTo)} ₽'}';
  return '$sign${_number(value.abs())}$unit от «${base ?? 'базового'}»$rounding';
}
