// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Окно показывает мир модуля вместо живого (решение владельца 30.10): ядро контура 1 на макете потока. Вкладка
// «перемотка» открыта — модуль-образец пишет кадры мира; «смотреть» — мир окна из кадров модуля (не меняется, пока живой идёт),
// состояния модулей (пульты) при этом живые; «к живому миру» — снова живой мир.
// Запуск: node tests/frontend/world-view.test.mjs
import { createCore } from '../../modules/gui/frontend/src/world/core.js';
import { INTENT, NOTICE } from '../../modules/gui/frontend/src/stream/command/schema.js';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const packs = [], notices = [], modulePacks = [], replies = new Map();
const core = createCore((msg) => {
  if (msg.type === 'pack') { packs.push(msg); setTimeout(() => core.onMessage({ type: 'ack' }), 0); }
  else if (msg.type === 'notice') notices.push(msg);
  else if (msg.type === 'modules') modulePacks.push(msg.modules);
  else if (msg.type === 'reply') { const r = replies.get(msg.req); if (r) { replies.delete(msg.req); r(msg); } }
});
let req = 0;
const cmd = (intent, args) => new Promise((resolve) => { const id = ++req; replies.set(id, resolve); core.onMessage({ type: 'command', req: id, intent, args }); });
const last = () => packs[packs.length - 1];
const acts = () => last().stats.world.acts;
const TAB = { module: 'timeline_demo', tab: 'timeline' };

core.onMessage({ type: 'start', source: { kind: 'mock', scenario: 'calm', seed: 7, streaming: 'changed', periodMs: 4 } });
await sleep(400);
const r0 = await cmd(INTENT.CUSTOM_TAB_EVENT, { ...TAB, event: 'opened' });
check(r0.status === 'done', 'событие вкладки «открыта» принято', JSON.stringify(r0));
await sleep(1500);                                   // модуль-образец пишет кадры мира на каждом шаге позиции
const liveWorld = last().world;

const r1 = await cmd(INTENT.CUSTOM_TAB_CALL, { ...TAB, op: 'watch', args: {} });
const answer = r1.value && r1.value.value;
check(r1.status === 'done' && answer && answer.world_view && answer.world_view.source === 'demo' && answer.world_view.banner && answer.world_view.button, 'ответ модуля несёт world_view с надписью и кнопкой', JSON.stringify(answer));
await sleep(400);
check(notices.some((n) => n.kind === NOTICE.WORLD_VIEW && n.value && n.value.module === 'timeline_demo' && n.value.banner), 'окну — уведомление world_view');
check(last().world !== liveWorld, 'мир окна — новый (мир модуля)');
const a1 = acts();
const tabBefore = modulePacks.filter((p) => p.frames && p.frames.some(([n]) => n === 'timeline_demo')).length;
await sleep(600);
check(acts() === a1, 'мир модуля стоит, пока живой идёт', `${a1} → ${acts()}`);
const tabAfter = modulePacks.filter((p) => p.frames && p.frames.some(([n]) => n === 'timeline_demo')).length;
check(tabAfter > tabBefore, 'пульт модуля живой: его состояние идёт из живого мира', `${tabBefore} → ${tabAfter}`);
check(a1 > 0, 'в кадрах модуля есть мир', a1);

const recWorld = last().world;
const r2 = await cmd(INTENT.WORLD_VIEW_LEAVE, {});
check(r2.status === 'done', 'к живому миру — принято');
await sleep(500);
check(notices.some((n) => n.kind === NOTICE.WORLD_VIEW && (!n.value || !n.value.module)), 'окну — world_view пустой (живой мир)');
check(last().world !== recWorld, 'мир окна — снова новый (живой)');
const a2 = acts();
await sleep(600);
check(acts() !== a2 || last().stats.world.acts > 0, 'живой мир идёт', `${a2} → ${acts()}`);

core.onMessage({ type: 'pause', on: true });
console.log(failed ? `\nПРОВАЛЕНО: ${failed}` : '\nвсё ok');
process.exit(failed ? 1 : 0);
