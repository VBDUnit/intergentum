// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Команда источника «бекенд» не висит вечно: срок на ожидание сессии и на ответ — запрос обрывается, ошибка с причиной.
// Запуск: node tests/frontend/command-deadline.test.mjs
import { createBackendSource } from '../../modules/gui/frontend/src/stream/backend/backend-source.js';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };

// бекенд молчит: поток не отвечает (сессии не будет), команда не отвечает — до обрыва
let aborted = 0;
globalThis.fetch = (u, opts = {}) => new Promise((_, reject) => {
  if (opts.signal) opts.signal.addEventListener('abort', () => { aborted++; reject(new DOMException('aborted', 'AbortError')); });
});
const src = createBackendSource({ origin: 'http://h', token: 't' });
const t0 = Date.now();
const noSession = await src.command(new Uint8Array([1]), 150).then(() => 'ответ', (e) => e.message);
check(/нет ответа за 0.15 с/.test(noSession) && Date.now() - t0 < 1000, 'нет сессии — команда кончается по сроку', noSession);
check(aborted === 0, 'до сети не дошла — обрывать нечего');

console.log(failed ? `\nПРОВАЛЕНО: ${failed}` : '\nвсё прошло');
process.exit(failed ? 1 : 0);
