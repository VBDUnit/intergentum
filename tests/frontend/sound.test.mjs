// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Озвучка графа: настоящие пакеты 078 и такты допечатки, на выходе — команды движку без аудиоустройства.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { FRONTEND } from './paths.mjs';
import { KIND } from '../../modules/gui/frontend/src/world/world.js';
import { createRng } from '../../modules/gui/frontend/src/core/rng.js';

let now = 1000, focused = true;
globalThis.performance = { now: () => now };
globalThis.window = new EventTarget();
globalThis.document = Object.assign(new EventTarget(), {
  documentElement: { dataset: {} }, hidden: false, hasFocus: () => focused,
});
globalThis.fetch = async (path) => new Response(await readFile(join(FRONTEND, path)));
Math.random = createRng(42).next;
const { SoundSet, SoundLevel } = await import('../../modules/gui/frontend/src/core/sound-level.js');
const { createSound } = await import('../../modules/gui/frontend/src/views/graph/sound.js');

const ids = Array.from({ length: 50 }, (_, i) => 'agent-' + i);
const A = { id: [...ids, 'tool'], kind: [...ids.map(() => KIND.AGENT), KIND.TOOL], room: Array(ids.length + 1).fill(-1) };
const byId = new Map(A.id.map((id, i) => [id, i]));
const loaded = new Map(), plays = [], stops = [];
let change, type, audible = true;
const audio = {
  enable() {}, setMasterVolume() {}, setKindVolume() {},
  load(k, ab) { loaded.set(k, ab); }, unload(k) { loaded.delete(k); },
  play(o) {
    assert.ok(loaded.has(o.sound), o.sound);
    if (!audible) return null;
    return plays.push({ ...o, at: now });
  },
  stop(channel) { stops.push(channel); },
};
const engine = { cfg: {}, audio, bodyOfActivity: id => byId.get(id),
  screenRectOf: body => ({ x: body, y: 0, w: 100, h: 100 }) };
SoundSet.set('birds');
const sound = createSound({ engine, host: { clientWidth: 800, clientHeight: 600 },
  mirror: { A, byId, watch(fn) { change = fn; return () => {}; } },
  feeds: { onTyping(fn) { type = fn; return () => {}; } } });
SoundLevel.set(-20);
await sound.loading;

async function tick(who, ms, think = false) {
  now += ms;
  for (const id of who) type(id, think ? 0 : 1, think ? 1 : 0);
  await Promise.resolve();
}
const voice = p => Math.floor((Number(p.sound.split('_').at(-1)) - 1) / 5);
const byBody = body => plays.filter(p => p.place.body === body);

// 1 → 2 → 1. Равный размер и одновременная печать прежде всё время отдавали общий голос первому.
for (let frame = 0; frame < 24 * 60; frame++) {
  await tick(frame >= 8 * 60 && frame < 16 * 60 ? ids.slice(0, 2) : [ids[0]], 1000 / 60);
}
assert.ok(byBody(1).length >= 2, 'второй агент тоже поёт');
assert.ok(byBody(1).every(p => p.at >= 9000 && p.at < 17000));
const solo = byBody(0);
assert.ok(solo.length >= 8 && solo.length < 28, 'у одной птицы остаются паузы');
assert.ok(new Set(solo.slice(1).map((p, i) => Math.round(p.at - solo[i].at))).size > 2);
assert.equal([...loaded.keys()].filter(k => k.startsWith('agent_token_')).length, 40);

// 50 непрерывно пишущих агентов, в том числе с одинаковыми голосами. Вариант и пауза свои у каждого.
for (let t = 0; t < 240; t++) await tick(ids, 100);
assert.equal(new Set(plays.map(voice)).size, 8);
for (let i = 0; i < ids.length; i++) {
  const calls = byBody(i);
  assert.ok(calls.length >= 6, ids[i]);
  assert.equal(new Set(calls.map(voice)).size, 1);
  assert.equal(new Set(calls.map(p => p.pitch.rate)).size, 1);
  for (const [j, p] of calls.entries()) {
    assert.equal(p.kind, 'tick');
    assert.ok(p.pitch.rate > 0.9 && p.pitch.rate < 1.1 && p.pitch.jitter > 0);
    if (!j) continue;
    const prev = calls[j - 1];
    assert.notEqual(p.sound, prev.sound);
    const wav = new DataView(loaded.get(prev.sound));
    const duration = 1000 * wav.getUint32(40, true) / wav.getUint32(28, true);
    assert.ok(p.at - prev.at >= duration / (prev.pitch.rate * (1 - prev.pitch.jitter)));
  }
}
assert.equal(stops.length, 0);

// Сброс мира, потеря фокуса и отказ движка не оставляют отложенной печати или ложных пауз.
plays.length = 0;
change({ resets: true, created: [], gone: [] });
focused = false;
await tick(ids, 4000);
focused = true;
audible = false;
await tick(ids, 200);
audible = true;
await tick([], 20);
assert.equal(plays.length, 0);
await tick([ids[0]], 20);
assert.equal(voice(plays[0]), voice(solo[0]));
assert.equal(plays[0].pitch.rate, solo[0].pitch.rate);

// Та же активность переехала в другой слот на одну комнату глубже. Высота растёт на два полутона,
// для этого не нужно загружать ещё пять WAV. Удаление в фоне сбрасывает паузу прежней ноды.
focused = false;
change({ gone: [{ slot: 0, id: ids[0] }] });
focused = true;
const slot = A.id.length;
byId.set(ids[0], slot);
A.kind[slot] = KIND.AGENT;
A.room[slot] = slot + 1; A.room[slot + 1] = slot + 2; A.room[slot + 2] = -1;
const before = loaded.size;
await tick([ids[0]], 150);
assert.equal(plays.length, 2);
assert.equal(voice(plays[1]), voice(solo[0]));
assert.equal(plays[1].pitch.rate, solo[0].pitch.rate * 2 ** (2 / 12));
assert.equal(loaded.size, before);
byId.set(ids[0], 0);

// Начало размышления — по-прежнему один пик, тики тула по-прежнему с паузой в 320 мс.
plays.length = 0;
await tick(ids.slice(0, 2), 4000, true);
await tick(ids.slice(0, 2), 500, true);
assert.equal(plays.length, 1);
assert.match(plays[0].sound, /^agent_thinking_/);
for (const ms of [100, 200, 150]) await tick(['tool'], ms);
assert.equal(plays.filter(p => p.kind === 'tool_tick').length, 2);

// Возврат к одному голосу и обратно в лес. Одна допечатка не запускает новую фразу позже.
SoundSet.set('scifi_same');
await sound.loading;
plays.length = 0;
for (const ms of [1000, 100, 100]) await tick(ids, ms);
assert.equal(plays.length, 2);
assert.equal(stops.length, 1);
SoundSet.set('birds');
await sound.loading;
plays.length = 0;
await tick([ids[0]], 200);
await tick([], 4000);
assert.equal(plays.length, 1);
assert.equal(voice(plays[0]), voice(solo[0]));
type(ids[0], 1, 0);
change({ resets: true, created: [], gone: [] });
await Promise.resolve();
assert.equal(plays.length, 1, 'при сбросе мира допечатка старой ленты молчит');
sound.destroy();
console.log('ok  озвучка печати в графе');
