// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Тело вложения просится по знаку тела вместе с запуском ядра (Б-32): знак — ключ блока, уникален только внутри
// запуска процесса, а браузер держит тело в кеше навсегда; после перезапуска системы тот же знак — другое тело, и без
// запуска в адресе браузер показал бы тело прошлого запуска (скриншот → чужой закат).
// Запуск: node tests/frontend/body-run.test.mjs
import { createBackendSource } from '../../modules/gui/frontend/src/stream/backend/backend-source.js';
import { createCore } from '../../modules/gui/frontend/src/world/core.js';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };

const asked = [];
globalThis.fetch = async (u) => { asked.push(String(u)); return { ok: true, arrayBuffer: async () => new Uint8Array([1, 2]).buffer }; };
const src = createBackendSource({ origin: 'http://h', token: 't' });
await src.fetchBody('7', 'seg.100.abc.100');
await src.fetchBody('7', 'seg.200.def.200');
check(asked[0] === 'http://h/api/body/7?run=seg.100.abc.100', 'запуск — в адресе тела', asked[0]);
check(asked[0] !== asked[1], 'тот же знак в разных запусках — разные адреса (разные записи кеша браузера)');
await src.fetchBody('7');
check(asked[2] === 'http://h/api/body/7', 'без запуска — прежний адрес');
check(typeof createCore === 'function', 'ядро контура грузится');

if (failed) { console.log(`\n${failed} проверок не прошло`); process.exit(1); }
console.log('\nвсе проверки прошли');
