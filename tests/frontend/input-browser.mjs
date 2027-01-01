// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { createInputRouter } from '../../modules/gui/frontend/src/core/input-router.js';
import { setInputPort } from '../../modules/gui/frontend/vendor/controls/l1/input.js';
import { Button } from '../../modules/gui/frontend/vendor/controls/l4/button.js';
import { MessageRow } from '../../modules/gui/frontend/vendor/controls/l4/message.js';
import { Slider } from '../../modules/gui/frontend/vendor/controls/l4/slider.js';
import { Splitter } from '../../modules/gui/frontend/vendor/controls/l4/splitter.js';
import { ColorField } from '../../modules/gui/frontend/vendor/controls/l4/color_field.js';

// Два настоящих холста и перекрывающая один из них панель. Скрипты движка
// уже загружены опытом с выходом ленты из видимой части графа.
export function mountInputs(sharedRouter) {
  const router = sharedRouter || createInputRouter(window);
  setInputPort(document, router.port);
  const surface = (left, top, width, height) => {
    const node = document.createElement('div');
    node.style.cssText = 'position:fixed;z-index:100000;overflow:hidden;background:white;' +
      'left:' + left + 'px;top:' + top + 'px;width:' + width + 'px;height:' + height + 'px';
    document.body.appendChild(node);
    return node;
  };
  const canvases = [surface(10, 20, 260, 200), surface(280, 20, 260, 200)];
  const engines = canvases.map(node => {
    const engine = Intergentum.graph.createEngine({ inputPort: router.port, autoRun: false, startScenario: false,
      config: { debugHud: false, assetsBase: '/modules/gui/frontend/vendor/engine/assets/' } });
    engine.attach(node);
    engine.step(1 / 60);
    return engine;
  });
  const panel = surface(30, 30, 165, 55);
  const events = [];
  function mount(label) {
    const button = Button.lease();
    button.mount(panel, { label, onClick(e) { events.push([label, e.type, !!e.isTrusted]); } });
    button.node.style.cssText = 'width:140px;height:40px';
    return button;
  }
  let button = mount('A');
  const left = router.connect(), right = router.connect();
  const a = left.pointer(1), b = right.pointer(1);
  function send(p, type, clientX, clientY) {
    return p.send({ type, clientX, clientY, buttons: type === 'pointerup' ? 0 : 1, button: 0 });
  }
  function positions() { return engines.map(e => e.camera.x); }
  const controls = surface(12, 234, 530, 185);
  const slider = Slider.lease(), split = Splitter.lease(), color = ColorField.lease();
  const log = [];
  slider.mount(controls, {onChange:v => log.push('slider-' + Math.round(v))});
  split.mount(controls, {onDrag:dx => log.push(dx), onDragEnd:cancelled => log.push(cancelled ? 'cancel' : 'end')});
  color.mount(controls, {value:'#336699', onChange: () => log.push('color')});
  slider.node.style.cssText = 'position:absolute;left:8px;top:10px;width:180px';
  split.node.style.cssText = 'position:absolute;left:210px;top:0;width:10px;height:120px';
  color.node.style.cssText = 'position:absolute;left:234px;top:0;width:235px';
  return {
    drags() {
      const xy = node => { const r = node.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; };
      const track = xy(slider.track), edge = xy(split.node), hsv = xy(color.node.querySelector('.ctrl-cfield__sv'));
      const hue = xy(color.node.querySelector('.ctrl-cfield__hue'));
      const kb = left.keyboard(1);
      kb.bind(a);
      send(a,'pointerdown',...track);
      const busy = send(b,'pointerdown',...track);
      send(b,'pointerup',...track);
      send(b,'pointerdown',...edge);
      const held = router.captures;
      send(b,'pointermove',edge[0] + 30, edge[1]);
      send(a,'pointermove',600,5);
      const during = kb.send({type:'keydown',code:'Home'});
      send(a,'pointerup',600,5);
      kb.send({type:'keydown',code:'Home'});
      kb.send({type:'keyup',code:'Home'});
      split.update({disabled:true});
      send(b,'pointerup',...edge);
      send(a,'pointerdown',...hsv);
      const conflict = send(b,'pointerdown',...hue);
      send(b,'pointerup',...hue);
      color.onLODChanged(1);
      const stale = send(a,'pointerup',...hsv);
      color.onLODChanged(2);
      send(b,'pointerdown',...hue); send(b,'pointerup',...hue);
      send(a,'pointerdown',...track);
      slider.unmount();
      send(a,'pointerup',...track);
      return {held, busy, during, conflict, stale, log, captures:router.captures};
    },
    actions() {
      const focused = document.activeElement === button.node;
      send(a, 'pointerdown', 80, 50); send(a, 'pointerup', 80, 50);
      send(a, 'pointerdown', 80, 50); send(a, 'pointermove', 140, 50); send(a, 'pointerup', 80, 50);
      send(a, 'pointerdown', 80, 50);
      const old = button.node;
      Button.release(button);
      button = mount('B');
      send(a, 'pointerup', 80, 50);
      button.update({ busy: true });
      send(a, 'pointerdown', 80, 50); send(a, 'pointerup', 80, 50);
      return { events, focused, reused: button.node === old, captures: router.captures };
    },
    recycledRow() {
      const box = surface(30, 95, 190, 75), row = MessageRow.lease(), log = [];
      const options = id => ({ side: 'start', msg: { id, author: 'agent', chunks: [], waitLabel: 'ждёт' } });
      row.mount(box, options('first'));
      const binding = router.port.register(row.node, {
        pointerdown() { log.push('down'); },
        pointercancel(e, why) { log.push(why); },
        pointerup() { log.push('up'); },
      });
      try {
        const r = row.node.getBoundingClientRect();
        const point = [r.left + 5, r.top + 5];
        send(a, 'pointerdown', ...point);
        row.update(options('first'));
        const held = router.captures;
        row.update(options('next'));
        row.update(options('first'));
        send(a, 'pointerup', ...point);
        return { log, held, captures: router.captures };
      } finally { binding.close(); MessageRow.release(row); box.remove(); }
    },
    graphs() {
      const before = positions();
      send(a, 'pointerdown', 80, 140);
      send(b, 'pointerdown', 360, 140);
      send(a, 'pointermove', 300, 140);
      send(b, 'pointermove', 390, 140);
      const held = router.captures;
      engines[0].clearWorld();
      const remaining = router.captures;
      send(a, 'pointerup', 300, 140);
      send(b, 'pointermove', 410, 140);
      send(b, 'pointerup', 410, 140);
      const dx = positions().map((x, i) => Math.round((x - before[i]) * engines[i].camera.scale));
      return { held, remaining, dx, captures: router.captures };
    },
    dispose() {
      left.close(); right.close();
      Slider.release(slider); Splitter.release(split); ColorField.release(color); controls.remove();
      Button.release(button);
      for (const e of engines) e.detach();
      for (const node of [...canvases, panel]) node.remove();
      if (!sharedRouter) { setInputPort(document, null); router.dispose(); }
    },
  };
}
