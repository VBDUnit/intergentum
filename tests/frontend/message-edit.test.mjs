// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Правка сообщения (решение владельца 12.11): чанки редактора → части команды edit_message. Размышление режется по
// маркерам и наследует свой чанк, текст — первый текстовый; разделитель редактора на стыке снят; складка служебного
// снята; вложение — ссылкой на номер чанка; новый файл — часть file; вызов тула — ссылкой в конце; неузнанное
// вложение — отказ, не молчание. Плюс chunks.js: дескриптор правки и editable.
// Запуск: node tests/frontend/message-edit.test.mjs
import { editParts, splitThinking } from '../../modules/gui/frontend/src/views/feed/message-edit.js';
import { toLibMessage, THINK_OPEN, THINK_CLOSE, FOLD_CLOSE } from '../../modules/gui/frontend/src/views/feed/chunks.js';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// --- дескриптор правки из сообщения модели ---
const who = () => ({ nature: 'agent', name: 'A' });
const m = { slot: 1, sgen: 1, id: 'msg_1', authorKind: 1, author: 'agent_a', timeUs: 0, gen: 3, meta: [], chunks: [
  { kind: 'text', id: 'c0', text: 'думаю', thinking: true },
  { kind: 'text', id: 'c1', text: 'ответ' },
  { kind: 'binary', id: 'pic', hint: 'application/x-thing', ext: 'bin', size: 3 },
  { kind: 'text', id: 'c3', text: 'read_file(path="a")', field: 'tool_calls' },
] };
const lm = toLibMessage(m, who, null);
check(lm.editable === true, 'дописанное сообщение с id — правится');
check(same(lm.meta.edit, { count: 4, thinkingFrom: 0, textFrom: 1, calls: [{ index: 3, id: 'c3' }] }), 'дескриптор правки', JSON.stringify(lm.meta.edit));
check(toLibMessage({ ...m, id: null }, who, null).editable === false, 'без id ядра — не правится');
check(lm.deletable === true && toLibMessage({ ...m, id: null }, who, null).deletable === false, 'удаляется сообщение с id ядра');
check(toLibMessage({ ...m, meta: [{ name: 'inference.token_receiving', value: true }] }, who, null).editable === false, 'пишущееся — не правится');

// --- редактор вернул то, что получил (размышление, разделитель, вложение) ---
const pic = lm.chunks.find((c) => c.type !== 'text');
const think = lm.chunks[0].text;
check(think === THINK_OPEN + 'думаю' + THINK_CLOSE, 'размышление обёрнуто маркерами');
let parts = editParts([{ type: 'text', text: think + '\nответ, поправленный' }, pic], lm.meta.edit);
check(same(parts, [
  { kind: 'text', text: 'думаю', from: 0 },
  { kind: 'text', text: 'ответ, поправленный', from: 1 },
  { kind: 'chunk', index: 2, id: 'pic' },
  { kind: 'chunk', index: 3, id: 'c3' },
]), 'размышление, текст, вложение, вызов — по порядку', JSON.stringify(parts));

// текст между вложениями, новый файл, размышление стёрто
const file = { name: 'x.png', type: 'image/png', size: 1 };
parts = editParts([{ type: 'text', text: 'до' }, pic, { type: 'text', text: 'после' }, { id: 'x.png', type: 'image', mime: 'image/png', file }], lm.meta.edit);
check(same(parts.map((p) => p.kind + ':' + (p.text || p.index || p.name)), ['text:до', 'chunk:2', 'text:после', 'file:x.png', 'chunk:3']),
  'порядок «текст — файл — текст», новый файл частью file', JSON.stringify(parts));
check(parts[0].from === 1 && parts[2].from === 1, 'текст наследует первый текстовый чанк');

// незакрытое размышление — до конца текста; пустые участки не едут
check(same(splitThinking(THINK_OPEN + 'идёт'), [{ thinking: true, text: 'идёт' }]), 'незакрытое размышление');
check(same(splitThinking(THINK_OPEN + THINK_CLOSE + '\n'), []), 'пустое размышление и разделитель — ничего');

// складка служебного — оформление окна
parts = editParts([{ type: 'text', text: 'intergentum-fold:right|tool: x' + FOLD_CLOSE }], { count: 1, thinkingFrom: null, textFrom: 0, calls: [] });
check(same(parts, [{ kind: 'text', text: 'tool: x', from: 0 }]), 'маркеры складки сняты', JSON.stringify(parts));

// без исходного текста — новый текстовый чанк
parts = editParts([{ type: 'text', text: 'новый' }], { count: 1, thinkingFrom: null, textFrom: null, calls: [] });
check(same(parts, [{ kind: 'text', text: 'новый' }]), 'нет исходного текста — без from');

// неузнанное вложение — исключение
let threw = false;
try { editParts([{ id: 'ghost', type: 'bin' }], lm.meta.edit); } catch (_) { threw = true; }
check(threw, 'неузнанное вложение — отказ, не молчание');

if (failed) { console.log(`\n${failed} провал(ов)`); process.exit(1); }
console.log('\nвсе проверки прошли');
