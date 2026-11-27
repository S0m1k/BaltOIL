// CRM-60 (перенесено в приложение 27.11.2026): кнопка «= базовый» и одна
// формула для нескольких тарифов.
import 'package:baltoil_mobile/features/tariffs/tariff_formula.dart';
import 'package:baltoil_mobile/features/tariffs/tariffs_repository.dart';
import 'package:flutter_test/flutter_test.dart';

Map<String, dynamic> _json(String id, Map<String, dynamic> extra) => {
  'id': id,
  'name': id,
  'is_default': false,
  'is_archived': false,
  'base_delivery_cost': '0',
  'fuel_prices': <Map<String, dynamic>>[],
  'volume_tiers': <Map<String, dynamic>>[],
  ...extra,
};

Tariff _tariff(String id, [Map<String, dynamic> extra = const {}]) =>
    Tariff.fromJson(_json(id, extra));

void main() {
  final person = _tariff('person', {
    'is_default': true,
    'client_type': 'individual',
  });
  final company = _tariff('company', {
    'is_default': true,
    'client_type': 'company',
  });

  test('скрытый вид топлива без цены не ломает разбор тарифа', () {
    final t = _tariff('t', {
      'fuel_prices': [
        {
          'id': 'p1',
          'fuel_type': 'DIESEL_SUMMER',
          'price_per_liter': '80.0000',
        },
        {
          'id': 'p2',
          'fuel_type': 'FUEL_OIL',
          'price_per_liter': null,
          'is_hidden': true,
        },
      ],
    });
    expect(t.visiblePrices.map((p) => p.fuelType), ['DIESEL_SUMMER']);
  });

  test('у формульного тарифа показываются вычисленные цены', () {
    final t = _tariff('t', {
      'base_tariff_id': 'company',
      'effective_fuel_prices': [
        {'id': null, 'fuel_type': 'DIESEL_SUMMER', 'price_per_liter': '81.5'},
      ],
    });
    expect(t.visiblePrices.single.pricePerLiter, 81.5);
  });

  test('«= базовый» берёт базовый тариф юрлиц', () {
    expect(baseTariffFor(_tariff('t'), [person, company])?.id, 'company');
  });

  test('если тариф уже считается от базового — берётся он', () {
    final t = _tariff('t', {'base_tariff_id': 'person'});
    expect(baseTariffFor(t, [person, company])?.id, 'person');
  });

  test('тело запроса сохраняет скрытые виды и ступени скидок', () {
    final t = _tariff('t', {
      'fuel_prices': [
        {
          'id': 'p',
          'fuel_type': 'FUEL_OIL',
          'price_per_liter': null,
          'is_hidden': true,
        },
      ],
      'volume_tiers': [
        {'id': 'v', 'min_volume': '1000', 'discount_pct': '2'},
      ],
    });
    final body = tariffFormulaBody(
      t,
      const TariffFormula(baseTariffId: 'company', type: 'equal'),
    );
    expect(body['fuel_prices'], [
      {'fuel_type': 'FUEL_OIL', 'price_per_liter': null, 'is_hidden': true},
    ]);
    expect(body['volume_tiers'], [
      {'min_volume': 1000.0, 'discount_pct': 2.0},
    ]);
    expect(body['formula_type'], 'equal');
    expect(body['formula_value'], isNull);
    // Имя и тип клиента не шлём — сервер их не тронет.
    expect(body.containsKey('client_type'), isFalse);
    expect(body.containsKey('name'), isFalse);
  });

  test('наценка без величины отклоняется, скидка с запятой принимается', () {
    expect(
      tariffFormulaFromInput(baseTariffId: 'b', type: 'fixed', valueText: ''),
      isNull,
    );
    expect(
      tariffFormulaFromInput(
        baseTariffId: 'b',
        type: 'fixed',
        valueText: '-1,5',
      )?.value,
      -1.5,
    );
  });

  test('от формульного, архивного и выбранного тарифа считать нельзя', () {
    final derived = _tariff('d', {'base_tariff_id': 'company'});
    final old = _tariff('old', {'is_archived': true});
    final picked = _tariff('picked');
    final bases = baseTariffCandidates(
      [person, company, derived, old, picked],
      [picked],
    );
    expect(bases.map((t) => t.id), ['person', 'company']);
  });

  test('подпись формулы', () {
    final t = _tariff('t', {
      'base_tariff_id': 'company',
      'base_tariff_name': 'Базовый',
      'formula_type': 'fixed',
      'formula_value': '-1.0000',
      'formula_round_to': '0.50',
    });
    expect(tariffFormulaLabel(t), '−1 ₽/л от «Базовый», округл. до 50 коп.');
    expect(tariffFormulaLabel(company), '');
  });
}
