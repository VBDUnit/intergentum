// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Модель ленты (src/views/feed/feed-model.js): операции для Feed сходятся с лентой зеркала; плавный стрим.
// Зеркало — подделка, которая ведёт себя как mirror.applyFeed (полная лента, дельта: изменённые, хвосты, порядок).
// Запуск: node tests/frontend/feed.test.mjs
import { createFeedModel, REVEAL_MS } from '../../modules/gui/frontend/src/views/feed/feed-model.js';
import { attachmentReference, isServiceMessage, toLibMessage, THINK_OPEN, THINK_CLOSE, FOLD_OPEN, FOLD_CLOSE, answerToolOf, CONTENT_TYPE } from '../../modules/gui/frontend/src/views/feed/chunks.js';
import { AUTHOR } from '../../modules/gui/frontend/src/world/world.js';
import { createFeedState, applyFeedPack } from '../../modules/gui/frontend/src/mirror/feed-state.js';
import { createCore } from '../../modules/gui/frontend/src/world/core.js';
import { KIND } from '../../modules/gui/frontend/src/world/world.js';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };

// Хвост текста меняет и ID, даже если длина не выросла.
{
  const state = createFeedState('root');
  const msg = { slot: 1, sgen: 2, id: 'm', chunks: [{ id: 'chunk_a', kind: 'text', text: 'a', ext: 'txt' }] };
  applyFeedPack(state, { full: true, order: [1], msgs: [msg] });
  for (const [id, text] of [['chunk_b', 'b'], ['chunk_c', '']]) {
    applyFeedPack(state, { msgs: [], tails: [{ slot: 1, sgen: 2, from: 0, chunks: [{ kind: 'text-tail', id, text }] }] });
    check(msg.chunks[0].id === id && msg.chunks[0].text === 'ab', 'открытая лента приняла ' + id);
  }
  const tail = btoa(String.fromCharCode(...new TextEncoder().encode('План 1.2,; %'))).replaceAll('=', '');
  check(attachmentReference('chunk_head__' + tail, 'txt') === 'attach_head__План%201.2%2C%3B%20%25.txt',
    'обратимая ссылка на вложение в ленте');
}

// --- подделка зеркала -------------------------------------------------------------------------------------------
function fakeMirror() {
  const state = { order: Int32Array.from([]), msgs: new Map() };
  let listener = null, sgen = 0;
  const api = {
    open(fn) { listener = fn; return () => { listener = null; }; },
    msg(slot, text, { author = 'agent_a', authorKind = AUTHOR.ACTIVITY, chunks } = {}) {
      return { slot, sgen: ++sgen, id: `m${slot}_${sgen}`, authorKind, author, timeUs: 1e12, gen: 1, chunks: chunks || [{ kind: 'text', id: null, text }] };
    },
    full(list) {
      state.order = Int32Array.from(list.map((m) => m.slot));
      state.msgs = new Map(list.map((m) => [m.slot, m]));
      listener(state, { full: true, closed: false, changed: [], tails: [], order: false });
    },
    // rawTails: [{slot, chunk}] — хвост с новым целым чанком (не текстовое дописывание).
    delta({ add = [], remove = [], change = [], tails = [], rawTails = [], order = null }) {
      const d = { full: false, closed: false, changed: [], tails: [], order: false };
      for (const m of [...add, ...change]) { state.msgs.set(m.slot, m); d.changed.push(m.slot); }
      for (const t of rawTails) {
        const m = state.msgs.get(t.slot);
        m.chunks = [...m.chunks, t.chunk];
        d.tails.push({ slot: t.slot, sgen: m.sgen, from: m.chunks.length - 1, chunks: [t.chunk] });
      }
      for (const t of tails) {
        const m = state.msgs.get(t.slot);
        const last = m.chunks.length - 1;
        m.chunks = [...m.chunks.slice(0, last), { ...m.chunks[last], text: m.chunks[last].text + t.text }];
        d.tails.push({ slot: t.slot, sgen: m.sgen, from: last, chunks: [{ kind: 'text-tail', text: t.text }] });
      }
      if (order || add.length || remove.length) {
        state.order = Int32Array.from(order || [...[...state.order].filter((s) => !remove.includes(s)), ...add.map((m) => m.slot)]);
        for (const s of [...state.msgs.keys()]) if (![...state.order].includes(s)) state.msgs.delete(s);
        d.order = true;
      }
      listener(state, d);
    },
    state,
  };
  return api;
}

