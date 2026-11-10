// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Цвет агента подбирается к ближайшему агенту вверх по родословной, тулы между ними пропускаются (владелец,
// 10.11.2026). Агенты, созданные кнопкой окна, рождаются эмиттером-тулом create_agent (он ещё жив) — раньше они брали
// холодный оттенок этого тула и не были друг другу братьями. Теперь — верхние агенты, братья: цвета идут по ряду радуги.
// Зеркало мира — подставное (поля, которые читает activity-color.js).
// Запуск: node tests/frontend/activity-colors-lineage.test.mjs
globalThis.document = { documentElement: { dataset: {} } };
const { createActivityColors } = await import('../../modules/gui/frontend/src/views/activity-color.js');
const { KIND } = await import('../../modules/gui/frontend/src/world/world.js');
const { RAINBOW, hexToOklch } = await import('../../modules/gui/frontend/src/views/color-pick.js');

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };

const A = { id: [], kind: [], emitter: [], room: [], root: [], present: [], lineage: [], meta: [], toolName: [], owner: [], created: [] };
const byId = new Map();
let watcher = null;
const mirror = { A, byId, watch(fn) { watcher = fn; return () => {}; } };
const card = (slot) => ({ kind: A.kind[slot] === KIND.AGENT ? 'agent' : A.kind[slot] === KIND.TOOL ? 'tool' : 'room',
  id: A.id[slot], room: '', toolName: A.toolName[slot] || '' });
function add(id, kind, emitter, toolName = '', owner = '') {
  const s = A.id.length;
  A.id.push(id); A.kind.push(kind); A.emitter.push(emitter); A.room.push(-1); A.root.push(-1); A.present.push(1);
  A.meta.push([]); A.toolName.push(toolName); A.owner.push(owner); A.created.push(s);
  A.lineage.push(emitter >= 0 ? [...A.lineage[emitter], card(emitter)] : []);
  byId.set(id, s);
  return s;
}
const born = (...slots) => watcher({ world: false, gone: [], created: slots, attr: [] });

const colors = createActivityColors(mirror);
const gui = add('tool_gui', KIND.TOOL, -1, 'launch_gui', 'gui');
born(gui);
const tops = [];
for (let i = 0; i < 4; i++) {
  const spawn = add('tool_create' + i, KIND.TOOL, gui, 'create_agent', 'basic_tools');
  const agent = add('agent_' + i, KIND.AGENT, spawn);
  born(spawn, agent);
  tops.push(agent);
}
const hueOf = (slot) => hexToOklch(colors.auto(A.id[slot])).h;
const near = (x, y) => { const d = Math.abs(x - y) % 360; return Math.min(d, 360 - d) < 4; };
check(tops.every((slot, i) => near(hueOf(slot), RAINBOW[i])), 'агенты из окна — братья, цвета по ряду радуги',
  JSON.stringify(tops.map((s) => Math.round(hueOf(s)))));

// агент, созданный агентом через тул: в тонах родителя-агента, а не тула
const spawn = add('tool_create_child', KIND.TOOL, tops[2], 'create_agent', 'basic_tools');
const child = add('agent_child', KIND.AGENT, spawn);
born(spawn, child);
const d = Math.abs(hueOf(child) - hueOf(tops[2])) % 360;
check(Math.min(d, 360 - d) <= 22, 'ребёнок агента — в тонах родителя', JSON.stringify([hueOf(child), hueOf(tops[2])]));

if (failed) { console.log(`\n${failed} провал(ов)`); process.exit(1); }
console.log('\nвсе проверки прошли');
