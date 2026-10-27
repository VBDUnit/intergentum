// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Ticker — единственный rAF на всё приложение.
// Фазы в фиксированном порядке: apply → relax → write → measure.
// Кадр запускается только после .request(); в конце кадра, если никто
// не запросил ещё, ticker засыпает. Свой rAF в контролах запрещён.

const PHASES = ['apply', 'relax', 'write', 'measure'];
const phases = {apply: [], relax: [], write: [], measure: []};

let requested = false;
// scheduled — ОТДЕЛЬНОЕ состояние от requested. Раньше один флаг служил
// и «запрошен кадр», и «rAF назначен». Если назначенный кадр не пришёл
// (скрытый iframe, отброшенный колбэк), requested оставался true навсегда,
// и все последующие request() уходили в ранний выход — тикер не будился
// больше никогда, а грязные флаги висели неразобранными.
let scheduled = false;
// Номер назначенного rAF. Цепочка кадров обязана быть ОДНА: при возврате
// вкладки старый rAF мог не потеряться, а дождаться — и тогда две цепочки
// жили бы вечно, каждый кадр прогонял бы все фазы ДВАЖДЫ (стенд показал
// «тикер 236 кадр/с из 118 возможных»).
let rafId = 0;
let ticking = false;
let currentPhase = null;  // текущая фаза (вне кадра — null)

export const stats = {
  apply: 0, relax: 0, write: 0, measure: 0,
  frames: 0, lastFrameMs: 0, budgetMs: 16,
};

function schedule() {
  if (scheduled) return;
  scheduled = true;
  rafId = requestAnimationFrame(tick);
}

function tick(now) {
  scheduled = false;
  rafId = 0;
  requested = false;
  ticking = true;
  const frameT0 = performance.now();
  for (let p = 0; p < PHASES.length; p++) {
    const name = PHASES[p];
    const list = phases[name];
    const t0 = performance.now();
    currentPhase = name;
    for (let i = 0; i < list.length; i++) {
      try { list[i](now); }
      catch (e) { console.error('[ticker]', name, e); }
    }
    stats[name] = performance.now() - t0;
  }
  currentPhase = null;
  stats.lastFrameMs = performance.now() - frameT0;
  stats.frames++;
  ticking = false;
  if (requested) schedule();
}

// Возврат во видимость: назначенный в скрытом состоянии rAF мог быть
// отброшен. Если кадр всё ещё нужен — перезаказываем.
if (typeof document !== 'undefined') {
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState !== 'visible') return;
    if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
    scheduled = false;
    if (requested && !ticking) schedule();
  });
}

export const Ticker = {
  register(phase, fn) {
    const list = phases[phase];
    if (!list) throw new Error('[ticker] неизвестная фаза: ' + phase);
    list.push(fn);
    return () => {
      const i = list.indexOf(fn);
      if (i >= 0) list.splice(i, 1);
    };
  },
  request() {
    requested = true;
    if (!ticking) schedule();
  },
  stats,
  isTicking() { return ticking; },
  currentPhase() { return currentPhase; },
};
