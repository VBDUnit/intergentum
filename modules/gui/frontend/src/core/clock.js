// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ЧАСЫ — один глобальный такт приложения.

   Что делает
   - Раз в кадр экрана по очереди зовёт подписчиков: tick(now). Каждый подписчик сам решает, нужно ли ему
     что-то делать (граф, например, сам дросселирует свой мир).
   - Собирает у подписчиков nextDueMs(now) — «когда мне снова нужен такт»: 0 — каждый кадр, N — через N мс,
     Infinity — сплю до события. По минимуму решает: следующий кадр, таймер или сон.
   - Будится вводом пользователя (указатель, колесо, клавиатура) и явным Clock.wake() (пришли данные и т.п.).

   Почему без своего requestAnimationFrame
   - У библиотеки контролов уже есть единственный кадр на приложение — Ticker (фазы apply → relax → write →
     measure, кадр только по запросу). Часы садятся в его фазу 'apply' и регистрируются ПЕРВЫМИ (модуль
     импортируется первым в main.js). Итог: один кадр на всё приложение, без правок библиотеки.
   - Граф и подписчики, которые трогают контролы либы, работают внутри фазы 'apply' — там библиотека разрешает
     менять модели контролов (virt._assertPhase пропускает apply/relax).

   Чего не делает
   - Не знает, кто его подписчики и что они делают. Не пишет DOM.
   - Не крутит кадры впустую: если всем подписчикам ничего не нужно — не просит следующий кадр. */

import { Ticker } from '../../vendor/controls/l1/ticker.js';

const FRAME_MS = 20;          // «нужен в пределах кадра» → просим следующий кадр, а не таймер

const subs = [];              // { name, order, tick(now), nextDueMs(now) } — по возрастанию order
let timer = 0, timerAt = Infinity;
let inputBound = false;

export const clockStats = {
  frames: 0,                  // сколько тактов прошло
  lastMs: 0,                  // длительность последнего такта (все подписчики)
  nextDueMs: Infinity,        // что решили в последнем такте
  mode: 'sleep',              // 'frame' | 'timer' | 'sleep'
  perSub: Object.create(null) // name → { ms, due }
};

function onApply(now) {
  const t0 = performance.now();
  let due = Infinity;
  for (let i = 0; i < subs.length; i++) {
    const s = subs[i];
    const ts = performance.now();
    try { if (s.tick) s.tick(now); }
    catch (e) { console.error('[clock] подписчик «' + s.name + '» упал в tick:', e); }
    let d = Infinity;
    try { d = s.nextDueMs ? s.nextDueMs(now) : Infinity; }
    catch (e) { console.error('[clock] подписчик «' + s.name + '» упал в nextDueMs:', e); }
    if (!(d >= 0)) d = 0;                      // NaN и отрицательные — «нужен сейчас»
    if (d < due) due = d;
    const ps = clockStats.perSub[s.name] || (clockStats.perSub[s.name] = { ms: 0, due: Infinity });
    ps.ms = performance.now() - ts; ps.due = d;
  }
  clockStats.frames++;
  clockStats.lastMs = performance.now() - t0;
  clockStats.nextDueMs = due;
  plan(due);
}

function plan(due) {
  if (due <= FRAME_MS) { cancelTimer(); clockStats.mode = 'frame'; Ticker.request(); return; }
  if (due === Infinity) { cancelTimer(); clockStats.mode = 'sleep'; return; }
  clockStats.mode = 'timer';
  const at = performance.now() + due;
  if (timer && timerAt <= at) return;          // уже стоит более ранний будильник
  cancelTimer();
  timerAt = at;
  timer = setTimeout(() => { timer = 0; timerAt = Infinity; Ticker.request(); }, due);
}

function cancelTimer() { if (timer) { clearTimeout(timer); timer = 0; timerAt = Infinity; } }

Ticker.register('apply', onApply);

export const Clock = {
  /* Подписаться. sub = { name, order?, tick?(now), nextDueMs?(now) }. Меньший order — раньше в такте.
     Принятые порядки: 0 — шина (разослать изменения), 10 — зеркало модели (забрать грязное),
     20 — представления, 30 — граф. Возвращает функцию отписки. */
  add(sub) {
    if (!sub || !sub.name) throw new Error('[clock] у подписчика нужно имя');
    const s = Object.assign({ order: 20 }, sub);
    let i = subs.length;
    while (i > 0 && subs[i - 1].order > s.order) i--;
    subs.splice(i, 0, s);
    Clock.wake();
    return () => { const k = subs.indexOf(s); if (k >= 0) subs.splice(k, 1); delete clockStats.perSub[s.name]; };
  },

  /* Разбудить: в ближайший кадр будет такт. Звать при любом внешнем событии, которое должно отразиться. */
  wake() { cancelTimer(); Ticker.request(); },

  /* Будить такт вводом пользователя на корне приложения (пассивно, без перехвата). Один раз. */
  bindInput(root) {
    if (inputBound) return;
    inputBound = true;
    const w = () => Clock.wake();
    const o = { capture: true, passive: true };
    for (const t of ['pointerdown', 'pointermove', 'pointerup', 'wheel', 'keydown', 'keyup', 'focusin'])
      root.addEventListener(t, w, o);
  },

  stats: clockStats,
};
