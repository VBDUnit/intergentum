// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { scene } from './graph-input-fixture.mjs';

function rect(s, i = s.a) {
  return s.u.instant_get_node_place(i, []);
}

function near(a, b) {
  assert.ok(Math.abs(a - b) < 0.01, a + ' ≠ ' + b);
}

for (const reverse of [false, true]) {
  test('Два края, пан и зум с неподвижными захватами · обратный порядок ' + reverse, () => {
    const s = scene(), { camera, send, input, actions, tick, a } = s;
    const ids = reverse ? [33, 11] : [11, 33];
    const sides = [[ids[0], 100, 80], [ids[1], 300, 340]];
    if (reverse) sides.reverse();
    for (const [id, x] of sides) send('down', id, x, 200, 100);
    send('down', 99, 930, 310, 120);
    for (const [id, , x] of sides) send('move', id, x, 232, 150);
    send('move', 99, 960, 325, 170);
    tick();
    assert.deepEqual(rect(s), [180, 185, 260, 160]);
    assert.deepEqual(actions, [['pan', 'mouse']]);
    assert.equal(input.pointers.get(99).role, 'pan');
    send('up', 99, 960, 325, 180);
    camera.zoomAt(1.13, 590, 88);
    tick();
    const [x, y, w] = rect(s);
    near(camera.worldToScreen(x - w / 2, y, {}).x, 80);
    near(camera.worldToScreen(x + w / 2, y, {}).x, 340);
    near(camera.worldToScreen(x, y, {}).y, 200);
    send('up', ids[1], 340, 232, 190);
    tick();
    near(rect(s)[2], w);
    assert.deepEqual(actions, [['pan', 'mouse']]);
    send('move', ids[0], 60, 200, 220);
    tick();
    const [cx, , width] = rect(s);
    near(cx + width / 2, x + w / 2);
    send('up', ids[0], 57, 200, 221);
    tick(); tick();
    assert.deepEqual(actions, [['pan', 'mouse'], ['resize', a]]);
    assert.equal(rect(s), null);
  });
}

test('Два переноса, общее предъявление физике и независимое завершение', () => {
  const s = scene(), { send, tick, a, b, director, u, actions } = s;
  const steps = [], step = director._physStep;
  director._physStep = function (group) {
    steps.push(group.held.map(body => [body.i, body.gen, ...body.box]));
    return step.call(this, group);
  };
  send('down', 33, 600, 137, 100);
  send('down', 21, 200, 137, 110);
  send('move', 33, 646, 137, 160);
  send('move', 21, 250, 140, 165);
  send('up', 21, 254, 141, 166);
  assert.equal(steps.length, 0);
  tick();
  assert.deepEqual(steps, [[[a, u.gen[a], 254, 204, 200, 160], [b, u.gen[b], 646, 200, 200, 160]]]);
  tick();
  assert.equal(director.bodyFor(a), null);
  assert.deepEqual(rect(s, b), [646, 200, 200, 160]);
  assert.equal(u.get_priority_body(), a);
  send('move', 33, 670, 140, 210);
  tick();
  assert.deepEqual(rect(s, b), [670, 203, 200, 160]);
  send('up', 33, 675, 140, 211);
  tick(); tick();
  assert.equal(rect(s, b), null);
  assert.equal(rect(s), null);
  assert.deepEqual(actions, []);
});

for (const grabs of [
  [[100, 200, 80, 200], [300, 200, 340, 200], [200, 120, 200, 100], [200, 280, 200, 290]],
  [[100, 120, 80, 100], [300, 280, 340, 290]],
  [[100, 280, 80, 290], [300, 120, 340, 100]],
]) test('Углы и края с камерой · ' + grabs.map(g => g.slice(0, 2)).join(' / '), () => {
  const s = scene(), { send, tick, camera, director } = s;
  for (const [id, [x, y]] of grabs.entries()) send('down', id, x, y, 100);
  assert.equal(director.grabs.size, grabs.length);
  for (const [id, [, , x, y]] of grabs.entries()) send('move', id, x, y, 140);
  camera.pan(30, 15);
  tick();
  assert.deepEqual(rect(s), [180, 180, 260, 190]);
  const writes = director.stats.instantЗаписей;
  tick();
  assert.equal(director.stats.instantЗаписей, writes);
});

