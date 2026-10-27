// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Relax — банк пружин: value → target с шагом v += (t-v)*k.
// Индексы аллоцируются, значения лежат в Float32Array, никаких аллокаций
// на горячем пути. При достижении порога пружина «примагничивается» и
// перестаёт тикаться (spящее состояние). set() будит её и просит кадр.

import {Ticker} from './ticker.js';

const CAP = 4096;
const val = new Float32Array(CAP);
const tgt = new Float32Array(CAP);
const rate = new Float32Array(CAP);
const eps  = new Float32Array(CAP);
// 0 = free, 1 = active (тикается), 2 = sleep (примагничена)
const state = new Uint8Array(CAP);

let head = 0;
const freeList = [];

export const Relax = {
  alloc(initial = 0, k = 0.25, threshold = 0.001) {
    let i;
    if (freeList.length) i = freeList.pop();
    else {
      if (head >= CAP) throw new Error('[relax] переполнение банка ' + CAP);
      i = head++;
    }
    val[i] = initial; tgt[i] = initial;
    rate[i] = k; eps[i] = threshold;
    state[i] = 2;
    return i;
  },
  release(i) { state[i] = 0; freeList.push(i); },

  set(i, t) {
    if (tgt[i] === t) return;
    tgt[i] = t;
    state[i] = 1;
    Ticker.request();
  },
  jump(i, v) { val[i] = v; tgt[i] = v; state[i] = 2; },
  get(i) { return val[i]; },
  target(i) { return tgt[i]; },
  active(i) { return state[i] === 1; },
};

function tickRelax() {
  let anyActive = false;
  for (let i = 0; i < head; i++) {
    if (state[i] !== 1) continue;
    const d = tgt[i] - val[i];
    if (d < eps[i] && d > -eps[i]) {
      val[i] = tgt[i];
      state[i] = 2;
      continue;
    }
    val[i] += d * rate[i];
    anyActive = true;
  }
  if (anyActive) Ticker.request();
}

Ticker.register('relax', tickRelax);
