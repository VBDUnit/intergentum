// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Пароль окна не принят (401: система перезапускалась, автопароль новый) — окно не стучится дальше со старым (Б-35):
// каждый отказ ставит паузу на весь адрес, и тогда 429 получают правильные окна той же машины. Обрыв по другой причине
// (бекенд недоступен, 429) — переподключение как прежде.
// Запуск: node tests/frontend/token-rejected.test.mjs
import { createBackendSource } from '../../modules/gui/frontend/src/stream/backend/backend-source.js';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function run(status) {
  const asked = [];
  globalThis.fetch = async (u) => { asked.push(String(u)); return { ok: false, status, body: null }; };
  const src = createBackendSource({ origin: 'http://h', token: 'old' });
  const link = [];
  src.watchLink((v) => link.push(v));
  src.start(() => {}, () => {});
  await sleep(1800);                       // переподключения 0,5 → 1 с успели бы дважды
  src.stop();
  return { streams: asked.filter((u) => u.includes('/api/stream')).length, link, stats: src.stats() };
}

const bad = await run(401);
check(bad.streams === 1, 'пароль не принят — второй попытки нет', `попыток: ${bad.streams}`);
check(bad.link.some((v) => v.online === false && v.reason === 'token'), 'окну сказано: пароль не принят', JSON.stringify(bad.link));
check(/401/.test(bad.stats.lastError || ''), 'в приборах — причина', bad.stats.lastError);

const busy = await run(429);
check(busy.streams >= 2, '429 (пауза адреса) — переподключение как прежде', `попыток: ${busy.streams}`);
check(!busy.link.some((v) => v.reason === 'token'), '429 — не «пароль не принят»');

console.log(failed ? `\nПРОВАЛЕНО: ${failed}` : '\nвсё прошло');
process.exit(failed ? 1 : 0);