test('Занятый угол не забирает свободный край, симметрия занимает ось', () => {
  const s = scene(), { send, tick, input } = s;
  send('down', 1, 100, 200, 100, { button: 2, buttons: 2 });
  for (const [id, x, y] of [[2, 300, 120], [3, 300, 200], [4, 200, 137], [5, 200, 200]]) {
    send('down', id, x, y, 110);
    assert.equal(input.pointers.get(id).role, 'busy');
    send('up', id, x, y, 120);
  }
  send('move', 6, 200, 120, 125, { buttons: 0 });
  assert.match(input.states.get(6).cursor, /resize$/);
  send('down', 6, 200, 120, 130);
  send('move', 6, 210, 100, 160);
  send('move', 1, 60, 200, 180, { button: 2, buttons: 2 });
  tick();
  assert.deepEqual(rect(s), [200, 190, 280, 180]);
  assert.deepEqual(s.actions, []);
});

test('Два нажатия в содержимом держат тело до последнего отпускания', () => {
  const s = scene(), { send, tick, input } = s;
  for (const id of [1, 2]) send('down', id, 150 + 20 * id, 200, 100);
  send('cancel', 1, 170, 200, 110);
  send('down', 3, 300, 200, 120);
  assert.equal(input.pointers.get(3).role, 'busy');
  tick(); tick();
  assert.deepEqual(rect(s), [200, 200, 200, 160]);
  send('up', 2, 190, 200, 140);
  tick(); tick();
  assert.equal(rect(s), null);
});

test('Ограничения сохраняют середину и владельцев при пересечении', () => {
  const s = scene(), { send, tick, u, a } = s;
  u.set_resize_attrs(a, true, 80, 50, 250, 200);
  send('down', 1, 100, 200, 100);
  send('down', 2, 300, 200, 100);
  for (const [t, l, r, w] of [[150, 300, 150, 80], [200, 10, 410, 250], [250, 120, 300, 180]]) {
    send('move', 1, l, 200, t);
    send('move', 2, r, 200, t);
    tick();
    assert.deepEqual(rect(s), [(l + r) / 2, 200, w, 160]);
  }
});

test('Пропорция применяется один раз, при равном изменении ведёт ширина', () => {
  const s = scene(), { send, tick, u, a } = s;
  u.set_resize_aspect(a, -1);
  send('down', 1, 300, 200, 100);
  send('down', 2, 200, 280, 101);
  send('move', 1, 350, 200, 140);
  send('move', 2, 200, 240, 150);
  tick();
  assert.deepEqual(rect(s), [225, 220, 250, 200]);
  send('move', 2, 200, 360, 190);
  tick();
  assert.deepEqual(rect(s), [250, 240, 300, 240]);
  u.set_resize_attrs(a, true, 200, 50, 220, 90);
  tick();
  assert.deepEqual(rect(s), [210, 165, 220, 90]);
});

test('Присоединение, отпускание и повторный хват между полными тактами', () => {
  const s = scene(), { send, tick, u, a, actions, director } = s;
  send('down', 1, 100, 200, 100);
  send('move', 1, 80, 200, 105);
  send('down', 2, 300, 200, 106);
  send('up', 2, 320, 200, 110);
  send('up', 1, 75, 200, 111);
  send('down', 3, 300, 200, 115);
  send('up', 3, 310, 200, 116);
  director.tick(1 / 60);
  director.tick(1 / 60);
  assert.deepEqual(actions, []);
  assert.deepEqual(rect(s), [202.5, 200, 255, 160]);
  tick();
  assert.equal(u.get_target_size_w(a), 255);
  assert.deepEqual(actions, [['resize', a]]);
  tick(); tick();
  assert.equal(director.stats.перекладокЗапрошено, 1);
  assert.equal(actions.length, 1);
});

test('Отмена не добавляет движения из координат cancel и не подтверждает размер', () => {
  const s = scene(), { send, tick, actions } = s;
  send('down', 1, 100, 200, 100);
  send('down', 2, 300, 200, 110);
  send('move', 1, 70, 200, 140);
  send('cancel', 1, 0, 0, 150);
  send('move', 2, 340, 200, 160);
  send('cancel', 2, 0, 0, 170);
  tick();
  assert.deepEqual(rect(s), [205, 200, 270, 160]);
  tick();
  assert.deepEqual(actions, []);
});

