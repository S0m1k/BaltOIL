// Смена своего пароля в веб-профиле (15.12.2026): правила те же, что на сервере.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
const src = html.split('// @pure:password-change')[1].split('// @end:password-change')[0];
const passwordChangeError = new Function(`${src}; return passwordChangeError;`)();

test('принимает пароль, который примет сервер', () => {
  assert.equal(passwordChangeError('hkwm-7342-pdtz', 'Own12345', 'Own12345'), null);
  assert.equal(passwordChangeError('1', 'пароль12', 'пароль12'), null);
});

test('объясняет, что не так, до отправки', () => {
  assert.match(passwordChangeError('', 'Own12345', 'Own12345'), /текущий/);
  assert.match(passwordChangeError('x', 'Own123', 'Own123'), /8 символов/);
  assert.match(passwordChangeError('x', 'OnlyLetters', 'OnlyLetters'), /цифру/);
  assert.match(passwordChangeError('x', '12345678', '12345678'), /букву/);
  assert.match(passwordChangeError('Own12345', 'Own12345', 'Own12345'), /совпадает с текущим/);
  assert.match(passwordChangeError('x', 'Own12345', 'Own12346'), /не совпадают/);
});
