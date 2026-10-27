// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ЗУМ КЛАВИШАМИ «+» И «−» — с плавным разгоном (владелец, 27.10.2026).

   Зажал — камера приближается (отдаляется) к центру видимой части графа; чем дольше держишь, тем быстрее: скорость в
   логарифме масштаба растёт от V0 до VMAX за RAMP_S (мягко, квадратом). Отпустил — скорость гаснет за долю секунды,
   без рывка. Зум — ручкой движка engine.zoomBy (Д-38): для движка это жест человека, как колесо (прерывает перелёт,
   выключает режиссёра).

   Клавиши — по физическому месту (раскладка не важна): «+» — Equal и NumpadAdd, «−» — Minus и NumpadSubtract.
   Не перехватываем: фокус в поле ввода (поле ноды, композер, плашка GUI, поиск, настройки) — там это символы;
   с Ctrl / Cmd / Alt — это масштаб страницы браузера и чужие сочетания. Ушёл фокус из окна — всё отпущено.

   Такт — общий (core/clock.js): пока едем, просим каждый кадр; стоим — спим. */

import { Clock } from '../../core/clock.js';

const V0 = 0.8;        // ln масштаба в секунду на старте (×2,2 за секунду)
const VMAX = 2.6;      // предел (×13 за секунду)
const RAMP_S = 1.2;    // за сколько секунд удержания скорость доходит до предела
const FOLLOW = 14;     // как быстро скорость догоняет нужную (1/с) — без скачка на старте
const STOP_TAU = 0.09; // затухание после отпускания, с
const KEYS = { Equal: 1, NumpadAdd: 1, Minus: -1, NumpadSubtract: -1 };

const editable = (t) => !!(t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName)));

export function installKeyZoom(engine) {
  const held = new Map();   // code → направление; последняя зажатая — главная
  let dir = 0, since = 0, v = 0, last = 0;

  function sync(now) {
    const next = held.size ? [...held.values()].pop() : 0;
    if (next !== dir) { dir = next; since = now; }
    Clock.wake();
  }
  const onDown = (e) => {
    const d = KEYS[e.code];
    if (!d || e.ctrlKey || e.metaKey || e.altKey || editable(e.target)) return;
    e.preventDefault();
    if (e.repeat && held.has(e.code)) return;
    held.delete(e.code); held.set(e.code, d);
    sync(performance.now());
  };
  const onUp = (e) => { if (held.delete(e.code)) sync(performance.now()); };
  const onBlur = () => { if (held.size) { held.clear(); sync(performance.now()); } };
  window.addEventListener('keydown', onDown);
  window.addEventListener('keyup', onUp);
  window.addEventListener('blur', onBlur);

  const off = Clock.add({
    name: 'key-zoom',
    order: 29,               // перед графом: камера сдвинута до его такта
    tick(now) {
      const dt = last ? Math.min(0.1, (now - last) / 1000) : 0;
      last = now;
      if (!dir && !v) { last = 0; return; }
      if (dir) {
        const r = Math.min(1, (now - since) / 1000 / RAMP_S);
        const want = dir * (V0 + (VMAX - V0) * r * r);
        v += (want - v) * Math.min(1, dt * FOLLOW);
      } else {
        v *= Math.exp(-dt / STOP_TAU);
        if (Math.abs(v) < 0.02) v = 0;
      }
      if (v && dt) engine.zoomBy(Math.exp(v * dt));
    },
    nextDueMs: () => (dir || v ? 0 : Infinity),
  });

  return {
    destroy() {
      off();
      window.removeEventListener('keydown', onDown);
      window.removeEventListener('keyup', onUp);
      window.removeEventListener('blur', onBlur);
    },
  };
}
