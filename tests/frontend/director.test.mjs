// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Режиссёр, слой 1: области интереса и их очки (views/graph/director.js, rankRegions — чистая функция).
import { rankRegions, pickProbs, PICK } from '../../modules/gui/frontend/src/views/graph/director.js';
import { pickIdiom, shotMs, IDIOMS } from '../../modules/gui/frontend/src/views/graph/director-shots.js';
import { createRng } from '../../modules/gui/frontend/src/core/rng.js';

let fails = 0;
const check = (ok, name) => { console.log((ok ? 'ok   ' : 'FAIL ') + name); if (!ok) fails++; };
const snap = (o) => ({ now: 100000, agents: [], tools: [], pairs: [], broods: [], shownAt: () => undefined, ...o,
  heat: (id) => (o.heat && o.heat[id]) || 0 });

// тихо — областей нет
check(rankRegions(snap({ agents: [{ id: 'a', room: 'r' }] })).length === 0, 'тихий мир — областей нет');

// один горячий агент с тулом — крупный план, в кадре и тул; подпись — про тул, если он горячее половины агента
{
  const r = rankRegions(snap({ agents: [{ id: 'a', room: 'r' }], tools: [{ id: 't1', emitter: 'a' }, { id: 't2', emitter: 'a' }],
    heat: { a: 4, t1: 3, t2: 0.01 } }));
  check(r.length === 1 && r[0].type === 'solo', 'горячий агент — solo');
  check(r[0].ids.includes('t1') && !r[0].ids.includes('t2'), 'в кадре — горячий тул, холодный — нет');
  check(r[0].info.tool === 't1', 'подпись — «вызывает тул»');
}

// пара, которая переписывается, — диалог, и он важнее одиночек той же силы
{
  const r = rankRegions(snap({ agents: [{ id: 'a', room: 'r' }, { id: 'b', room: 'r' }], pairs: [['a', 'b', 5]], heat: { a: 3, b: 3 } }));
  check(r[0].type === 'dialog' && r[0].ids.length === 2, 'пара по стрелке — dialog первым');
}

// родились дети — brood: родитель и дети в кадре
{
  const r = rankRegions(snap({ agents: [{ id: 'p', room: 'r' }, { id: 'k1', room: 'r' }, { id: 'k2', room: 'r' }],
    broods: [{ id: 'p', kids: ['k1', 'k2'], h: 6 }], heat: { p: 1 } }));
  const b = r.find((x) => x.type === 'brood');
  check(b && b.ids.join() === 'p,k1,k2' && b.info.n === 2, 'родились дети — brood с родителем и детьми');
}

// комната, где горячо у нескольких, — crowd (не больше 6 в кадре)
{
  const agents = [], heat = {};
  for (let i = 0; i < 9; i++) { agents.push({ id: 'g' + i, room: 'R' }); heat['g' + i] = 1.5; }
  const r = rankRegions(snap({ agents, heat }));
  const c = r.find((x) => x.type === 'crowd');
  check(c && c.ids.length === 4 && c.info.n === 9, 'толкучка в комнате — crowd, в кадре 4 из 9');
  // кучно: самый горячий и ближайшие к нему, а не просто самые горячие
  heat.g0 = 3;
  const P = { g0: [0, 0], g1: [900, 0], g2: [10, 0], g3: [20, 0], g4: [800, 0], g5: [30, 0], g6: [700, 0], g7: [600, 0], g8: [500, 0] };
  const r2 = rankRegions(snap({ agents, heat, pos: (id) => ({ x: P[id][0], y: P[id][1] }) }));
  const c2 = r2.find((x) => x.type === 'crowd');
  check(c2 && c2.ids.join() === 'g0,g2,g3,g5', 'толкучка снимается кучно — горячий и его ближайшие соседи');
}

// «активные» в толкучке — только те, кто пишет: спящий с жаром (получил письмо, только родился) не в счёт (30.10)
{
  const agents = [{ id: 'w1', room: 'R', busy: true }, { id: 'w2', room: 'R', busy: true }, { id: 'z', room: 'R', busy: false }];
  const heat = { w1: 2, w2: 2, z: 3 };
  check(!rankRegions(snap({ agents, heat })).some((x) => x.type === 'crowd'), 'двое пишут, третий спит — не толкучка');
  agents.push({ id: 'w3', room: 'R', busy: true }); heat.w3 = 2;
  const c = rankRegions(snap({ agents, heat })).find((x) => x.type === 'crowd');
  check(c && c.info.n === 3 && !c.ids.includes('z'), 'трое пишут — толкучка, активных 3, спящего в кадре нет');
}