// Сток — как Feed: держит ссылки на объекты, применяет операции.
function sink() {
  const s = { msgs: [], ops: [] };
  Object.assign(s, {
    reset(list) { s.msgs = list.slice(); s.ops.push('reset'); },
    append(items) { s.msgs.push(...items); s.ops.push(`append${items.length}`); },
    insert(i, m) { s.msgs.splice(i, 0, m); s.ops.push(`insert@${i}`); },
    remove(i, n) { s.msgs.splice(i, n); s.ops.push(`remove@${i}x${n}`); },
    changed(id) { s.ops.push('changed'); (s.ids || (s.ids = [])).push(id); },
    tail(id, text) { s.ops.push('tail'); s.tails = (s.tails || '') + text; },
  });
  return s;
}
const textOf = (lm) => lm.chunks.filter((c) => c.type === 'text').map((c) => c.text).join('');
const same = (sk, state) => sk.msgs.length === state.order.length && sk.msgs.every((lm, i) => lm.meta.slot === state.order[i]);

let clock = 0;
const who = (id) => ({ nature: id.startsWith('tool') ? 'tool' : 'agent', name: id.split('_').pop() });
const fm = fakeMirror();
const model = createFeedModel({ open: fm.open, who, now: () => clock });
{
  const mirror = fakeMirror(), shared = createFeedModel({open: mirror.open, who});
  const one = sink(), two = sink(), events = [];
  one.setPending = (id, on) => events.push(['one', id, on]);
  two.setPending = (id, on) => events.push(['two', id, on]);
  const row = mirror.msg(4, 'text');
  mirror.full([row]);
  const detach = shared.attach(one);
  const reject = shared.beginDelete(row.id);
  shared.attach(two);
  check(!shared.beginDelete(row.id) && events.length === 2 && events.every(e => e[2]),
    'одна команда удаления на сообщение во всех видах, в том числе открытых позже');
  detach();
  check(reject() && events.length === 3 && events[2][0] === 'two' && !events[2][2],
    'отказ удалению приходит только в оставшееся место показа');
  const old = shared.beginDelete(row.id);
  mirror.delta({remove: [4]});
  mirror.full([row]);
  const fresh = shared.beginDelete(row.id);
  check(!old() && !shared.beginDelete(row.id) && fresh(), 'устаревший ответ не освобождает новую команду');
  shared.close();
}
const a = sink();
model.attach(a);

// 1. Лента целиком
const m1 = fm.msg(1, 'привет'), m2 = fm.msg(2, 'ответ', { author: 'tool_x' }), m3 = fm.msg(3, 'служебное', { authorKind: AUTHOR.SERVICE, author: null });
fm.full([m1, m2, m3]);
check(a.ops.join() === 'reset' && same(a, fm.state), 'лента целиком → reset, порядок как в зеркале');
check(a.msgs[1].nature === 'tool' && a.msgs[1].name === 'x' && a.msgs[0].author === 'agent_a', 'автор, природа, имя — из зеркала');
check(isServiceMessage(a.msgs[2]) && !isServiceMessage(a.msgs[0]), 'служебное распознаётся');

// 2. Новые в хвост
a.ops = [];
const m4 = fm.msg(4, 'четыре'), m5 = fm.msg(5, 'пять');
fm.delta({ add: [m4, m5] });
check(a.ops.join() === 'append2' && same(a, fm.state), 'новые в хвост → append одной пачкой');

// 3. Сжатие контекста: удалены 1–3, саммари встаёт первым
a.ops = [];
const sum = fm.msg(9, 'САММАРИ');
fm.delta({ remove: [1, 2, 3], add: [sum], order: [9, 4, 5] });
check(a.ops.join() === 'remove@0x3,insert@0' && same(a, fm.state), 'сжатие: удаление пачкой и вставка саммари на место', a.ops.join());
check(textOf(a.msgs[0]) === 'САММАРИ', 'ровно то, что в ленте: саммари на месте удалённых');

// 4. Замена содержимого — тот же объект, changed
a.ops = [];
const obj = a.msgs[1];
const m4b = { ...m4, chunks: [{ kind: 'text', id: null, text: 'четыре (правка)' }] };
fm.delta({ change: [m4b] });
check(a.ops.join() === 'changed' && a.msgs[1] === obj && textOf(obj) === 'четыре (правка)', 'замена: объект тот же, содержимое новое, changed');

