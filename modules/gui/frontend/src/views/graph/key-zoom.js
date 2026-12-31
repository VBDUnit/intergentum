// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ЗУМ КЛАВИШАМИ И КНОПКАМИ «+» И «−» — с плавным разгоном (владелец, 27.10.2026).

   Зажал — камера приближается (отдаляется) к центру видимой части графа; чем дольше держишь, тем быстрее: скорость в
   логарифме масштаба растёт от V0 до VMAX за RAMP_S (мягко, квадратом). Отпустил — скорость гаснет за долю секунды,
   без рывка. Зум — ручкой движка engine.zoomBy (Д-38): для движка это жест человека, как колесо (прерывает перелёт,
   выключает режиссёра).

   Клавиши — по физическому месту (раскладка не важна): «+» — Equal и NumpadAdd, «−» — Minus и NumpadSubtract.
   Не перехватываем: фокус в поле ввода (поле ноды, композер, плашка GUI, поиск, настройки) — там это символы;
   с Ctrl / Cmd / Alt — это масштаб страницы браузера и чужие сочетания. Ушёл фокус из окна — всё отпущено.

   Такт — общий (core/clock.js): пока едем, просим каждый кадр; стоим — спим. */

import { Tooltip } from '../../../vendor/controls/l4/tooltip.js';
import { Clock } from '../../core/clock.js';
import { bindAttr } from '../../core/lang/index.js';
import { tip, untip } from '../../app/tips.js';
import { bindControl, pointerHover } from '../../../vendor/controls/l1/input.js';
import { zoomTexts as ZT } from './texts.js';

const V0 = 0.8;        // ln масштаба в секунду на старте (×2,2 за секунду)
const VMAX = 2.6;      // предел (×13 за секунду)
const RAMP_S = 1.2;    // за сколько секунд удержания скорость доходит до предела
const FOLLOW = 14;     // как быстро скорость догоняет нужную (1/с) — без скачка на старте
const STOP_TAU = 0.09; // затухание после отпускания, с
const KEYS = { Equal: 1, NumpadAdd: 1, Minus: -1, NumpadSubtract: -1 };

const editable = (t) => !!(t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName)));

const HOLD_MS = 250;
const STEP = 1.12;

