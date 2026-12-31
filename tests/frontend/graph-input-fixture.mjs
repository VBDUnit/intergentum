// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Стенд ввода. Хозяин холста отвечает только за подписки, смещение и захват.
import { G, AGENT, GUI, ROOM, body, scoped } from './graph-fixture.mjs';

export class Surface {
  style = {};
  captured = new Set();
  listeners = new Map();
  contains(node) { return node === this; }
  getBoundingClientRect() { return { left: 11, top: 19, width: 1200, height: 650 }; }
  setPointerCapture(id) { this.captured.add(id); }
  releasePointerCapture(id) { this.captured.delete(id); }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type).add(fn);
  }
  removeEventListener(type, fn) { this.listeners.get(type)?.delete(fn); }
  send(type, props = {}) {
    const event = { type, target: this, preventDefault() { this.defaultPrevented = true; },
      stopPropagation() { this.stopped = true; }, ...props };
    for (const fn of this.listeners.get(type) ?? []) fn(event);
    return event;
  }
}

export function scene({ win = new Surface(), host = new Surface(), inputPort, config = {} } = {}) {
  const engine = G.createEngine({ capacity: 64, autoRun: false, startScenario: false, inputPort,
    config: { nodeHeaderPx: 32, directorAutoPins: false, debugHud: false,
      wheelCoverMarginPx: 1, wheelCameraLatchMs: 250, ...config } });
  const { universe: u, camera, demiurge: d, director } = engine;
  camera.setViewport(1200, 650);
  const r = body(u, ROOM, -1, 0, 0, { w: 1200, h: 650 });
  const size = { pin: 1, w: 200, h: 160 };
  const a = body(u, GUI, r, 200, 200, size), b = body(u, AGENT, r, 600, 200, size);
  for (const i of [a, b]) u.set_resize_attrs(i, true, 10, 10, 1500, 1000);
  const actions = [];
  engine._hostRect = host.getBoundingClientRect();
  engine._camGesture = (kind, type) => actions.push([kind, type]);
  for (const name of ['onNodeClick', 'onNodeDblClick', 'onNodeContextMenu']) {
    engine[name] = (_, info) => actions.push([name, info.i]);
  }
  engine.onNodeResized = (_, info) => actions.push(['resize', info.i]);
  const saved = globalThis.window;
  globalThis.window = win;
  try { engine._bindInput(host); } finally { globalThis.window = saved; }
  const input = engine.input;
  function send(type, pointerId, x, y, timeStamp, extra = {}) {
    const target = ['up', 'cancel'].includes(type) ? win : host;
    const event = ['wheel', 'lostpointercapture', 'dblclick', 'contextmenu'].includes(type) ? type : 'pointer' + type;
    return target.send(event, { pointerId, clientX: x + 11, clientY: y + 19, pointerType: 'mouse',
      buttons: type === 'down' || type === 'move' ? 1 : 0, button: 0, timeStamp, target: host, ...extra });
  }
  function tick() {
    director.tick(1 / 60);
    scoped(u, 'targets', () => d.set_instant_target_if_need());
    scoped(u, 'fact', () => d.set_instant_facts_if_need());
    director.consumed();
    engine._flushEvents();
  }
  // Включая команды, укладку, анимацию и рамки. Без вывода в DOM.
  function fullTick() {
    const write = engine.dom.writeFrame;
    engine.dom.writeFrame = () => {};
    try { engine.step(1 / 60); } finally { engine.dom.writeFrame = write; }
  }
  return { u, d, r, a, b, engine, input, director, camera, host, win, send, tick, fullTick, actions };
}
