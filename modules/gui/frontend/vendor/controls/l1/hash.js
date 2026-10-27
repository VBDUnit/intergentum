// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Детерминированная случайность (НЕЛЬЗЯ-9: Math.random запрещён).
// Зерно из строки — seedOf из l1/rng.js (копия генератора «чистой комнаты», Л-37;
// эталонные векторы — tests/frontend/rng_acceptance.mjs). Дальше — поток xorshift32.
// Всё воспроизводимо: один сид → бит-в-бит одна и та же последовательность,
// значит churn-прогон можно сверять чек-суммой между запусками.

export {seedOf} from './rng.js';

// xorshift32 — поток без аллокаций, состояние в одном int32.
export class Rng {
  constructor(seed) {
    this.s = (seed | 0) || 19920905;   // любое ненулевое: 0 — неподвижная точка xorshift
  }
  // uint32
  next() {
    let x = this.s;
    x ^= x << 13; x >>>= 0;
    x ^= x >>> 17;
    x ^= x << 5;  x >>>= 0;
    this.s = x;
    return x;
  }
  float()   { return this.next() / 4294967296; }
  int(n)    { return (this.float() * n) | 0; }
  pick(arr) { return arr[this.int(arr.length)]; }
  reseed(seed) { this.s = (seed | 0) || 19920905; }
}