// 5. Стрим: хвост допечатывается за REVEAL_MS, отставание не копится
a.ops = []; a.tails = '';
fm.delta({ tails: [{ slot: 5, text: ' и ещё немного текста' }] });
check(textOf(a.msgs[2]) === 'пять' && model.pending(), 'хвост пришёл — сразу не вставлен');
clock += REVEAL_MS / 2; model.tick(clock);
const half = textOf(a.msgs[2]).length - 'пять'.length;
check(half > 0 && half < ' и ещё немного текста'.length, `половина срока — напечатана часть (${half} из ${' и ещё немного текста'.length})`);
fm.delta({ tails: [{ slot: 5, text: ' и вторая порция' }] });       // следующая порция до конца первой
clock += REVEAL_MS; model.tick(clock);
check(textOf(a.msgs[2]) === 'пять и ещё немного текста и вторая порция' && !model.pending(), 'через REVEAL_MS после последней порции — всё напечатано');
check(a.tails === ' и ещё немного текста и вторая порция', 'по ленте ушли ровно дописанные куски, без повторов');
const reveals = a.ops.filter((x) => x === 'tail').length;
check(reveals >= 2, `кусков печати: ${reveals}`);

// 6. Правка во время стрима — сначала допечатать, потом заменить
fm.delta({ tails: [{ slot: 5, text: ' хвост' }] });
const m5b = { ...fm.state.msgs.get(5), chunks: [{ kind: 'text', id: null, text: 'заменено целиком' }] };
fm.delta({ change: [m5b] });
check(!model.pending() && textOf(a.msgs[2]) === 'заменено целиком', 'замена во время стрима: стрим сброшен, текст новый');

// 7. Второе место показа получает ту же ленту и те же объекты
const b = sink();
model.attach(b);
check(b.msgs.length === a.msgs.length && b.msgs.every((x, i) => x === a.msgs[i]), 'второе место: та же лента, те же объекты');

// 8. Перестановка без удаления → лента целиком
a.ops = [];
fm.delta({ order: [5, 9, 4] });
check(a.ops.join() === 'reset' && same(a, fm.state), 'перестановка → reset');

// 9. Хвост с новым чанком (не текстовое дописывание) — как замена
a.ops = [];
const m6 = fm.msg(6, 'с вложением');
fm.delta({ add: [m6] });
check(a.ops.join() === 'append1', 'сообщение для вложения добавлено');
a.ops = [];
const obj6 = a.msgs[a.msgs.length - 1];
fm.delta({ rawTails: [{ slot: 6, chunk: { kind: 'binary', id: 'pic.png', hint: 'image/png', ext: 'png', size: 10, body: 2 } }] });
check(a.ops.join() === 'changed' && a.msgs[a.msgs.length - 1] === obj6, 'хвост с новым чанком → changed, объект тот же', a.ops.join());
check(obj6.chunks.length === 2 && obj6.chunks[1].type === CONTENT_TYPE && obj6.chunks[1].ref.index === 1 && obj6.chunks[1].source === 'pic.png', 'новый чанк — ленивый слот с исходной ссылкой на тело');
const blob = fm.msg(7, '', { chunks: [{ kind: 'binary', id: 'data.bin', hint: 'application/octet-stream', ext: 'bin', size: 99, body: 3 }] });
fm.delta({ add: [blob] });
check(a.msgs[a.msgs.length - 1].chunks[0].type === CONTENT_TYPE && a.msgs[a.msgs.length - 1].chunks[0].mime === 'application/octet-stream', 'неизвестная подсказка тоже допускает ленивое распознавание');

// 9б. Стрим новыми текстовыми чанками (режим «appended» источника) — тоже допечатывается
a.ops = [];
const m8 = fm.msg(8, 'начало');
fm.delta({ add: [m8] });
const obj8 = a.msgs[a.msgs.length - 1];
a.ops = [];
fm.delta({ rawTails: [{ slot: 8, chunk: { kind: 'text', id: null, text: ' второй' } }] });
fm.delta({ rawTails: [{ slot: 8, chunk: { kind: 'text', id: null, text: ' третий' } }] });
check(a.ops.length === 0 && obj8.chunks.length === 1 && model.pending(), 'новые текстовые чанки — не сразу');
clock += 1; model.tick(clock);
clock += REVEAL_MS; model.tick(clock);
check(obj8.chunks.map((c) => c.text).join('|') === 'начало| второй| третий' && !model.pending(), 'все чанки допечатаны по отдельности', obj8.chunks.map((c) => c.text).join('|'));
check(a.ops.includes('changed') && obj8.chars === 'начало второй третий'.length, 'новый слот — changed, вес верный', a.ops.join());


