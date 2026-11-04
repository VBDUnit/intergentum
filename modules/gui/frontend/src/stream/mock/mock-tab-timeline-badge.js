// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* badge.js модуля-образца «перемотка» (стенд): вид кнопки вкладки по состоянию модуля. Формат состояния знает только
   модуль: I — { v, model }, P — { v, set }. Показ записи — зелёный «▶»; идёт (не пауза) — мигает сам: красный фон и
   белая точка ⇄ обычная кнопка, полпериода 500 мс (по now; повтор — again_ms). */
const HALF = 500;

export function icon(state, view, now) {
  if (view) return { icon: 'play', ink: '#3ecf6e' };
  if (!state || !state.i) return null;
  let paused = !!(state.i.model && state.i.model.paused);
  for (const p of state.p) if (p && p.set && 'paused' in p.set) paused = !!p.set.paused;
  if (paused) return null;
  const on = Math.floor(now / HALF) % 2 === 0;
  const tip = { ru: 'Перемотка — идёт запись', en: 'Timeline — recording' };
  return on ? { icon: 'rec', ink: '#ffffff', background: '#ff3b30', tip, again_ms: HALF - (now % HALF) }
    : { tip, again_ms: HALF - (now % HALF) };
}
