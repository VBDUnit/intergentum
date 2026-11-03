// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Вид кнопки вкладки пробника: в живом мире — значок «hot», красный, мигает; в мире модуля — обычный.
export function icon(state, view) {
  return view ? null : { icon: 'hot', ink: '#ff3030', blink: true };
}
