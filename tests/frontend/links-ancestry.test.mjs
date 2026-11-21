// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Родился агент — «кому может писать» спрашивается и у его предков-агентов (владелец 05.11: консьерж пишет своим
// потомкам, но окно спросило его, когда детей не было, и стрелка консьерж → ребёнок не рисовалась).
// Запуск: node tests/frontend/links-ancestry.test.mjs
import { createLinksState } from '../../modules/gui/frontend/src/links/links-state.js';
import { INTENT } from '../../modules/gui/frontend/src/stream/command/schema.js';
import { KIND } from '../../modules/gui/frontend/src/world/world.js';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

// слоты: 0 — GUI (тул), 1 — консьерж, 2 — тул create_agent консьержа, 3 — ребёнок
const A = { present: [1, 1, 1, 1], kind: [KIND.TOOL, KIND.AGENT, KIND.TOOL, KIND.AGENT], id: ['gui', 'conc', 'make', 'kid'],
  emitter: [-1, 0, 1, 2] };
const watchers = new Set();
const mirror = { A, worldView: { watch() { return () => {}; } },
  watch(fn) { watchers.add(fn); return () => watchers.delete(fn); }, listen() { return () => {}; } };
const asked = [];
const commands = { async send(intent, args) {
  if (intent !== INTENT.MESSAGE_TARGETS) return { status: 'refused' };
  asked.push([...args.activities].sort());
  const rights = {};
  for (const id of args.activities) rights[id] = id === 'conc' && A.present[3] ? { targets: ['kid'], cross: [] } : { targets: id === 'kid' ? ['conc'] : [], cross: [] };
  return { status: 'done', value: { rights } };
} };
const links = createLinksState(mirror, commands);
const frame = (created) => { for (const fn of watchers) fn({ world: false, created, gone: [] }); };

A.present[3] = 0;
frame([1]);
await wait(200);
check(JSON.stringify(asked.at(-1)) === '["conc"]', 'родился консьерж — спросили консьержа', asked);
check(links.canWrite('conc', 'kid', true) !== true, 'детей нет — консьержу писать некому');

A.present[3] = 1;
frame([3]);
await wait(200);
check(JSON.stringify(asked.at(-1)) === '["conc","kid"]', 'родился ребёнок — спросили ребёнка и консьержа (тул-посредник — мимо)', asked);
check(links.canWrite('conc', 'kid', true) === true && links.canWrite('kid', 'conc', true) === true, 'стрелка в обе стороны');

links.destroy();
console.log(failed ? `\nПРОВАЛЕНО: ${failed}` : '\nвсё прошло');
process.exit(failed ? 1 : 0);