// 9в. Размышление (Р-10): подряд идущие чанки-размышления — одна складка; закрыта, когда за ней есть ответ
{
  const receiving = (on) => [{ area: 'semilocal', name: 'inference.token_receiving', owner: 'inference', value: on }];
  const m = { slot: 50, sgen: 1, id: 'mt', authorKind: AUTHOR.ACTIVITY, author: 'agent_a', timeUs: 0, gen: 1, meta: receiving(true),
    chunks: [{ kind: 'text', id: null, text: 'думаю', thinking: true }, { kind: 'text', id: null, text: ' ещё', thinking: true }] };
  const open = toLibMessage(m, who);
  check(open.chunks.length === 1 && open.chunks[0].text === THINK_OPEN + 'думаю ещё', 'размышление в конце, сообщение пишется — одна открытая складка');
  m.meta = receiving(false);
  check(toLibMessage(m, who).chunks[0].text === THINK_OPEN + 'думаю ещё' + THINK_CLOSE, 'сообщение дописано — складка закрыта (не мигает вечно)');
  m.meta = undefined;
  check(toLibMessage(m, who).chunks[0].text.endsWith(THINK_CLOSE), 'нет признака «пишется» — складка закрыта');
  const raw = toLibMessage({ ...m, chunks: [{ kind: 'text', id: null, text: '<think>долго думаю' }] }, who);
  check(raw.chunks[0].text === '<think>долго думаю', 'текст модели не разбирается: теги — дело модуля инференса');
  m.meta = receiving(true);
  m.chunks.push({ kind: 'text', id: null, text: 'ответ' });
  const closed = toLibMessage(m, who);
  check(closed.chunks.length === 2 && closed.chunks[0].text === THINK_OPEN + 'думаю ещё' + THINK_CLOSE && closed.chunks[1].text === 'ответ',
    'за размышлением ответ — складка закрыта, ответ отдельно');
  check(closed.chunks[0].text.startsWith(open.chunks[0].text), 'закрытие — дописывание (стрим идёт хвостом)');
}

