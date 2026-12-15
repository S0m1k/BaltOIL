// Сброс пароля админом (15.12.2026): кнопка только там, где сервер её примет.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
const src = html.split('// @pure:reset-password')[1].split('// @end:reset-password')[0];
const canResetPassword = new Function(`${src}; return canResetPassword;`)();

const client = { role: 'client', is_active: true, phone: '+79990001122' };

test('кнопка «Сбросить пароль» видна админу у активных пользователей с логином', () => {
  const admin = { role: 'admin' };
  assert.equal(canResetPassword(admin, client), true);
  assert.equal(canResetPassword(admin, { ...client, role: 'driver' }), true);
  assert.equal(canResetPassword(admin, { ...client, role: 'admin' }), false);
  assert.equal(canResetPassword(admin, { ...client, is_active: false }), false);
  assert.equal(canResetPassword(admin, { ...client, phone: null, email: null }), false);
  assert.equal(canResetPassword({ role: 'manager' }, client), false);
  assert.equal(canResetPassword(null, client), false);
});
