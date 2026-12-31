// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { scene } from './graph-input-fixture.mjs';

for (const pointerType of ['mouse', 'pen', 'touch']) {
  test(pointerType + ' · тап и перенос за шапку, последняя точка до снятия instant', () => {
    const { send, host, u, a, actions, tick, input } = scene();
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
  test(pointerType + ' · правый край, кнопка ' + button, () => {
    const { send, u, a, actions, tick } = scene();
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

test('Средняя кнопка над нодой и ЛКМ на фоне ведут холст', () => {
  const { send, camera, actions } = scene();
  for (const [x, button] of [[200, 1], [930, 0]]) {
    const down = { button, buttons: button ? 4 : 1 };
    send('down', 2, x, 200, 10, down);
    send('move', 2, x + 24, 188, 60, down);
    send('up', 2, x + 24, 188, 80, { button });
  }
  assert.deepEqual([camera.x, camera.y, camera.scale], [-48, 24, 1]);
  assert.deepEqual(actions, [['pan', 'mouse'], ['pan', 'mouse']]);
});

test('Колесо, Ctrl и дробные дельты трекпада, один зум на событие', () => {
  const { send, camera, actions, engine } = scene();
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

test('Щипок двух пальцев и продолжение пана оставшимся', () => {
  const { send, camera, actions } = scene();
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

test('Неявное завершение, потеря захвата и поздний up не дают щелчок', () => {
  for (const type of ['cancel', 'lostpointercapture', 'blur', 'move']) {
    const { send, input, host, win, actions, tick } = scene();
    send('down', 7, 200, 137, 100);
    if (type === 'blur') win.send(type);
    else send(type, 7, 200, 137, 109, { buttons: 0 });
    assert.equal(input.pointers.size, 0, type);
    send('up', 7, 200, 137, 150);
    tick(); tick();
    assert.equal(host.captured.size, 0);
    assert.deepEqual(actions, []);
    input.dispose();
    assert.ok([...host.listeners.values(), ...win.listeners.values()].every(s => !s.size));
  }
});

test('Подлёт к краю: скорость и отказ от случайного ресайза', () => {
  const { send, input, u, a } = scene({ config: { gestureMaxApproachSpeedPx: 300 } });
  send('move', 21, 1100, 200, 100, { buttons: 0 });
  send('move', 21, 300, 200, 110, { buttons: 0 });
  assert.equal(input._approachSpeed(120, 21), 80000);
  send('down', 21, 300, 200, 120);
  assert.notEqual(input.pointers.get(21).role, 'gesture');
  send('up', 21, 350, 200, 150);
  assert.equal(u.get_target_size_w(a), 200);
});

test('Контекстное меню и двойной щелчок адресованы одной ноде', () => {
  const { engine, send, a, actions } = scene();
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

test('Подлёт и наведение независимы даже при чередовании движений', () => {
  const { send, input, a, b } = scene();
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

test('Конкурирующий пан продолжает с актуальной точки, без скачка', () => {
  const { send, camera, input } = scene();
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