export function installGraphZoom(engine, overlay) {
  const group = document.createElement('div');
  group.className = 'graph-zoom';
  overlay.append(group);

  const held = new Map(), surfaces = [];
  const hover = pointerHover(group);
  const pointerKey = Symbol('zoom pointer');
  let dir = 0, since = 0, v = 0, last = 0, limit = null;
  let press = null, visible = false;

  function sync(now) {
    const next = [...held.values()].at(-1) ?? 0;
    if (next !== dir) { dir = next; since = now; limit = null; }
    Clock.wake();
  }

  function cancel() {
    const pointer = press;
    press = null;
    group.removeAttribute('data-pressed');
    held.clear();
    dir = v = last = 0;
    limit = null;
    if (pointer && typeof pointer.id === 'number' && pointer.button.hasPointerCapture(pointer.id)) pointer.button.releasePointerCapture(pointer.id);
  }

  function release(event, click) {
    if (!press || event.pointerId !== press.id) return;
    const { button, direction, id, started } = press;
    press = null;
    group.removeAttribute('data-pressed');
    if (typeof id === 'number' && button.hasPointerCapture(id)) button.releasePointerCapture(id);
    if (held.delete(pointerKey)) {
      if (!click) { v = 0; last = 0; }
      sync(performance.now());
      return;
    }
    if (!click || started) return;
    const bounds = button.getBoundingClientRect();
    if (event.clientX >= bounds.left && event.clientX <= bounds.right &&
        event.clientY >= bounds.top && event.clientY <= bounds.bottom) engine.zoomBy(STEP ** direction);
  }

  function make(symbol, direction, label) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = symbol;
    bindAttr(button, 'aria-label', label);
    tip(button, label);
    group.append(button);
    button.addEventListener('click', (event) => {
      if (event.detail === 0) engine.zoomBy(STEP ** direction);
      else Tooltip.hide(); // Касание может породить совместимое мышиное наведение перед click.
    });
    const down = event => {
      if (!visible || press || event.button !== 0) return false;
      if (typeof event.pointerId === 'number') button.setPointerCapture(event.pointerId);
      press = { button, direction, id: event.pointerId, deadline: performance.now() + HOLD_MS, started: false };
      group.setAttribute('data-pressed', '');
      Clock.wake();
      return true;
    };
    button.addEventListener('pointerdown', down);
    surfaces.push(bindControl(null, button, {
      focusable: () => visible,
      pointerenter: hover.pointerenter, pointerleave: hover.pointerleave,
      pointerdown: down, pointerup: e => release(e, true), pointercancel: e => release(e, false),
      key(e) {
        if (e.type !== 'keydown' || !['Enter', 'Space'].includes(e.code)) return false;
        if (!e.repeat) engine.zoomBy(STEP ** direction);
        return true;
      },
    }));
    button.addEventListener('pointerup', (event) => release(event, true));
    button.addEventListener('pointercancel', (event) => release(event, false));
    button.addEventListener('lostpointercapture', (event) => release(event, false));
    button.addEventListener('contextmenu', (event) => event.preventDefault());
    return button;
  }

  const buttons = [make('+', 1, ZT.in), make('−', -1, ZT.out)];
  group.addEventListener('pointerenter', (event) => {
    if (event.pointerType !== 'touch' && !event.buttons) group.setAttribute('data-hover', '');
  });
  group.addEventListener('pointerleave', () => group.removeAttribute('data-hover'));

  const zoomId = e => e.keyboard ? e.keyboard.generation + ':' + e.code : e.code;
  const onDown = (event) => {
    const d = KEYS[event.code];
    if (!visible || event.defaultPrevented || !d || event.ctrlKey || event.metaKey || event.altKey || editable(event.target) || event.target?.closest?.('[data-text-editor]')) return false;
    event.preventDefault();
    if (event.repeat) return;
    const id = zoomId(event);
    held.delete(id);
    held.set(id, d);
    sync(performance.now());
  };
  const onUp = (event) => { if (held.delete(zoomId(event))) sync(performance.now()); };
  const onBlur = () => { cancel(); group.removeAttribute('data-hover'); };
  const onVisibility = () => { if (document.hidden) onBlur(); };
  const offKeys = engine.inputPort?.listenKeys?.(overlay.parentNode, onDown, onUp, onUp);
  window.addEventListener('keydown', onDown);
  window.addEventListener('keyup', onUp);
  window.addEventListener('blur', onBlur);
  document.addEventListener('visibilitychange', onVisibility);

  const off = Clock.add({
    name: 'graph-zoom',
    order: 29,
    tick(now) {
      if (press && !press.started && now >= press.deadline) {
        press.started = true;
        held.set(pointerKey, press.direction);
        sync(now);
      }
      if ((!dir && !v) || (limit !== null && engine.getCamera().k === limit)) { last = 0; return; }
      limit = null;
      const dt = last ? Math.min(0.1, (now - last) / 1000) : 0;
      last = now;
      if (dir) {
        const r = Math.min(1, (now - since) / 1000 / RAMP_S);
        const want = dir * (V0 + (VMAX - V0) * r * r);
        v += (want - v) * Math.min(1, dt * FOLLOW);
      } else {
        v *= Math.exp(-dt / STOP_TAU);
        if (Math.abs(v) < 0.02) v = 0;
      }
      if (v && dt) {
        const before = engine.getCamera().k;
        engine.zoomBy(Math.exp(v * dt));
        if (engine.getCamera().k === before) { limit = before; v = 0; }
      }
    },
    nextDueMs(now) {
      if ((dir || v) && limit === null) return 0;
      return press && !press.started ? Math.max(0, press.deadline - now) : Infinity;
    },
  });

  return {
    show() { visible = true; },
    hide() {
      visible = false;
      for (const surface of surfaces) surface?.cancel('hide');
      hover.reset();
      onBlur();
    },
    destroy() {
      onBlur();
      off();
      offKeys?.();
      for (const surface of surfaces) surface?.close();
      for (const button of buttons) untip(button);
      group.remove();
      window.removeEventListener('keydown', onDown);
      window.removeEventListener('keyup', onUp);
      window.removeEventListener('blur', onBlur);
      document.removeEventListener('visibilitychange', onVisibility);
    },
  };
}
