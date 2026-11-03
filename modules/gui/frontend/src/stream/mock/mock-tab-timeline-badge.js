// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* badge.js модуля-образца «перемотка» (стенд): вид кнопки вкладки по состоянию модуля. Формат состояния знает только
   модуль: I — { v, model }, P — { v, set }. Показ записи — зелёный «▶»; идёт (не пауза) — красная точка, мигает. */
export function icon(state, view) {
  if (view) return { icon: 'play', ink: '#3ecf6e' };
  if (!state || !state.i) return null;
  let paused = !!(state.i.model && state.i.model.paused);
  for (const p of state.p) if (p && p.set && 'paused' in p.set) paused = !!p.set.paused;
  return paused ? null : { icon: 'rec', ink: '#ff3b30', blink: true, tip: { ru: 'Перемотка — идёт запись', en: 'Timeline — recording' } };
}
