// 08.12.2026, Ирина: вторая наша организация, выбор "от организации" в заявке,
// нумерация с нуля, договоры номер-год (005-26), прикрепление уже заведённых
// организаций клиентов. Чистая логика вырезается из index.html по маркерам @pure:sellers.
// Запуск из корня репозитория:  node --test frontend/tests/*.test.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
const block = html.match(/\/\/ @pure:sellers[\s\S]*?\/\/ @end:sellers/);
assert.ok(block, 'в index.html нет блока @pure:sellers');
const fns = new Function(`${block[0]}
return { sellerStyleLabel, activeSellers, sellerFieldVisible, withSellerId,
  sellerSelectionForDuplicate, sellerBadgeText, sellerQuery, canChangeOrderSeller,
  attachResultLine, sellerTitlesLine, preselectedSellerId, splitSellers, ttnShipperText,
  sellerAutofillValues, sellerTransferInfo, docSequence, changedNumbering };`)();

const MAIN = { id: 'm1', code: 'LIDER', title: 'ООО СЗТК', is_default: true, is_active: true };
const SECOND = { id: 's2', code: 'SZTK2', title: 'ООО Вторая', is_default: false, is_active: true };
const OFF = { id: 's3', code: 'OLD', title: 'Старая', is_default: false, is_active: false };

test('поле «От организации»: только staff и только если активных больше одного', () => {
  assert.equal(fns.sellerFieldVisible(true, [MAIN, SECOND]), true);
  assert.equal(fns.sellerFieldVisible(true, [MAIN]), false);
  assert.equal(fns.sellerFieldVisible(true, [MAIN, OFF]), false);
  assert.equal(fns.sellerFieldVisible(false, [MAIN, SECOND]), false);
  assert.equal(fns.sellerFieldVisible(true, null), false);
});

test('создание: seller_id только у staff; пусто — не шлёт', () => {
  const base = { fuel_type: 'dt', volume_requested: 1000 };
  assert.deepEqual(fns.withSellerId(base, true, ''), base);
  assert.deepEqual(fns.withSellerId(base, true, 's2'), { ...base, seller_id: 's2' });
  assert.equal('seller_id' in fns.withSellerId(base, false, 's2'), false);
  assert.equal('seller_id' in base, false, 'исходное тело не мутируется');
});

test('дублирование: продавец исходной заявки, а если он в архиве — основной', () => {
  assert.equal(fns.sellerSelectionForDuplicate({ seller_id: 's2' }, [MAIN, SECOND]), 's2');
  assert.equal(fns.sellerSelectionForDuplicate({ seller: { id: 's2' } }, [MAIN, SECOND]), 's2');
  assert.equal(fns.sellerSelectionForDuplicate({ seller_id: 's3' }, [MAIN, OFF]), 'm1');
  assert.equal(fns.sellerSelectionForDuplicate({}, [MAIN, SECOND]), 'm1');
  const body = fns.withSellerId({}, true, fns.sellerSelectionForDuplicate({ seller_id: 's2' }, [MAIN, SECOND]));
  assert.equal(body.seller_id, 's2');
});

test('бейдж в списке заявок — только у не основного продавца', () => {
  const list = [MAIN, SECOND];
  assert.equal(fns.sellerBadgeText({ id: 'm1', code: 'LIDER', title: 'ООО СЗТК' }, list), '');
  assert.equal(fns.sellerBadgeText({ id: 's2', code: 'SZTK2', title: 'ООО Вторая' }, list), 'ООО Вторая');
  assert.equal(fns.sellerBadgeText(null, list), '');
  assert.equal(fns.sellerBadgeText({ id: 's2', code: 'SZTK2' }, []), '', 'основной неизвестен — без бейджа');
});

test('подпись стиля нумерации договоров', () => {
  assert.equal(fns.sellerStyleLabel('seq_slash_month'), '058/06 — номер/месяц');
  assert.equal(fns.sellerStyleLabel('seq_dash_year'), '005-26 — номер-год');
  assert.equal(fns.sellerStyleLabel(undefined), '—');
});

test('?seller_id= у основного не ставится (работает как раньше)', () => {
  assert.equal(fns.sellerQuery('m1', [MAIN, SECOND]), '');
  assert.equal(fns.sellerQuery(null, [MAIN, SECOND]), '');
  assert.equal(fns.sellerQuery('s2', [MAIN, SECOND]), '?seller_id=s2');
});

test('смена продавца у заявки: не в закрытых и только если есть выбор', () => {
  const list = [MAIN, SECOND];
  assert.equal(fns.canChangeOrderSeller({ status: 'new' }, true, list), true);
  assert.equal(fns.canChangeOrderSeller({ status: 'delivered' }, true, list), false);
  assert.equal(fns.canChangeOrderSeller({ status: 'cancelled' }, true, list), false);
  assert.equal(fns.canChangeOrderSeller({ status: 'new' }, false, list), false);
  assert.equal(fns.canChangeOrderSeller({ status: 'new' }, true, [MAIN]), false);
});

