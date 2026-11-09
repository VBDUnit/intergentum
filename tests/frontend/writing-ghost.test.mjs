// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// «Пишет вызов тула…» — временный блок в хвосте ленты (writing-ghost.js) над своим хвостом места показа (local-tail.js).
// Feed либы — фейк-массив с теми же операциями. Проверяется: блок встаёт после тишины генерации, а не на первом такте;
// уходит в том же такте, когда пришло что угодно, и пришедшее встаёт на его место; сообщения модели всегда перед
// своими, черновик — после блока; конец генерации, перезапись ленты, уход с активности.
// Запуск: node tests/frontend/writing-ghost.test.mjs
import { createLocalTail } from '../../modules/gui/frontend/src/views/feed/local-tail.js';
import { createWritingGhost, SILENT_MS } from '../../modules/gui/frontend/src/views/feed/writing-ghost.js';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };

function fakeFeed() {
  const msgs = [];
  return {
    msgs,
    setMessages(list) { msgs.length = 0; msgs.push(...list); },
    append(items) { msgs.push(...items); },
    insertAt(i, m) { msgs.splice(i, 0, m); },
    removeAt(i, n) { msgs.splice(i, n); },
  };
}
// часы и таймеры теста
let clock = 0;
const timers = new Map();
let seq = 0;
const later = (fn, ms) => { const h = ++seq; timers.set(h, { at: clock + ms, fn }); return h; };
const cancel = (h) => { timers.delete(h); };
function advance(ms) {
  const until = clock + ms;
  for (;;) {
    let next = null;
    for (const [h, t] of timers) if (t.at <= until && (!next || t.at < next[1].at)) next = [h, t];
    if (!next) break;
    timers.delete(next[0]); clock = next[1].at; next[1].fn();
  }
  clock = until;
}

function rig() {
  const feed = fakeFeed();
  const tail = createLocalTail(feed);
  const phase = { value: null };
  let n = 0;
  const ghost = createWritingGhost({ tail, phaseOf: () => (phase.value ? { phase: phase.value } : null),
    make: (id) => ({ id: `writing:${++n}`, author: id }), now: () => clock, later, cancel });
  const ids = () => feed.msgs.map((m) => m.id);
  return { feed, tail, phase, ghost, ids };
}
const M = (id) => ({ id });

// 1. Генерация началась — блок не сразу, а после тишины; пришёл вызов — блок ушёл, вызов на его месте
{
  const { tail, phase, ghost, ids } = rig();
  tail.reset([M('a'), M('b')]);
  ghost.bind('agent_x');
  phase.value = 'receiving'; ghost.sync();
  advance(SILENT_MS - 200);
  check(!ghost.ghost, 'до тишины блока нет', ids());
  advance(400);
  check(ghost.ghost && ids().join() === 'a,b,writing:1', 'тишина — блок в хвосте', ids());
  ghost.fed(); tail.append([M('call')]);
  check(!ghost.ghost && ids().join() === 'a,b,call', 'пришёл вызов — встал на место блока', ids());
  advance(SILENT_MS + 100);
  check(ghost.ghost && ids().join() === 'a,b,call,writing:2', 'снова тихо — снова блок', ids());
  phase.value = 'done'; ghost.sync();
  check(!ghost.ghost && ids().join() === 'a,b,call', 'генерация кончилась — блок ушёл', ids());
}

// 2. Порядок «сток после блока»: сначала операция модели, потом fed — позиции сходятся так же
{
  const { tail, phase, ghost, ids } = rig();
  tail.reset([M('a')]);
  ghost.bind('agent_x');
  phase.value = 'receiving'; ghost.sync();
  advance(SILENT_MS + 50);
  tail.append([M('call')]); ghost.fed();
  check(ids().join() === 'a,call', 'операция модели до fed — вызов перед блоком, блок убран', ids());
}

// 3. Неотправленный черновик (свой) стоит после блока; модель вставляет перед обоими; удаление по индексу модели
{
  const { tail, phase, ghost, ids } = rig();
  tail.reset([M('a'), M('b')]);
  tail.add(M('unsent'));
  ghost.bind('agent_x');
  phase.value = 'receiving'; ghost.sync();
  advance(SILENT_MS + 50);
  check(ids().join() === 'a,b,writing:1,unsent', 'блок — сразу за лентой модели, черновик после', ids());
  tail.insert(1, M('mid'));
  check(ids().join() === 'a,mid,b,writing:1,unsent', 'вставка модели по её индексу не задевает свои', ids());
  tail.remove(0, 1);
  check(ids().join() === 'mid,b,writing:1,unsent' && tail.modelLen === 2, 'удаление модели по её индексу', ids());
  ghost.fed(); tail.append([M('c')]);
  check(ids().join() === 'mid,b,c,unsent', 'пришло — блок ушёл, новое перед черновиком', ids());
}

// 4. Перезапись ленты (reset) при живом блоке: блок уходит, свои остальные остаются; тишина меряется заново
{
  const { tail, phase, ghost, ids } = rig();
  tail.reset([M('a')]);
  tail.add(M('unsent'));
  ghost.bind('agent_x');
  phase.value = 'receiving'; ghost.sync();
  advance(SILENT_MS + 50);
  ghost.fed(); tail.reset([M('x'), M('y')]);
  check(ids().join() === 'x,y,unsent' && !ghost.ghost, 'reset — блок убран, черновик на месте', ids());
  advance(SILENT_MS - 100);
  check(!ghost.ghost, 'после reset тишина считается заново', ids());
  advance(200);
  check(ids().join() === 'x,y,writing:2,unsent', 'и блок возвращается', ids());
}

// 5. Тишина от начала генерации, а не от последнего сообщения: давно тихая лента не даёт блока на первом такте
{
  const { tail, phase, ghost, ids } = rig();
  tail.reset([M('a')]);
  ghost.bind('agent_x');
  advance(60000);                       // лента молчит минуту, генерации нет
  phase.value = 'receiving'; ghost.sync();
  check(!ghost.ghost, 'генерация только началась — блока нет', ids());
  advance(SILENT_MS + 50);
  check(!!ghost.ghost, 'тишина в генерации — блок', ids());
}

// 6. Уход с активности: таймер погашен, повторный bind начинает с нуля
{
  const { feed, tail, phase, ghost, ids } = rig();
  tail.reset([M('a')]);
  ghost.bind('agent_x');
  phase.value = 'receiving'; ghost.sync();
  ghost.unbind(); tail.clear(); feed.setMessages([]);
  advance(SILENT_MS * 3);
  check(ids().length === 0 && !ghost.ghost, 'после ухода блок не появляется', ids());
  tail.reset([M('b')]);
  ghost.bind('agent_y');
  advance(SILENT_MS + 50);
  check(ids().join() === 'b,writing:1', 'новая активность — блок после её тишины', ids());
}

if (failed) { console.log(`\n${failed} провал(ов)`); process.exit(1); }
console.log('\nвсе проверки прошли');
