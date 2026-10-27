// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПРИБОР КОНСОЛИ — общий каркас для служебных панелей стенда (поток, модель, журнал, инспектор).

   DOM прибор пишет в фазе 'write' Ticker'а библиотеки (правило: один писатель в своей фазе); такт часов только
   решает, пора ли.

   Прибор перерисовывается раз в period мс и ТОЛЬКО пока виден: подписчик часов с nextDueMs = period, когда
   панель видна, и Infinity, когда скрыта, — скрытая консоль часы не будит. Перерисовка — по событию тоже
   (invalidate()), например после нажатия кнопки.

   spec: { name, period, mount(host, ctx, api) → state?, render(now, state, api), unmount?(state) }
   api:  { invalidate() } */

import { Clock } from '../../core/clock.js';
import { Ticker } from '../../../vendor/controls/l1/ticker.js';

export function instrumentView(spec) {
  return function factory(params, ctx) {
    let host = null, off = null, offWrite = null, visible = false, last = 0, dirty = true, due = false, state = null;
    const api = { invalidate() { dirty = true; Clock.wake(); } };
    return {
      mount(h) {
        host = h;
        state = spec.mount(host, ctx, api) || {};
        off = Clock.add({
          name: spec.name, order: 40,
          tick(now) {
            if (!visible || (!dirty && now - last < spec.period)) return;
            last = now; dirty = false; due = true;
            Ticker.request();
          },
          nextDueMs(now) { return !visible ? Infinity : dirty ? 0 : Math.max(0, spec.period - (now - last)); },
        });
        offWrite = Ticker.register('write', () => {
          if (!due || !host) return;
          due = false;
          spec.render(performance.now(), state, api);
        });
      },
      onShow() { visible = true; dirty = true; Clock.wake(); },
      onHide() { visible = false; },
      unmount() {
        if (off) off();
        if (offWrite) offWrite();
        if (spec.unmount) spec.unmount(state);
        if (host) host.textContent = '';
        host = null;
      },
    };
  };
}

// Мелочи разметки приборов.
export function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

export const kb = (n) => (n < 1024 ? n + ' Б' : n < 1048576 ? (n / 1024).toFixed(1) + ' КБ' : (n / 1048576).toFixed(1) + ' МБ');
export const ms = (n) => (n == null ? '—' : n < 10 ? n.toFixed(2) + ' мс' : n.toFixed(0) + ' мс');
