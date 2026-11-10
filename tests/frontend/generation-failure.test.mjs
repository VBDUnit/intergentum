// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// «Генерация не удалась» — своё сообщение места показа по мете инференса inference.generation_failed (письмо головной
// 10.11): встаёт, когда след есть; новый след — заменяет; след снят — уходит; язык сменился — текст пересобран;
// сообщения модели — перед ним. Плюс фаза queued — не «пишет» у режиссёра.
// Запуск: node tests/frontend/generation-failure.test.mjs
import { createLocalTail } from '../../modules/gui/frontend/src/views/feed/local-tail.js';
import { createFailureNote, failureText } from '../../modules/gui/frontend/src/views/feed/generation-failure.js';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };

const msgs = [];
const feed = {
  setMessages(list) { msgs.length = 0; msgs.push(...list); },
  append(items) { msgs.push(...items); },
  insertAt(i, m) { msgs.splice(i, 0, m); },
  removeAt(i, n) { msgs.splice(i, n); },
};
const tail = createLocalTail(feed);
let failure = null, lang = 'ru', seq = 0;
const labels = () => (lang === 'ru' ? { title: 'Генерация не удалась', attempts: 'попыток: {n}' } : { title: 'Generation failed', attempts: 'attempts: {n}' });
const note = createFailureNote({ tail, failureOf: () => failure, lang: () => lang,
  make: (id, f) => ({ id: 'failed:' + (++seq), text: failureText(f, labels()) }) });
const ids = () => msgs.map((m) => m.id);

tail.reset([{ id: 'a' }]);
note.bind('agent_x');
check(ids().join() === 'a', 'следа нет — сообщения нет');
failure = { kind: 'connection', provider: 'lmstudio', model: 'qwen', attempts: 3n, detail: 'connection refused ' };
note.sync();
check(ids().join() === 'a,failed:1', 'след есть — сообщение в хвосте', ids());
check(msgs[1].text === 'Генерация не удалась: connection — lmstudio · qwen, попыток: 3.\nconnection refused', 'текст: вид, поставщик, модель, попытки, ответ', msgs[1].text);
note.sync();
check(ids().join() === 'a,failed:1', 'тот же след — сообщение не пересоздаётся');
tail.append([{ id: 'b' }]);
check(ids().join() === 'a,b,failed:1', 'сообщение модели — перед следом', ids());
lang = 'en';
note.sync();
check(ids().join() === 'a,b,failed:2' && msgs[2].text.startsWith('Generation failed'), 'язык сменился — текст пересобран', msgs[2].text);
failure = { kind: 'http_500', provider: 'lmstudio', model: 'qwen', attempts: 1, detail: '' };
note.sync();
check(ids().join() === 'a,b,failed:3' && !msgs[2].text.includes('\n'), 'новый след — заменён, без пустой строки ответа', msgs[2].text);
failure = null;
note.sync();
check(ids().join() === 'a,b', 'след снят — сообщение ушло', ids());

// режиссёр: queued — не «пишет» (ключ фазы есть, генерации нет)
const { isGenerating } = await import('../../modules/gui/frontend/src/views/graph/director.js');
const phase = (v) => [['semilocal', 'inference.phase', 'inference', v]];
check(isGenerating(phase('receiving')) && isGenerating(phase('prefill')) && !isGenerating(phase('queued')) && !isGenerating([]),
  'режиссёр: queued — не генерация, остальные фазы — генерация');

if (failed) { console.log(`\n${failed} провал(ов)`); process.exit(1); }
console.log('\nвсе проверки прошли');