// 9г. Служебное (владелец, 29.10 и 30.10): пачка роли и навыка — группа ленты (lm.meta.group), право и запрет —
// свой спойлер «право / запрет на инструмент», вызов тула — спойлер вызова. Признаки — мета; запрет — строка формата
// права «deny: true»
{
  const fold = (cap, text) => FOLD_OPEN.replace('*', cap) + text + FOLD_CLOSE;
  const meta = (...e) => e.map(([area, name, owner, value]) => ({ area, name, owner, value }));
  const base = { slot: 60, sgen: 1, id: 'mf', authorKind: AUTHOR.NONE, author: null, timeUs: 0, gen: 1 };
  const role = toLibMessage({ ...base, meta: meta(['global', 'type', null, 'system'], ['semilocal', 'role', 'roles', 'concierge']),
    chunks: [{ kind: 'text', id: null, text: 'проза роли' }] }, who);
  check(role.chunks[0].text === 'проза роли', 'проза роли — без своего спойлера', role.chunks[0].text);
  check(JSON.stringify(role.meta.group) === '["role","concierge"]', 'проза роли — в группе роли');
  const right = toLibMessage({ ...base, meta: meta(['global', 'type', null, 'tool'], ['semilocal', 'role', 'roles', 'concierge']),
    chunks: [{ kind: 'text', id: null, text: 'tool: x' }] }, who);
  check(right.chunks[0].text === fold('right|', 'tool: x'), 'право роли — спойлер «право на инструмент»');
  check(JSON.stringify(right.meta.group) === '["role","concierge"]', 'право роли — в той же группе');
  const deny = toLibMessage({ ...base, meta: meta(['global', 'type', null, 'tool'], ['semilocal', 'role', 'roles', 'concierge']),
    chunks: [{ kind: 'text', id: null, text: 'tool: x\ndeny: true\n' }] }, who);
  check(deny.chunks[0].text === fold('deny|', 'tool: x\ndeny: true\n'), 'запрет — спойлер «запрет на инструмент»');
  const nested = toLibMessage({ ...base, meta: meta(['global', 'type', null, 'tool']),
    chunks: [{ kind: 'text', id: null, text: 'tool: x\narguments:\n  a:\n    deny: true\n' }] }, who);
  check(nested.chunks[0].text.startsWith(FOLD_OPEN.replace('*', 'right|')), 'deny не верхнего уровня — не запрет');
  const skill = toLibMessage({ ...base, meta: meta(['global', 'skill_name', null, 'pdf'], ['semilocal', 'role', 'roles', 'concierge']),
    chunks: [{ kind: 'text', id: null, text: 'методичка' }] }, who);
  check(skill.chunks[0].text === 'методичка' && JSON.stringify(skill.meta.group) === '["skill","pdf"]', 'проза навыка — в группе навыка');
  const loose = toLibMessage({ ...base, meta: meta(['global', 'type', null, 'tool']), chunks: [{ kind: 'text', id: null, text: 'tool: y' }] }, who);
  check(loose.chunks[0].text === fold('right|', 'tool: y') && loose.meta.group === null, 'право вне роли — спойлер без группы');
  const plain = toLibMessage({ ...base, chunks: [{ kind: 'text', id: null, text: 'привет' }] }, who);
  check(plain.chunks[0].text === 'привет' && plain.meta.group === null, 'обычное сообщение — без спойлера и группы');
  // вызов: текстовый — слоты под сообщением; имя тула — из слота
  const fm2 = fakeMirror();
  const model2 = createFeedModel({ open: fm2.open, who });
  const s2 = sink(); model2.attach(s2);
  const call = fm2.msg(1, 'tool: read_file');
  fm2.full([call]);
  check(model2.list[0].chunks[0].text === 'tool: read_file', 'вызов без слота — ещё не вызов');
  const slot = { ...fm2.msg(2, ''), author: 'tool_x', chunks: [], meta: meta(['semilocal', 'answer', 'recognizer', true], ['semilocal', 'recognizer.tool', 'recognizer', 'read_file']) };
  fm2.delta({ add: [slot] });
  // блок вызова (владелец 03.11): вызов — своей строкой «id#call», он и ответ — одна группа ленты; в сообщении
  // кроме вызова ничего нет — строки сообщения нет вовсе
  const L2 = model2.list;
  check(L2.length === 2 && L2[0].id.endsWith('#call') && L2[0].chunks[0].text === 'tool: read_file' && L2[0].chunks[0].raw,
    'вызов — своей строкой, буквально', L2.map((r) => r.id).join(' '));
  check(L2[1].meta.answerTool === 'read_file' && JSON.stringify(L2[0].meta.group) === JSON.stringify(L2[1].meta.group)
    && L2[0].meta.group[0] === 'call' && L2[0].meta.group[1] === 'read_file', 'вызов и ответ — одна группа «Вызов тула read_file»');
  check(L2[0].meta.group[3] === true, 'ответа нет — блок ждёт');
  s2.ops = []; s2.ids = [];
  fm2.delta({ change: [{ ...slot, chunks: [{ kind: 'text', id: null, text: 'содержимое' }] }] });
  check(model2.list[1].meta.group[3] === false, 'ответ пришёл — блок не ждёт');
  check(s2.ids.includes(L2[0].id) && !s2.ops.includes('remove@0x1') && s2.msgs[0] === L2[0], 'изменение заголовка группы сохраняет строку вызова', JSON.stringify(s2.ops));
  // вызов полем модели: проза — в сообщении, вызов — своей строкой под ним, с первого токена
  const fm3 = fakeMirror();
  const model3 = createFeedModel({ open: fm3.open, who });
  const s3 = sink(); model3.attach(s3);
  const said = { ...fm3.msg(1, ''), chunks: [{ kind: 'text', id: null, text: 'сейчас прочитаю' }, { kind: 'text', id: null, text: '{"name":"read_file"}', field: 'tool_calls' }] };
  fm3.full([said]);
  const L3 = model3.list;
  check(L3.length === 2 && L3[0].chunks.length === 1 && L3[0].chunks[0].text === 'сейчас прочитаю' && L3[1].id === `${L3[0].id}#call`,
    'поле tool_calls — вызов своей строкой сразу', L3.map((r) => r.id).join(' '));
  check(L3[1].meta.group[3] === true && L3[1].meta.group[1] === '', 'слотов ещё нет — блок ждёт, имени нет');
  // ответ вставлен; потом ещё сообщение посредине; потом удаление вызова (сжатие) — строки и операции сходятся
  const slot3 = { ...fm3.msg(2, ''), author: 'tool_x', chunks: [{ kind: 'text', id: null, text: 'ответ' }], meta: meta(['semilocal', 'answer', 'recognizer', true], ['semilocal', 'recognizer.tool', 'recognizer', 'read_file']) };
  fm3.delta({ add: [slot3] });
  check(model3.list.map((r) => r.id).join(' ') === [L3[0].id, L3[1].id, model3.list[2].id].join(' ') && model3.list[2].meta.group[1] === 'read_file', 'ответ встал в блок');
  const view = () => s3.msgs.map((r) => r.id).join(' ');
  check(view() === model3.list.map((r) => r.id).join(' '), 'место показа видит те же строки', view());
  fm3.delta({ remove: [1] });
  check(model3.list.length === 1 && model3.list[0].meta.answerTool === 'read_file' && model3.list[0].meta.group === null, 'сообщение ушло — с ним строка вызова, ответ без блока', model3.list.map((r) => r.id).join(' '));
  check(view() === model3.list.map((r) => r.id).join(' '), 'место показа после удаления — то же', view());
  fm3.full([said, slot3]);
  check(model3.list.length === 3 && view() === model3.list.map((r) => r.id).join(' '), 'перемотка (лента целиком) — проекция заново', view());
  const originals = [3, 4].map((index) => ({ ...fm3.msg(index, ''), meta: meta(
    ['semilocal', 'compress.old_chunks', 'compress', true],
    ['semilocal', 'compress.old_chunks.info', 'compress', { batch: 'archive-message' }]) }));
  fm3.full([said, ...originals, slot3]);
  check(model3.list[2].meta.group[0] === 'call' && model3.list[2].meta.group[3] === false,
    'архив между вызовом и ответом не разрывает пару');
  check(model3.list.slice(3).length === 2 && model3.list.slice(3).every((row) =>
    JSON.stringify(row.meta.group) === '["originals","archive-message"]'), 'оригиналы после блока одной группой');
}

