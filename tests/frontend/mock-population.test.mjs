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

async function checkPopulation(scenario, initialAgents, streaming) {
  const source = createMockSource({ scenario, initialAgents, streaming, seed: 1992, manual: true });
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

    for (let tick = 0; tick < 5; tick++) {
      source.pump();
      const delta = await applyFrameBytes(world, frame);
      assert(delta.ok);
      assert.equal(delta.anomalies?.length ?? 0, 0);
    }
    assert.equal(countAlive(world), source.stats().activities);
  } finally {
    source.stop();
  }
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
