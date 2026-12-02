// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import assert from 'node:assert/strict';
import { createViewLoader } from '../../modules/gui/frontend/src/world/view-loader.js';
import { archiveWorld, finishArchiveWorld } from '../../modules/gui/frontend/src/world/world.js';
import { applyFrameBytes } from '../../modules/gui/frontend/src/world/apply.js';
import { encodeBlock } from '../../modules/gui/frontend/src/stream/codec078/writer.js';
import * as B from '../../modules/gui/frontend/src/stream/frame/build.js';
const frame = (kind, number, base, records) => encodeBlock([B.header({ kind, number, base, timeUs: 1 }), ...records]);
const act = (id, kind, emitter) => B.activity({ id, kind, emitter, createdUs: 1 });
{
  const slots = new Map([
    [0, { id: 'parent', slot: 0, sgen: 2 }],
    [2, { id: 'keep', slot: 2, sgen: 4 }],
    [3, { id: 'gone', slot: 3, sgen: 5 }],
  ]);
  const world = archiveWorld({ slots, generations: [2, 1, 4, 5], resets: 8 });
  const replacement = frame('I', 20, null, [act('new', 'agent', null), act('keep', 'agent', 'parent'),
    act('parent', 'agent', null)]);
  assert.equal((await applyFrameBytes(world, replacement)).ok, true);
  finishArchiveWorld(world);
  assert.equal(world.resets, 9);
  assert.equal(world.byId.get('keep'), 2);
  assert.equal(world.A.sgen[2], 4);
  assert.equal(world.A.emitter[2], 0);
  assert.equal(world.byId.get('new'), 1);
  assert.deepEqual(world.goneActs, [{ id: 'gone', slot: 3, sgen: 5 }]);
  assert.equal(world.A.sgen[3], 6);
}
const I = frame('I', 1, null, [act('parent', 'agent', null)]);
const P = frame('P', 2, 1, [B.activityCreated(act('child', 'agent', 'parent'))]);
const T = frame('P', 3, 2, [B.activityCreated(act('tool', 'tool', 'child'))]);
const D = frame('P', 4, 3, [B.activityRemoved('tool', 'tool', null)]);
const pending = [], publications = [], states = [];
const loader = createViewLoader({ load: (args) => new Promise((resolve) => pending.push({ args, resolve })),
  publish: (model, meta) => { publications.push({ ids: [...model.byId.keys()], model, meta }); return true; },
  status: (s) => states.push(s), yieldTask: () => Promise.resolve() });
const settle = async () => { for (let i = 0; i < 40; i++) await Promise.resolve(); };
const select = (n) => { loader.invalidate(n); loader.select({ module: 'sample', source: 'same', revision: n, intent: n }); };
const answer = async (value) => { assert.ok(pending.length); pending.shift().resolve(value); await settle(); };
select(1);
await answer({ revision: 1, reset: true, frames: [I, P], more: true });
assert.equal(publications.length, 0, 'частичная цепочка не публикуется');
await answer({ revision: 1, reset: false, frames: [T, D] });
assert.equal(publications.length, 1);
assert.ok(publications[0].ids.includes('tool'));
select(2);
assert.equal(pending[0].args.fresh, false, 'завершённая рабочая база пригодна для инкрементального P');
await answer({ revision: 2, reset: true, frames: [I, P] });
assert.deepEqual(publications[1].ids, ['parent', 'child'], 'узелок из будущего не наследуется');
assert.notEqual(publications[0].model, publications[1].model);
select(3);
loader.invalidate(4); // новое намерение уже поступило, команда ещё не отправлена
await answer({ revision: 3, reset: false, frames: [T, D] });
assert.equal(publications.length, 2, 'устаревшая цель не публикуется до ответа на новую команду');
loader.select({ module: 'sample', source: 'same', revision: 4, intent: 4 });
assert.equal(pending[0].args.fresh, true, 'после отброшенных выданных байтов курсор начинается с I');
await answer({ revision: 4, reset: true, frames: [I] });
assert.deepEqual(publications[2].ids, ['parent']);
select(5);
await answer({ revision: 5, reset: false, frames: [P, new Uint8Array([0])] });
assert.equal(publications.length, 3, 'ошибка после части P не публикует частичную модель');
assert.equal(states.at(-1).phase, 'error');
select(6);
assert.equal(pending[0].args.fresh, true, 'после ошибки рабочая база не используется');
await answer({ revision: 6, reset: true, frames: [I, P] });
assert.equal(publications.length, 4);
assert.equal(states.at(-1).phase, 'ready');
const statusAt = states.length;
loader.poll();
await answer({ revision: 6, reset: false, frames: [] });
assert.equal(publications.length, 4, 'проверка живости не публикует повторный кадр');
assert.ok(states.slice(statusAt).every((s) => s.phase === 'ready'), 'проверка живости не мигает индикатором загрузки');
select(7);
loader.invalidate(8);
loader.select({ module: 'sample', source: 'other', revision: 8, intent: 8 });
loader.invalidate(9);
loader.select({ module: 'sample', source: 'same', revision: 9, intent: 9 });
assert.equal(pending.length, 1, 'A → B → A не создаёт параллельных сборщиков');
await answer({ revision: 7, reset: false, frames: [T, D] });
assert.equal(pending[0].args.revision, 9);
assert.equal(pending[0].args.fresh, true);
await answer({ revision: 9, reset: true, frames: [I] });
assert.equal(publications.length, 5);
select(10);
loader.dispose();
await answer({ revision: 10, reset: true, frames: [I, P] });
assert.equal(publications.length, 5, 'ответ закрытого просмотра не публикуется');
console.log('view loader: staged reset, incremental base, latest intent, discarded cursor, close');
