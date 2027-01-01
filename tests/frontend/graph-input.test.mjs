// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createInputRouter } from '../../modules/gui/frontend/src/core/input-router.js';
import { scene, Surface } from './graph-input-fixture.mjs';

// Один набор ожидаемых результатов для самостоятельной библиотеки,
// браузерного маршрута GUI и GUI с доступной, но молчащей парой.
function checkInput(name, run) {
  for (const mode of ['standalone', 'DOM', 'DOM + idle source']) test(mode + ' · ' + name, t => {
    run(options => {
      if (mode === 'standalone') return scene(options);
      const win = new Surface();
      win.document = new Surface();
      win.performance = performance;
      const router = createInputRouter(win);
      if (mode === 'DOM + idle source') {
        const source = router.connect();
        source.keyboard(1).bind(source.pointer(1));
      }
      const graph = scene({...options, win, inputPort: router.port});
      t.after(() => { graph.input.dispose(); router.dispose(); });
      return {...graph, router};
    });
  });
}

for (const pointerType of ['mouse', 'pen', 'touch']) {
  checkInput(pointerType + ' · тап и перенос за шапку, последняя точка до снятия instant', makeScene => {
    const { send, host, u, a, actions, tick, input } = makeScene();
    send('down', 21, 200, 200, 10, { pointerType });
    send('up', 21, 200, 200, 20, { pointerType });
    tick(); tick();
    assert.deepEqual(actions, [['onNodeClick', a]]);
    assert.ok(send('down', 21, 200, 137, 100, { pointerType }).defaultPrevented);
    assert.ok(host.captured.has(21));
    send('move', 21, 225, 141, 130, { pointerType });
    send('up', 21, 230, 143, 131, { pointerType });
    tick();
    assert.deepEqual(u.instant_get_node_place(a), { x: 230, y: 206, width: 200, height: 160 });
    tick();
    assert.equal(u.instant_get_node_place(a), null);
    assert.equal(host.captured.size + input.pointers.size, 0);
    assert.deepEqual(actions, [['onNodeClick', a]]);
  });
}

for (const pointerType of ['mouse', 'pen']) for (const button of [0, 2]) {
  checkInput(pointerType + ' · правый край, кнопка ' + button, makeScene => {
    const { send, u, a, actions, tick } = makeScene();
    const down = { pointerType, button, buttons: button || 1 };
    send('down', 21, 300, 200, 100, down);
    send('move', 21, 340, 200, 133, down);
    tick();
    send('up', 21, 340, 200, 160, { button, pointerType });
    tick();
    assert.deepEqual(u.instant_get_node_place(a), {
      x: button ? 200 : 220, y: 200, width: button ? 280 : 240, height: 160,
    });
    assert.deepEqual(actions, [['resize', a]]);
    tick();
    assert.equal(u.instant_get_node_place(a), null);
  });
}

checkInput('Средняя кнопка над нодой и ЛКМ на фоне ведут холст', makeScene => {
  const { send, camera, actions } = makeScene();
  for (const [x, button] of [[200, 1], [930, 0]]) {
    const down = { button, buttons: button ? 4 : 1 };
    send('down', 2, x, 200, 10, down);
    send('move', 2, x + 24, 188, 60, down);
    send('up', 2, x + 24, 188, 80, { button });
  }
  assert.deepEqual([camera.x, camera.y, camera.scale], [-48, 24, 1]);
  assert.deepEqual(actions, [['pan', 'mouse'], ['pan', 'mouse']]);
});

checkInput('Колесо, Ctrl и дробные дельты трекпада, один зум на событие', makeScene => {
  const { send, camera, actions, engine } = makeScene();
  for (const [deltaX, deltaY] of [[.25, .75], [-.75, -.25]]) {
    assert.ok(send('wheel', undefined, 290, 90, 50, { deltaX, deltaY }).defaultPrevented);
  }
  assert.deepEqual([camera.x, camera.y], [-.5, .5]);
  const anchor = () => camera.screenToWorld(290, 90, {});
  const p = anchor();
  for (const ctrlKey of [true, false]) {
    const k = camera.scale;
    send('wheel', undefined, 290, 90, 100, { deltaX: 0, deltaY: -10, ctrlKey });
    assert.equal(camera.scale, k * (ctrlKey ? engine.cfg.pinchStep : engine.cfg.zoomStep) ** 10);
    assert.ok(Math.hypot(anchor().x - p.x, anchor().y - p.y) < 1e-8);
  }
  assert.deepEqual(actions.map(a => a[0]), ['pan', 'pan', 'pinch', 'wheel']);
});

