// Жалобы 25.11.2026:
//  1) «дублировала заявку на юрлицо — организация опять не прикрепилась»:
//     опоздавшая параллельная загрузка списка организаций стирала выбор;
//  2) «в диалоге приходится долго листать вниз к новым сообщениям»;
//  3) «на главной не горит значок сообщений».
// Запуск из корня репозитория:  node --test frontend/tests/*.test.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
function pure(name, exportsList) {
  const start = html.indexOf(`// @pure:${name}`);
  const endMarker = `// @end:${name}`;
  const end = html.indexOf(endMarker, start);
  const block = start >= 0 && end > start ? [html.slice(start, end + endMarker.length)] : null;
  assert.ok(block, `в index.html нет блока @pure:${name}`);
  return new Function(`${block[0]}\nreturn { ${exportsList} };`)();
}

const { keptOrgValue } = pure('org-keep', 'keptOrgValue');
const { chatIsNearBottom, CHAT_STICK_THRESHOLD_PX } = pure('chat-stick', 'chatIsNearBottom, CHAT_STICK_THRESHOLD_PX');

test('организация из дублирования сохраняется, если она есть в новом списке', () => {
  assert.equal(keptOrgValue('org-1', ['org-0', 'org-1']), 'org-1');
});

test('организации нет в новом списке (сменили клиента) — выбор сбрасывается', () => {
  assert.equal(keptOrgValue('org-1', ['org-2']), '');
  assert.equal(keptOrgValue('', ['org-2']), '');
  assert.equal(keptOrgValue('org-1', null), '');
});

test('загрузка списка организаций берёт «нужную» организацию дублирования и отбрасывает устаревшие ответы', () => {
  const fn = html.match(/async function loadOrganizationSelectForOrder[\s\S]*?\n\}/)[0];
  assert.match(fn, /_orgSelectWanted/);
  assert.match(fn, /seq !== _orgSelectSeq/);
  const dup = html.match(/async function duplicateOrder[\s\S]*?switchTab\('create'\)/)[0];
  assert.match(dup, /_orgSelectWanted = order\.organization_id/);
});

test('у самого низа — прилипаем, ушёл вверх — не трогаем', () => {
  assert.equal(chatIsNearBottom(2000, 1500, 500), true);
  assert.equal(chatIsNearBottom(2000, 1500 - CHAT_STICK_THRESHOLD_PX, 500), true);
  assert.equal(chatIsNearBottom(2000, 1000, 500), false);
});

test('значок чата опрашивается и вне вкладки «Чат»', () => {
  const init = html.match(/function initNotifications\(\) \{[\s\S]*?\n\}/)[0];
  assert.match(init, /startChatBadgePoll\(\)/);
  assert.match(html, /function refreshChatBadge[\s\S]*?updateChatTabBadge\(await chatGet\('\/conversations'\)\)/);
});
