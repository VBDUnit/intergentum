// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Цвет агента подбирается к ближайшему агенту вверх по родословной, тулы между ними пропускаются (владелец,
// 10.11.2026). Агенты, созданные кнопкой окна, рождаются эмиттером-тулом create_agent (он ещё жив) — раньше они брали
// холодный оттенок этого тула и не были друг другу братьями. Теперь — верхние агенты, братья: цвета идут по ряду радуги.
// Зеркало мира — подставное (поля, которые читает activity-color.js).
// Запуск: node tests/frontend/activity-colors-lineage.test.mjs
globalThis.document = { documentElement: { dataset: {} } };
const { createActivityColors } = await import('../../modules/gui/frontend/src/views/activity-color.js');
const { KIND, AF } = await import('../../modules/gui/frontend/src/world/world.js');
const { hexToOklch } = await import('../../modules/gui/frontend/src/views/color-pick.js');

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };

// поля как у зеркала (mirror/mirror.js): родословной у зеркала нет — только эмиттеры
const A = { id: [], kind: [], emitter: [], room: [], root: [], present: [], flags: [], meta: [], toolName: [], owner: [], created: [] };
const byId = new Map();
let watcher = null;
const mirror = { A, byId, mainRoom: 'room_gamma', watch(fn) { watcher = fn; return () => {}; } };
function add(id, kind, emitter, toolName = '', owner = '') {
  const s = A.id.length;
  A.id.push(id); A.kind.push(kind); A.emitter.push(emitter); A.room.push(-1); A.root.push(-1); A.present.push(1); A.flags.push(AF.ALIVE);
  A.meta.push([]); A.toolName.push(toolName); A.owner.push(owner); A.created.push(s);
  byId.set(id, s);
  return s;
}
const born = (...slots) => watcher({ world: false, gone: [], created: slots, attr: [] });

const colors = createActivityColors(mirror);
const gui = add('tool_gui', KIND.TOOL, -1, 'launch_gui', 'gui');
born(gui);
const tops = [];
for (let i = 0; i < 6; i++) {
  const spawn = add('tool_create' + i, KIND.TOOL, gui, 'create_agent', 'basic_tools');
  const agent = add('agent_' + i, KIND.AGENT, spawn);
  born(spawn, agent);
  tops.push(agent);
}
const hueOf = (slot) => hexToOklch(colors.auto(A.id[slot])).h;
const near = (x, y) => { const d = Math.abs(x - y) % 360; return Math.min(d, 360 - d) < 4; };
const expected = [100, 145, 305, 25, 55, 40];
check(tops.every((slot, i) => near(hueOf(slot), expected[i])), 'верхние агенты проходят основные цвета от жёлтого, затем промежуточные',
  JSON.stringify(tops.map((s) => Math.round(hueOf(s)))));

// агент, созданный агентом через тул: в тонах родителя-агента, а не тула
const spawn = add('tool_create_child', KIND.TOOL, tops[2], 'create_agent', 'basic_tools');
const child = add('agent_child', KIND.AGENT, spawn);
born(spawn, child);
const d = Math.abs(hueOf(child) - hueOf(tops[2])) % 360;
check(Math.min(d, 360 - d) <= 22, 'ребёнок агента — в тонах родителя', JSON.stringify([hueOf(child), hueOf(tops[2])]));

// тул между ними уже ушёл (узелок: слот есть, не жив) — всё равно к агенту-предку
const gone = add('tool_create_gone', KIND.TOOL, tops[0], 'create_agent', 'basic_tools');
A.flags[gone] = 0;
const late = add('agent_late', KIND.AGENT, gone);
born(late);
const d2 = Math.abs(hueOf(late) - hueOf(tops[0])) % 360;
check(Math.min(d2, 360 - d2) <= 22, 'через ушедший тул — к агенту-предку', JSON.stringify([hueOf(late), hueOf(tops[0])]));

watcher({ world: true, gone: [], created: [...byId.values()], attr: [] });
check(tops.every((slot, i) => near(hueOf(slot), expected[i])), 'повторная загрузка мира сохраняет порядок цветов');
mirror.mainRoom = 'room_beta';
born();
check(near(hueOf(tops[0]), 305), 'другая главная комната меняет стартовый оттенок');

if (failed) { console.log(`\n${failed} провал(ов)`); process.exit(1); }
console.log('\nвсе проверки прошли');
