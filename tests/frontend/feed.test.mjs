// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Модель ленты (src/views/feed/feed-model.js): операции для Feed сходятся с лентой зеркала; плавный стрим.
// Зеркало — подделка, которая ведёт себя как mirror.applyFeed (полная лента, дельта: изменённые, хвосты, порядок).
// Запуск: node tests/frontend/feed.test.mjs
import { createFeedModel, REVEAL_MS } from '../../modules/gui/frontend/src/views/feed/feed-model.js';
import { isServiceMessage, toLibMessage, THINK_OPEN, THINK_CLOSE } from '../../modules/gui/frontend/src/views/feed/chunks.js';
import { AUTHOR } from '../../modules/gui/frontend/src/world/world.js';
import { createFeedState, applyFeedPack } from '../../modules/gui/frontend/src/mirror/feed-state.js';
import { createCore } from '../../modules/gui/frontend/src/world/core.js';
import { KIND } from '../../modules/gui/frontend/src/world/world.js';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };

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
    changed() { s.ops.push('changed'); },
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
check(obj6.chunks.length === 2 && obj6.chunks[1].type === 'body-image' && obj6.chunks[1].ref.index === 1, 'новый чанк — картинка со ссылкой на тело');
const blob = fm.msg(7, '', { chunks: [{ kind: 'binary', id: 'data.bin', hint: 'application/octet-stream', ext: 'bin', size: 99, body: 3 }] });
fm.delta({ add: [blob] });
check(a.msgs[a.msgs.length - 1].chunks[0].type === 'blob', 'незнакомый тип — blob (плашка «Скачать»)');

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
  const m = { slot: 50, sgen: 1, id: 'mt', authorKind: AUTHOR.ACTIVITY, author: 'agent_a', timeUs: 0, gen: 1,
    chunks: [{ kind: 'text', id: null, text: 'думаю', thinking: true }, { kind: 'text', id: null, text: ' ещё', thinking: true }] };
  const open = toLibMessage(m, who);
  check(open.chunks.length === 1 && open.chunks[0].text === THINK_OPEN + 'думаю ещё', 'размышление в конце — одна открытая складка');
  m.chunks.push({ kind: 'text', id: null, text: 'ответ' });
  const closed = toLibMessage(m, who);
  check(closed.chunks.length === 2 && closed.chunks[0].text === THINK_OPEN + 'думаю ещё' + THINK_CLOSE && closed.chunks[1].text === 'ответ',
    'за размышлением ответ — складка закрыта, ответ отдельно');
  check(closed.chunks[0].text.startsWith(open.chunks[0].text), 'закрытие — дописывание (стрим идёт хвостом)');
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
const plainTexts = (m) => toLibMessage(m, who).chunks.map((x) => (x.type === 'text' ? x.text : `[${x.type}:${x.id}]`));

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
    if (sk.shown.length !== st.order.length) { problems.push(`${id}: на экране ${sk.shown.length}, в ленте ${st.order.length}`); continue; }
    for (let i = 0; i < st.order.length; i++) {
      const want = plainTexts(st.msgs.get(st.order[i])).join('¦'), got = sk.shown[i].texts.join('¦');
      if (want !== got) { problems.push(`${id}#${i}: «${got.slice(-40)}» ≠ «${want.slice(-40)}»`); break; }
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
