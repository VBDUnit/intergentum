// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Вид кнопки вкладки «Перемотка» (навык modules/custom_tabs.md §4в; решение владельца 03.11): пока идёт запись —
// красный фон и белый значок ⇄ обычная кнопка, каждые 500 мс, резко. Признак — ключ `recording` модели вкладки
// (не `null` — запись идёт). Во время показа записи (`view`) и без записи — кнопка как в tab.toml.
const HALF = 500;

// модель из кадров: полное состояние и изменения после него (как fold в view.js)
function fold(state) {
  const model = Object.assign({}, state && state.i ? state.i.model : null);
  for (const p of state ? state.p : []) if (p && p.set) Object.assign(model, p.set);
  return model;
}

export function icon(state, view, now) {
  if (view || fold(state).recording == null) return null;
  const again_ms = HALF - (now % HALF);
  return Math.floor(now / HALF) % 2 === 0
    ? { ink: '#ffffff', background: '#ff3b30', again_ms, tip: { ru: 'Перемотка — идёт запись', en: 'Timeline — recording' } }
    : { again_ms, tip: { ru: 'Перемотка — идёт запись', en: 'Timeline — recording' } };
}