test('Смена поколения при двух захватах оставляет чужую ноду и её событие', () => {
  const s = scene(), { send, tick, engine, u, a, b, actions, director } = s;
  send('down', 1, 100, 200, 100);
  send('down', 2, 300, 200, 110);
  send('down', 3, 700, 200, 120);
  tick();
  u.free(a);
  assert.equal(u.alloc(), a);
  u.instant_set_node_place(a, 130, 120, 100, 110);
  engine.input.checkTargets();
  send('up', 1, 50, 200, 150);
  send('up', 2, 350, 200, 155);
  send('up', 3, 725, 200, 160);
  tick();
  assert.deepEqual(rect(s, b), [612.5, 200, 225, 160]);
  tick();
  assert.deepEqual(rect(s), [130, 120, 100, 110]);
  assert.equal(director.grabs.size, 0);
  assert.deepEqual(actions, [['resize', b]]);
});

test('Щипок приостанавливает только своё касание, перо остаётся на шапке', () => {
  const s = scene(), { send, tick, camera, b } = s;
  const touch = { pointerType: 'touch' };
  send('down', 1, 300, 200, 100, touch);
  send('down', 2, 600, 137, 110, { pointerType: 'pen' });
  send('down', 3, 900, 200, 120, touch);
  send('move', 3, 910, 200, 130, touch);
  send('move', 1, 250, 200, 155, touch);
  tick();
  assert.ok(camera.scale > 1);
  assert.deepEqual(rect(s), [200, 200, 200, 160]);
  const [x, y] = rect(s, b);
  near(camera.worldToScreen(x, y - 63, {}).x, 600);
  near(camera.worldToScreen(x, y - 63, {}).y, 137);
  send('up', 3, 910, 200, 180, touch);
  tick();
  near(rect(s)[2], 200);
  send('move', 1, 279, 200, 210, touch);
  tick();
  near(rect(s)[2], 200 + 29 / camera.scale);
});

test('Дроссель у каждого края свой, up учитывает также задержанное движение соседа', () => {
  const s = scene({ config: { gestureMoveMinDt: .02 } });
  const { send, tick } = s;
  send('down', 1, 100, 200, 100);
  send('down', 2, 300, 200, 119);
  send('move', 1, 80, 200, 125);
  send('move', 2, 320, 200, 126);
  tick();
  assert.deepEqual(rect(s), [190, 200, 220, 160]);
  send('up', 1, 70, 200, 127);
  tick();
  assert.deepEqual(rect(s), [195, 200, 250, 160]);
});

test('После удаления цели указатель берёт другую ноду до следующего такта', () => {
  const s = scene(), { send, tick, engine, u, a, b } = s;
  send('down', 1, 100, 200, 100);
  u.free(a);
  engine.input.checkTargets();
  send('down', 1, 700, 200, 150);
  send('up', 1, 730, 200, 180);
  tick();
  assert.deepEqual(rect(s, b), [615, 200, 230, 160]);
  assert.deepEqual(s.actions, [['resize', b]]);
});

test('Кадр берёт последнюю точку допущенной серии, следующий допуск остаётся за каждым краем', () => {
  const s = scene({config: {gestureMoveMinDt: .02}});
  const {send, tick, director} = s;
  send('down', 1, 100, 200, 100);
  send('down', 2, 300, 200, 119);
  send('move', 1, 95, 200, 122);
  send('move', 1, 90, 200, 125);
  send('move', 2, 310, 200, 126);
  tick();
  assert.deepEqual(rect(s), [195, 200, 210, 160]);
  send('move', 1, 85, 200, 138);
  send('move', 2, 315, 200, 139);
  send('move', 2, 320, 200, 141);
  tick();
  assert.deepEqual(rect(s), [205, 200, 230, 160]);
  assert.equal(director.stats.moveОбъединено, 2);
  assert.equal(director.stats.moveДроссель, 2);
  send('up', 2, 325, 200, 142);
  tick();
  assert.deepEqual(rect(s), [205, 200, 240, 160]);
});
