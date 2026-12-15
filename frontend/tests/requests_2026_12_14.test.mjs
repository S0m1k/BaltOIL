// Просьбы Ирины от 14.12.2026.
// Запуск из корня репозитория:  node --test frontend/tests/*.test.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
const block = html.match(/\/\/ @pure:accounting-note[\s\S]*?\/\/ @end:accounting-note/);
assert.ok(block, 'в index.html нет блока @pure:accounting-note');
const { accountingNoteMode } = new Function(`${block[0]}\nreturn { accountingNoteMode };`)();

test('комментарий для бухгалтерии: только админу, у доставленной — крупно', () => {
  const note = { accounting_comment: 'Ждём закрывающие' };
  assert.equal(accountingNoteMode({ ...note, status: 'delivered' }, 'admin'), 'loud');
  assert.equal(accountingNoteMode({ ...note, status: 'accepted' }, 'admin'), 'field');
  assert.equal(accountingNoteMode({ accounting_comment: '  ', status: 'delivered' }, 'admin'), 'field');
  for (const role of ['manager', 'driver', 'client', undefined]) {
    assert.equal(accountingNoteMode({ ...note, status: 'delivered' }, role), '');
  }
});

// «когда новый пользователь пишет сообщение, у него высвечивается окно для ввода емейла… убери»
test('окно с просьбой указать email после сообщения в чате не появляется', () => {
  assert.equal(html.includes('maybePromptChatEmail'), false);
});

// «Андрей, и я не нашла поиск»
test('поиск по заявкам стоит первым на вкладке и доступен из шапки', () => {
  const pane = html.indexOf('id="pane-orders"');
  const search = html.indexOf('id="orders-search"');
  const toolbar = html.indexOf('class="toolbar"', pane);
  assert.ok(pane < search && search < toolbar);
  assert.ok(html.includes('onclick="openOrdersSearch()"'));
});