// 10. Пустая дельта — без операций
a.ops = [];
fm.delta({});
check(a.ops.length === 0, 'пустая дельта — ничего не делает');

// 11. Отключение стока — операции больше не приходят
const offB = model.attach(sink());
offB();
check(true, 'отключение без ошибок');

// --- 12. Сквозная сверка: макет → ядро (как в воркере) → лента зеркала → модель → «лента» -------------------------
// Сток рисует как Feed: снимок текста при reset/append/insert/changed, tail дописывает в последний текстовый слот.
// После паузы источника и допечатки всё, что «на экране», должно совпадать с лентой зеркала один в один.
function renderSink() {
  const shown = [];          // [{lm, texts: [строки слотов]}]
  const snap = (lm) => ({ lm, texts: lm.chunks.map((c) => (c.type === 'text' ? c.text : `[${c.type}:${c.id}]`)) });
  const byId = (id) => shown.find((r) => r.lm.id === id);
  return {
    shown, ops: { tail: 0, changed: 0, insert: 0, remove: 0, append: 0, reset: 0 },
    reset(list) { shown.length = 0; shown.push(...list.map(snap)); this.ops.reset++; },
    append(items) { shown.push(...items.map(snap)); this.ops.append++; },
    insert(i, m) { shown.splice(i, 0, snap(m)); this.ops.insert++; },
    remove(i, n) { shown.splice(i, n); this.ops.remove++; },
    changed(id) { const r = byId(id); if (r) Object.assign(r, snap(r.lm)); this.ops.changed++; },
    tail(id, text) {
      const r = byId(id); this.ops.tail++;
      if (!r) return;
      for (let i = r.lm.chunks.length - 1; i >= 0; i--) if (r.lm.chunks[i].type === 'text') { r.texts[i] += text; return; }
    },
  };
}
const plainTexts = (m, calls = null) => toLibMessage(m, who, calls).chunks.map((x) => (x.type === 'text' ? x.text : `[${x.type}:${x.id}]`));
// строки сообщения в проекции ленты (feed-model.js): само сообщение (если в нём что-то осталось) и строка вызова
const textsOf = (chunks) => chunks.map((x) => (x.type === 'text' ? x.text : `[${x.type}:${x.id}]`));
function rowsOfMessage(m, calls) {
  const lm = toLibMessage(m, who, calls);
  const out = [];
  if (!lm.meta.callChunks || lm.chunks.length) out.push(textsOf(lm.chunks));
  if (lm.meta.callChunks) out.push(textsOf(lm.meta.callChunks));
  return out;
}

