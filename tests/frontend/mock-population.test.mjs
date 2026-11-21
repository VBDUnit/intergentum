// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import assert from 'node:assert/strict';
import { createMockSource } from '../../modules/gui/frontend/src/stream/mock/mock-source.js';
import { applyFrameBytes } from '../../modules/gui/frontend/src/world/apply.js';
import { AF, KIND, createWorld } from '../../modules/gui/frontend/src/world/world.js';

function countAlive(world, kind) {
  let count = 0;
  for (let slot = 0; slot < world.A.top; slot++) {
    if (world.A.used[slot] && (world.A.flags[slot] & AF.ALIVE) && (!kind || world.A.kind[slot] === kind)) count++;
  }
  return count;
}

async function checkPopulation(scenario, initialAgents, streaming, overrides) {
  const source = createMockSource({ scenario, initialAgents, streaming, seed: 1992, manual: true, overrides });
  const world = createWorld();
  let frame;
  await source.start((bytes) => { frame = bytes; });
  try {
    const initial = await applyFrameBytes(world, frame);
    assert(initial.ok && initial.kind === 'I');
    assert.equal(initial.anomalies.length, 0);
    assert.equal(countAlive(world, KIND.AGENT), initialAgents ?? 62);
    assert(countAlive(world, KIND.TOOL) > 0);
    assert(countAlive(world, KIND.ROOM) > 0);
    assert.equal(source.stats().initialAgents, initialAgents);

    if (initialAgents >= 1000 && overrides?.agentsPerRoom !== 0) {
      const acts = source.debugWorld();
      const rooms = [...acts.values()].filter(a => a.kind === 'room');
      const [outer] = rooms.filter(room => room.room === null);
      const roomSize = overrides?.agentsPerRoom ?? 16;
      assert(outer);
      assert.equal(rooms.length, Math.ceil(initialAgents / roomSize) + 1);
      const byRoom = new Map(rooms.filter(room => room !== outer).map(room => [room.id, 0]));
      const children = new Map();
      for (const a of acts.values()) {
        if (a.fam) children.set(a.fam, (children.get(a.fam) || 0) + 1);
      }
      for (const [parent, count] of children) {
        const family = acts.get(parent);
        assert.equal(count, family.kids);
        assert(family.childCap >= 5 && family.childCap <= 10 && count <= family.childCap,
          `${parent}: ${count} детей при пределе ${family.childCap}`);
      }
      let maxDepth = 0;
      for (const room of rooms) {
        if (room === outer) continue;
        assert.equal(acts.get(room.emitter).room, room.room);
        assert.equal(room.fam, room.emitter);
        let ancestor = room, depth = 0;
        while (ancestor !== outer) {
          assert(ancestor?.kind === 'room' && depth++ < 6, `${room.id} вне неглубокого дерева GUI`);
          ancestor = acts.get(ancestor.room);
        }
        maxDepth = Math.max(maxDepth, depth);
      }
      assert(maxDepth > 1);
      for (const a of acts.values()) {
        if (a.kind !== 'agent') continue;
        assert(byRoom.has(a.room));
        byRoom.set(a.room, byRoom.get(a.room) + 1);
      }
      const sizes = [...byRoom.values()];
      assert(Math.min(...sizes) > 0 && Math.max(...sizes) <= roomSize);
      assert(Math.max(...sizes) - Math.min(...sizes) <= 1);

      const rights = [...source.debugLinks().debugRights().entries()].filter(([id]) => acts.get(id)?.kind === 'agent');
      const linkedRooms = new Set(rights.filter(([, r]) => r.send.size).map(([id]) => acts.get(id).room));
      if (roomSize > 1) {
        assert(linkedRooms.size > 0 && linkedRooms.size <= 4);
        assert(rights.some(([, r]) => r.cross.size));
      }
    } else if (overrides?.agentsPerRoom === 0) {
      assert.equal(countAlive(world, KIND.ROOM), 4);
    }

    for (let tick = 0; tick < 5; tick++) {
      source.pump();
      const delta = await applyFrameBytes(world, frame);
      assert(delta.ok);
      assert.equal(delta.anomalies?.length ?? 0, 0);
    }
    assert.equal(countAlive(world), source.stats().activities);
    source.requestI();
    source.pump();
    const freshWorld = createWorld();
    const resync = await applyFrameBytes(freshWorld, frame);
    assert(resync.ok && resync.kind === 'I' && !resync.anomalies.length);
    assert.equal(countAlive(freshWorld), source.stats().activities);
  } finally {
    source.stop();
  }
}

await checkPopulation('calm', 1001, 'changed');
await checkPopulation('calm', 1000, 'changed', { agentsPerRoom: 0 });
await checkPopulation('calm', 1000, 'changed', { agentsPerRoom: 1 });
for (const agentsPerRoom of [0.5, Infinity, NaN, -1, '16', null, Number.MAX_SAFE_INTEGER + 1]) {
  assert.throws(() => createMockSource({ initialAgents: 1000, overrides: { agentsPerRoom } }), {
    name: 'RangeError', message: /agentsPerRoom/,
  });
}

for (const scenario of ['calm', 'busy']) {
  for (const count of [null, 1000, 2000, 5000, 10000]) {
    await checkPopulation(scenario, count, scenario === 'calm' ? 'changed' : 'appended');
  }
}

const stopped = createMockSource({ initialAgents: 10000, manual: true });
const starting = stopped.start(() => assert.fail('остановленный источник прислал кадр'));
stopped.stop();
await starting;
assert.equal(stopped.debugWorld().size, 0);

const roomDeaths = createMockSource({
  scenario: 'busy', initialAgents: 1000, manual: true,
  overrides: { birthsPerTick: 0, agentDeathRate: 0, roomDeathRate: 1000 },
});
await roomDeaths.start(() => {});
try {
  const acts = roomDeaths.debugWorld();
  const rooms = [...acts.values()].filter(a => a.kind === 'room');
  const root = rooms.find(room => room.room === null);
  const branches = rooms.filter(room => room.room === root.id);
  const parents = new Set(rooms.map(room => room.room));
  assert(branches.length && branches.every(room => parents.has(room.id)));
  roomDeaths.pump();
  assert(branches.every(room => acts.has(room.id)), 'фоновые завершения не сносят целые ветки комнат');
  assert(rooms.some(room => !acts.has(room.id)), 'листовые комнаты могут завершиться');
} finally {
  roomDeaths.stop();
}