checkInput('Щипок двух пальцев и продолжение пана оставшимся', makeScene => {
  const { send, camera, actions } = makeScene();
  const touch = { pointerType: 'touch' };
  send('down', 21, 800, 390, 100, touch);
  send('down', 33, 900, 390, 110, touch);
  send('move', 33, 910, 390, 120, touch);
  send('move', 33, 932, 390, 130, touch);
  assert.equal(camera.scale, 1.2);
  send('up', 33, 932, 390, 140, touch);
  const x = camera.x;
  send('move', 21, 812, 390, 150, touch);
  send('up', 21, 812, 390, 160, touch);
  assert.equal(camera.x, x - 10);
  assert.deepEqual(actions, [['pinch', 'touch'], ['pan', 'touch']]);
});

checkInput('Неявное завершение, потеря захвата и поздний up не дают щелчок', makeScene => {
  for (const type of ['cancel', 'lostpointercapture', 'blur', 'move']) {
    const { send, input, host, win, actions, tick, router } = makeScene();
    send('down', 7, 200, 137, 100);
    if (type === 'blur') win.send(type);
    else send(type, 7, 200, 137, 109, { buttons: 0 });
    assert.equal(input.pointers.size, 0, type);
    send('up', 7, 200, 137, 150);
    tick(); tick();
    assert.equal(host.captured.size, 0);
    assert.deepEqual(actions, []);
    input.dispose();
    router?.dispose();
    assert.ok([...host.listeners.values(), ...win.listeners.values()].every(s => !s.size));
  }
});

checkInput('Подлёт к краю: скорость и отказ от случайного ресайза', makeScene => {
  const { send, input, u, a } = makeScene({ config: { gestureMaxApproachSpeedPx: 300 } });
  send('move', 21, 1100, 200, 100, { buttons: 0 });
  send('move', 21, 300, 200, 110, { buttons: 0 });
  assert.equal(input._approachSpeed(120, 21), 80000);
  send('down', 21, 300, 200, 120);
  assert.notEqual(input.pointers.get(21).role, 'gesture');
  send('up', 21, 350, 200, 150);
  assert.equal(u.get_target_size_w(a), 200);
});

checkInput('Контекстное меню и двойной щелчок адресованы одной ноде', makeScene => {
  const { engine, send, a, actions } = makeScene();
  engine.flyTo = ids => actions.push(['flyTo', ...ids]);
  assert.ok(send('contextmenu', 21, 200, 137, 20, { button: 2 }).defaultPrevented);
  for (const t of [40, 80]) {
    send('down', 21, 200, 137, t);
    send('up', 21, 200, 137, t + 10);
  }
  send('dblclick', 21, 200, 137, 100);
  assert.deepEqual(actions, [['onNodeContextMenu', a], ['onNodeClick', a], ['onNodeClick', a],
    ['onNodeDblClick', a], ['fly', 'mouse'], ['flyTo', a]]);
});

checkInput('Подлёт и наведение независимы даже при чередовании движений', makeScene => {
  const { send, input, a, b } = makeScene();
  for (const [id, x, t] of [[21, 200, 100], [33, 1900, 110], [21, 201, 120], [33, 600, 130]]) {
    send('move', id, x, 137, t, { buttons: 0 });
  }
  assert.equal(input._approachSpeed(120, 21), 50);
  assert.deepEqual([21, 33].map(id => input.states.get(id).hover), [a, b]);
  send('down', 21, 201, 137, 140);
  assert.equal(input.pointers.get(21).role, 'gesture');
  send('cancel', 21, 201, 137, 150);
  assert.equal(input.states.get(33).hover, b);
});

checkInput('Конкурирующий пан продолжает с актуальной точки, без скачка', makeScene => {
  const { send, camera, input } = makeScene();
  send('down', 21, 800, 400, 100);
  send('down', 33, 900, 400, 110);
  send('move', 21, 802, 400, 120);
  send('move', 33, 500, 300, 130);
  assert.deepEqual([camera.x, camera.y, camera.scale], [-2, 0, 1]);
  send('up', 21, 803, 400, 140);
  send('move', 33, 510, 305, 150);
  assert.deepEqual([camera.x, camera.y, camera.scale], [-13, -5, 1]);
  send('cancel', 33, 0, 0, 160);
  assert.equal(input.cameraBusy(), false);
});