test('результаты прикрепления и список продавцов договоров', () => {
  assert.match(fns.attachResultLine({ status: 'created', contract_number: '001-26' }, 'А'), /создан договор № 001-26/);
  assert.match(fns.attachResultLine({ status: 'exists', contract_number: '003-26' }, 'Б'), /уже была/);
  assert.match(fns.attachResultLine({ status: 'error', detail: 'нет ИНН' }, 'В'), /ошибка — нет ИНН/);
  assert.equal(fns.sellerTitlesLine(['A', 'B', 'A', null]), 'A, B');
});

// 13.12.2026, Ирина: «по умолчанию новая организация».
test('новая заявка: сразу выбрана основная; сделанный выбор не сбрасывается', () => {
  const list = [{ ...MAIN, is_default: false }, { ...SECOND, is_default: true }, OFF];
  assert.equal(fns.preselectedSellerId(list), 's2');
  assert.equal(fns.preselectedSellerId(list, 'm1'), 'm1');
  assert.equal(fns.preselectedSellerId(list, 's3'), 's2', 'архивная не остаётся выбранной');
  assert.equal(fns.preselectedSellerId([], 'm1'), '');
});

// 13.12.2026, Ирина: «возможность архивирования организаций и ими не пользоваться».
test('архивные организации отделены от рабочих', () => {
  const { active, archived } = fns.splitSellers([MAIN, OFF, SECOND]);
  assert.deepEqual(active.map(s => s.id), ['m1', 's2']);
  assert.deepEqual(archived.map(s => s.id), ['s3']);
  assert.deepEqual(fns.splitSellers(null), { active: [], archived: [] });
});

// 13.12.2026, Ирина: ТТН новой организации с нуля, «должно быть кто отгружал».
test('одинаковые номера ТТН различаются по тому, кто отгружал', () => {
  const a = fns.ttnShipperText('ТТН-2026-Ю000001', 'СЗТК');
  const b = fns.ttnShipperText('ТТН-2026-Ю000001', 'ООО Новая');
  assert.notEqual(a, b);
  assert.match(b, /отгрузил ООО Новая/);
  assert.equal(fns.ttnShipperText('ТТН-1', null), 'ТТН-1');
  assert.equal(fns.ttnShipperText('', 'СЗТК'), '');
});

test('автозаполнение реквизитов: только найденные поля, расчётного счёта нет', () => {
  assert.deepEqual(
    fns.sellerAutofillValues({ company_name: 'ООО Н', kpp: null, ogrn: '1' }, { bank_name: 'Банк' }),
    { name: 'ООО Н', ogrn: '1', bank_name: 'Банк' });
  assert.deepEqual(fns.sellerAutofillValues(null, null), {});
});

// 14.12.2026, Ирина: «надо чтобы текущие заявки можно было перенести на новую организацию»
test('перенос заявки: со счётом — можно, с предупреждением; после ТТН/УПД — нельзя', () => {
  const invoice = { doc_type: 'invoice', status: 'sent', doc_number: '0145', display_number: '145 ОТК' };
  const withInvoice = fns.sellerTransferInfo([invoice], 0);
  assert.equal(withInvoice.blocked, '');
  assert.equal(withInvoice.notes.length, 1);
  assert.match(withInvoice.notes[0], /145 ОТК будет аннулирован/);
  assert.deepEqual(fns.sellerTransferInfo([], 0), { blocked: '', notes: [] });
  assert.deepEqual(fns.sellerTransferInfo([{ ...invoice, status: 'cancelled' }], null).notes, []);
  assert.match(fns.sellerTransferInfo([], '5000.00').notes[0], /уже есть оплата/);
  for (const doc_type of ['ttn', 'upd']) {
    assert.ok(fns.sellerTransferInfo([invoice, { doc_type, status: 'ready' }], 0).blocked);
  }
});

test('номера документов: отправляем только изменённые (15.12.2026)', () => {
  const now = { next_invoice: 1, next_contract: 1 };
  assert.deepEqual(fns.changedNumbering(now, '4', '3'), { next_invoice: 4, next_contract: 3 });
  assert.deepEqual(fns.changedNumbering(now, '004', '1'), { next_invoice: 4 });
  assert.deepEqual(fns.changedNumbering(now, '1', '1'), {});
  for (const bad of ['', '0', '-1', '1.5', 'abc']) {
    assert.equal(fns.changedNumbering(now, bad, '3'), null);
    assert.equal(fns.docSequence(bad), null);
  }
});
