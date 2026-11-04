// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Вид кнопки вкладки пробника: в живом мире — значок «hot», красный, мигает сам (по now, повтор — again_ms); в мире
// модуля — обычный.
export function icon(state, view, now) {
  if (view) return null;
  return Math.floor(now / 500) % 2 ? { again_ms: 500 } : { icon: 'hot', ink: '#ff3030', again_ms: 500 };
}
