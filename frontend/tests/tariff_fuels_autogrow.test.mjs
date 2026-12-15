// Жалоба 09.12.2026 (Ирина): «В тарифах есть глазик, но он толком не работает, а в
// справочнике топлива работает — тогда убери его в тарифах». Видимость марки —
// только справочник топлива; из формы тарифа is_hidden=true не уходит.
// Жалоба 10.12.2026: длинный комментарий в заявке обрезался (textarea в 2 строки) —
// высота поля теперь по содержимому с потолком.
// Запуск из корня репозитория:  node --test frontend/tests/*.test.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
const grab = name => {
  const start = html.indexOf(`// @pure:${name}`);
  const end = html.indexOf(`// @end:${name}`);
  const m = start >= 0 && end > start ? [html.slice(start, end)] : null;
  assert.ok(m, `в index.html нет блока @pure:${name}`);
  return m[0];
};
const { pickTariffFuelCodes, buildTariffFuelPrices } = new Function(
  `${grab('tariff-fuels')}\nreturn { pickTariffFuelCodes, buildTariffFuelPrices };`,
)();
const { autogrowHeight } = new Function(`${grab('autogrow')}\nreturn { autogrowHeight };`)();

const FALLBACK = ['DIESEL_SUMMER'];
const catalog = [
  { code: 'diesel_summer', is_active: true },
  { code: 'petrol_95', is_active: false }, // скрыт в справочнике
  { code: 'petrol_92', is_active: true },
];

test('марки, скрытые в справочнике, не попадают в форму тарифа (даже если есть в тарифе)', () => {
  const rows = [{ fuel_type: 'PETROL_95', price_per_liter: 70 }];
  assert.deepEqual(pickTariffFuelCodes(catalog, rows, FALLBACK), ['DIESEL_SUMMER', 'PETROL_92']);
});

test('справочник не загрузился — берём марки из тарифа, иначе запасной список', () => {
  const rows = [{ fuel_type: 'petrol_95', price_per_liter: 70 }];
  assert.deepEqual(pickTariffFuelCodes([], rows, FALLBACK), ['PETROL_95']);
  assert.deepEqual(pickTariffFuelCodes([], [], FALLBACK), FALLBACK);
});

test('из формы тарифа is_hidden=true не уходит; «залипшее» скрытие снимается', () => {
  const stuck = [{ fuel_type: 'DIESEL_SUMMER', price_per_liter: null, is_hidden: true }];
  const out = buildTariffFuelPrices(['DIESEL_SUMMER', 'PETROL_92'],
    { DIESEL_SUMMER: '65.50', PETROL_92: '' }, false, stuck);
  assert.deepEqual(out, [{ fuel_type: 'DIESEL_SUMMER', price_per_liter: 65.5, is_hidden: false }]);
  assert.ok(out.every(r => r.is_hidden === false));
});

test('формульный тариф: все показанные марки уходят видимыми, без цены', () => {
  const out = buildTariffFuelPrices(['DIESEL_SUMMER'], { DIESEL_SUMMER: '99' }, true, []);
  assert.deepEqual(out, [{ fuel_type: 'DIESEL_SUMMER', price_per_liter: null, is_hidden: false }]);
});

test('цена марки, скрытой в справочнике, сохраняется при правке тарифа', () => {
  const rows = [{ fuel_type: 'petrol_95', price_per_liter: '70.00', is_hidden: true }];
  const out = buildTariffFuelPrices(['DIESEL_SUMMER'], { DIESEL_SUMMER: '60' }, false, rows);
  assert.deepEqual(out, [
    { fuel_type: 'DIESEL_SUMMER', price_per_liter: 60, is_hidden: false },
    { fuel_type: 'PETROL_95', price_per_liter: 70, is_hidden: false },
  ]);
});

test('высота поля комментария: по содержимому, не меньше минимума, не больше потолка', () => {
  assert.equal(autogrowHeight(40, 80, 500), 80);
  assert.equal(autogrowHeight(300, 80, 500), 300);
  assert.equal(autogrowHeight(2000, 80, 500), 500);
  assert.equal(autogrowHeight(undefined, 80, 500), 80);
});