async function endToEnd(scenario, streaming) {
  const states = new Map(), models = new Map(), sinks = new Map(), listeners = new Map();
  let core, packs = 0, maxPending = 0, subscribed = false;
  const done = new Promise((resolve) => {
    core = createCore((msg) => {
      if (msg.type !== 'pack') return;
      packs++;
      for (const f of msg.feeds) {
        const st = states.get(f.id);
        if (st) { const d = applyFeedPack(st, f); listeners.get(f.id)(st, d); }
      }
      if (!subscribed && msg.rows.id.length) {   // первая пачка со строками (I-кадр): подписаться на ленты агентов и тулов
        subscribed = true;
        const r = msg.rows; let ag = 0, tl = 0;
        for (let i = 0; i < r.id.length; i++) {
          const k = r.kind[i];
          if (!((k === KIND.AGENT && ag < 24 && ++ag) || (k === KIND.TOOL && tl < 3 && ++tl))) continue;
          const id = r.id[i];
          states.set(id, createFeedState(id));
          const model = createFeedModel({ open: (fn) => { listeners.set(id, fn); return () => {}; }, who });
          const sk = renderSink();
          model.attach(sk);
          models.set(id, model); sinks.set(id, sk);
          core.onMessage({ type: 'subscribe', id });
        }
      }
      for (const m of models.values()) { if (packs % 3) m.tick(); if (m.pending()) maxPending++; }
      setTimeout(() => core.onMessage({ type: 'ack' }), 0);
    });
    core.onMessage({ type: 'start', source: { kind: 'mock', scenario, seed: 7, streaming, periodMs: 4 } });
    setTimeout(() => { core.onMessage({ type: 'pause', on: true }); setTimeout(resolve, 400); }, scenario === 'longfeeds' ? 2500 : 3000);
  });
  await done;
  const far = performance.now() + 10 * REVEAL_MS;
  for (const m of models.values()) m.tick(far);
  const problems = [];
  let msgs = 0;
  const total = { tail: 0, changed: 0, insert: 0, remove: 0, append: 0, reset: 0 };
  for (const [id, st] of states) {
    const sk = sinks.get(id);
    for (const k in total) total[k] += sk.ops[k];
    if (st.closed) continue;
    // ожидаемые строки — проекция ленты: сообщение и (если в нём вызов) строка вызова под ним
    const want = [];
    for (let i = 0; i < st.order.length; i++) {
      const calls = [];
      for (let j = i + 1; j < st.order.length; j++) { const tool = answerToolOf(st.msgs.get(st.order[j])); if (tool === null) break; calls.push(tool); }
      const self = answerToolOf(st.msgs.get(st.order[i])) !== null;
      want.push(...rowsOfMessage(st.msgs.get(st.order[i]), !self && calls.length ? calls : null));
    }
    if (sk.shown.length !== want.length) { problems.push(`${id}: на экране ${sk.shown.length} строк, в проекции ленты ${want.length}`); continue; }
    for (let i = 0; i < want.length; i++) {
      const w = want[i].join('¦'), got = sk.shown[i].texts.join('¦');
      if (w !== got) { problems.push(`${id}#${i}: «${got.slice(-40)}» ≠ «${w.slice(-40)}»`); break; }
      msgs++;
    }
  }
  check(problems.length === 0 && msgs > 0,
    `сквозная ${scenario}/${streaming}: ${packs} пачек, ${states.size} лент, ${msgs} сообщений; операции ${JSON.stringify(total)}; тактов с допечаткой ${maxPending}`,
    problems.slice(0, 5).join('\n'));
  if (scenario === 'calm') check(total.tail > 0, `${scenario}/${streaming}: стрим дошёл до ленты кусками`);
}

await endToEnd('calm', 'changed');
await endToEnd('calm', 'appended');
await endToEnd('longfeeds', 'changed');

console.log(failed ? `\nПРОВАЛЕНО: ${failed}` : '\nвсё прошло');
process.exit(failed ? 1 : 0);