// новизна: только что показанная область дешевле той же, но давно не виденной
{
  const base = { agents: [{ id: 'a', room: 'r' }, { id: 'b', room: 'r' }], heat: { a: 5, b: 5 } };
  const r = rankRegions(snap({ ...base, shownAt: (k) => (k === 'solo:a' ? 99000 : undefined) }));
  check(r[0].key === 'solo:b', 'только что показанное — дешевле: первым другой');
}

// идиомы: веса соблюдаются, недавние — реже, новая область не начинается с ближнего
{
  const rng = createRng(7), n = {};
  for (let i = 0; i < 4000; i++) { const x = pickIdiom('solo', rng, [], false); n[x.id] = (n[x.id] || 0) + 1; }
  check(Math.abs(n['solo:0'] / 4000 - 0.40) < 0.03 && Math.abs(n['solo:3'] / 4000 - 0.15) < 0.03, 'идиомы — по весам (' + JSON.stringify(n) + ')');
  let m = 0;
  for (let i = 0; i < 4000; i++) if (pickIdiom('solo', rng, ['solo:0'], false).id === 'solo:0') m++;
  check(m / 4000 < 0.30, 'недавняя идиома — вдвое реже (' + (m / 4000).toFixed(2) + ')');
  let cu = 0;
  for (let i = 0; i < 2000; i++) if (pickIdiom('solo', rng, [], true).shots[0].size === 'CU') cu++;
  check(cu === 0, 'новая область — первым не ближний план');
  check(Object.keys(IDIOMS).every((k) => IDIOMS[k].length > 0), 'идиомы у всех видов областей');
}
// длительность плана: в пределах, герои добавляют время, темп «кипит» короче
{
  const rng = createRng(3), avg = (f) => { let s = 0; for (let i = 0; i < 3000; i++) s += f(); return s / 3000; };
  const one = avg(() => shotMs('MS', 1, 1, rng)), four = avg(() => shotMs('MS', 4, 1, rng)), busy = avg(() => shotMs('MS', 1, 0.7, rng));
  check(one > 5500 && one < 8000, 'средний план ≈ 7 с (' + Math.round(one) + ')');
  check(four > one + 2500, 'четверо в кадре — дольше (' + Math.round(four) + ')');
  check(busy < one, 'кипит — короче (' + Math.round(busy) + ')');
  let lo = Infinity; for (let i = 0; i < 3000; i++) lo = Math.min(lo, shotMs('CU', 1, 0.7, rng));
  check(lo >= 4000, 'не короче 4 с (' + Math.round(lo) + ')');
}

// розыгрыш сцены — доли с порогами (владелец 06.11): не больше 80 %, не меньше min(15 %, 30 % / число сцен)
{
  const near = (a, b) => Math.abs(a - b) < 1e-6;
  const sum = (p) => p.reduce((s, v) => s + v, 0);
  const two = pickProbs([100, 0.01]);
  check(near(sum(two), 1) && Math.abs(two[0] - 0.8) < 1e-6 && Math.abs(two[1] - 0.2) < 1e-6, 'двое: работающий 80 %, бездельник 20 % (' + two.map((v) => v.toFixed(3)) + ')');
  const hot = pickProbs([1000, 1, 1, 1]);
  check(near(sum(hot), 1) && hot[0] <= PICK.maxP + 1e-9 && near(hot[0], 1 - 3 * PICK.floorTotal / 4), 'один горячий из четырёх — не больше 80 %, тихим — их пол (' + hot.map((v) => v.toFixed(3)) + ')');
  check(hot.slice(1).every((v) => v >= Math.min(PICK.minP, PICK.floorTotal / 4) - 1e-9), 'тихие — не ниже пола');
  const many = pickProbs([50, ...new Array(99).fill(0.01)]);
  check(near(sum(many), 1) && many.every((v) => v > 0) && many[0] <= PICK.maxP && many.slice(1).reduce((a, v) => a + v, 0) <= PICK.floorTotal + 1e-6, 'сто сцен: никто не ноль, горячий ≤ 80 %, тихие вместе ≤ 30 %');
  check(JSON.stringify(pickProbs([5])) === '[1]', 'одна сцена — она');
  const even = pickProbs([2, 2, 2]);
  check(even.every((v) => near(v, 1 / 3)), 'равные — поровну');
}

if (fails) { console.log(fails + ' провалов'); process.exit(1); }
