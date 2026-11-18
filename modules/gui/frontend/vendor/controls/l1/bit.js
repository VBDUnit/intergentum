// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// BIT (Fenwick tree) — префикс-суммы за O(log n) и поиск индекса по
// целевой префикс-сумме за O(log n). Индексы 1-based внутри, наружу —
// 0-based. Используется в Virt для суммы высот и поиска первой видимой
// строки по scrollTop. Чистая арифметика, никаких зависимостей.

// tree — Float32Array длины n+1 (индекс 0 не используется).
// values для инициализации — Float32Array длины n.

export function bitBuild(n) { return new Float32Array(n + 1); }

export function bitFill(tree, values, unknown = 0) {
  // Быстрая O(n) сборка: суммируем, распределяем.
  const n = tree.length - 1;
  for (let i = 1; i <= n; i++) tree[i] = values[i - 1] || unknown;
  for (let i = 1; i <= n; i++) {
    const j = i + (i & -i);
    if (j <= n) tree[j] += tree[i];
  }
}

// Прибавить delta к элементу i (0-based).
export function bitAdd(tree, i, delta) {
  const n = tree.length;
  for (++i; i < n; i += i & -i) tree[i] += delta;
}

// Сумма префикса [0..i] (0-based включительно). Для i<0 — 0.
export function bitPrefix(tree, i) {
  if (i < 0) return 0;
  let s = 0;
  for (++i; i > 0; i -= i & -i) s += tree[i];
  return s;
}

// Найти минимальный k (0-based), чтобы prefix(k) > target.
// Двоичный подъём: за O(log n), не O(log² n).
// Если target больше всей суммы — вернёт n (за пределами).
export function bitFind(tree, target) {
  const n = tree.length - 1;
  let pos = 0;
  let bit = 1; while (bit * 2 <= n) bit *= 2;
  let sum = 0;
  for (; bit > 0; bit >>= 1) {
    const nxt = pos + bit;
    if (nxt <= n && sum + tree[nxt] <= target) {
      pos = nxt;
      sum += tree[nxt];
    }
  }
  return pos;
}
