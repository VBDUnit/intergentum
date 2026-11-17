// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Исполняем настоящую проекцию страницы: отсечение по мировому габариту, без чтения сетки.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const page = fs.readFileSync('modules/graphics3d/.gui/viewers/graphics3d/index.html', 'utf8');
const source = page.slice(page.indexOf('function projection('), page.indexOf('\nfunction ', page.indexOf('function projection(') + 1));
for (const radius of [0.00001, 1, 1000000]) {
  for (const distance of [0.0001, 2.5, 100000]) {
    for (const ortho of [false, true]) {
      const C = { ortho, height: 2, near: .01, far: 10000, fov: .8, shift: [0, 0], sceneM: null };
      const model = { radius, center: [3 * radius, -2 * radius, radius],
        get meshes() { throw Error('camera navigation must not scan meshes'); } };
      const context = vm.createContext({ C, model, fixedSize: false,
        viewMatrix: () => null, xform: (_matrix, point) => {
          assert.equal(point, model.center);
          return [0, 0, -distance * radius];
        }, perspective: () => [], ortho: () => [] });
      vm.runInContext(source, context);
      vm.runInContext('projection({W:800,H:600,w:800,h:600},{w:800,h:600})', context);
      assert(C.near > 0 && C.near < C.far);
      assert(C.near <= Math.max(radius * .0001, (distance - 1) * radius));
      assert(C.far >= (distance + 1) * radius);
    }
  }
}
const authored = { sceneM: [], near: .25, far: 125, fov: .8, shift: [0, 0] };
const sceneContext = vm.createContext({ C: authored, fixedSize: false, perspective: () => [] });
vm.runInContext(source, sceneContext);
vm.runInContext('projection({W:800,H:600,w:800,h:600},{w:800,h:600})', sceneContext);
assert.deepEqual([authored.near, authored.far], [.25, 125], 'authored scene camera retains its clipping');
const stateContext = vm.createContext({});
vm.runInContext(page.slice(page.indexOf('var S ='), page.indexOf(';', page.indexOf('var S =')) + 1), stateContext);
assert.deepEqual([stateContext.S.edges, stateContext.S.hard, stateContext.S.sil, stateContext.S.diag],
  [true, true, true, false], 'default edges match the requested settings');
console.log('ok clipping covers small/large models, close/far cameras without scanning geometry');
