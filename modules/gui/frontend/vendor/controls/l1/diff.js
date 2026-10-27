// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// diff — построчный и пословный диф (М-1, этап М5). Без DOM.
//
// diffLines(a, b) → ops: [{eq: true, a, b, n} | {eq: false, aFrom, aTo, bFrom, bTo}]
//   a, b — массивы строк. Алгоритм — «patience»: общие начало и конец
//   отрезаются; в середине опоры — строки, уникальные в обоих кусках, их
//   наибольшая возрастающая цепочка; между опорами — рекурсия; кусок без
//   опор и небольшой — Myers; большой без опор — честная замена целиком
//   (без зависания на 10 МБ). Устойчив к перестановкам и повторам.
// diffWords(x, y) → {a: [[from, to]], b: [[from, to]]} — что внутри строк
//   удалено / добавлено; слова, пробелы и знаки — отдельными кусками.

const MYERS_MAX = 2e6;      // (n·m) куска, ниже которого — Myers

export function diffLines(a, b) {
  const ops = [];
  const push = (o) => {
    const last = ops[ops.length - 1];
    if (o.eq) { if (!o.n) return; if (last && last.eq) { last.n += o.n; return; } ops.push(o); return; }
    if (o.aFrom === o.aTo && o.bFrom === o.bTo) return;
    if (last && !last.eq && last.aTo === o.aFrom && last.bTo === o.bFrom) { last.aTo = o.aTo; last.bTo = o.bTo; return; }
    ops.push(o);
  };
  rec(a, b, 0, a.length, 0, b.length, push);
  return ops;
}

function rec(a, b, a0, a1, b0, b1, push) {
  let p = 0;
  while (a0 + p < a1 && b0 + p < b1 && a[a0 + p] === b[b0 + p]) p++;
  let s = 0;
  while (a1 - s > a0 + p && b1 - s > b0 + p && a[a1 - 1 - s] === b[b1 - 1 - s]) s++;
  push({eq: true, a: a0, b: b0, n: p});
  const A0 = a0 + p, A1 = a1 - s, B0 = b0 + p, B1 = b1 - s;
  if (A0 === A1 || B0 === B1) push({eq: false, aFrom: A0, aTo: A1, bFrom: B0, bTo: B1});
  else {
    const anchors = unique(a, b, A0, A1, B0, B1);
    if (anchors.length) {
      let pa = A0, pb = B0;
      for (const [ia, ib] of anchors) {
        rec(a, b, pa, ia, pb, ib, push);
        push({eq: true, a: ia, b: ib, n: 1});
        pa = ia + 1; pb = ib + 1;
      }
      rec(a, b, pa, A1, pb, B1, push);
    } else if ((A1 - A0) * (B1 - B0) <= MYERS_MAX) myers(a, b, A0, A1, B0, B1, push);
    else push({eq: false, aFrom: A0, aTo: A1, bFrom: B0, bTo: B1});
  }
  push({eq: true, a: A1, b: B1, n: s});
}

// Уникальные в обоих кусках строки → наибольшая возрастающая цепочка по b.
function unique(a, b, a0, a1, b0, b1) {
  const m = new Map();
  for (let i = a0; i < a1; i++) { const e = m.get(a[i]); if (e) e.ca++; else m.set(a[i], {ca: 1, cb: 0, ia: i, ib: -1}); }
  for (let j = b0; j < b1; j++) { const e = m.get(b[j]); if (e) { e.cb++; e.ib = j; } }
  const pairs = [];
  for (const e of m.values()) if (e.ca === 1 && e.cb === 1) pairs.push([e.ia, e.ib]);
  if (!pairs.length) return pairs;
  pairs.sort((x, y) => x[0] - y[0]);
  // LIS по ib (patience sorting).
  const tails = [], prev = new Array(pairs.length), idx = [];
  for (let k = 0; k < pairs.length; k++) {
    const v = pairs[k][1];
    let lo = 0, hi = tails.length;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (pairs[tails[mid]][1] < v) lo = mid + 1; else hi = mid; }
    prev[k] = lo ? tails[lo - 1] : -1;
    tails[lo] = k;
    idx[lo] = k;
  }
  const out = [];
  for (let k = tails[tails.length - 1]; k >= 0; k = prev[k]) out.push(pairs[k]);
  return out.reverse();
}

// Myers O(ND) с восстановлением пути.
function myers(a, b, a0, a1, b0, b1, push) {
  const n = a1 - a0, m = b1 - b0, max = n + m, off = max;
  const v = new Int32Array(2 * max + 2);
  const trace = [];
  let done = false;
  for (let d = 0; d <= max && !done; d++) {
    trace.push(v.slice());
    for (let k = -d; k <= d; k += 2) {
      let x = (k === -d || (k !== d && v[off + k - 1] < v[off + k + 1])) ? v[off + k + 1] : v[off + k - 1] + 1;
      let y = x - k;
      while (x < n && y < m && a[a0 + x] === b[b0 + y]) { x++; y++; }
      v[off + k] = x;
      if (x >= n && y >= m) { done = true; break; }
    }
  }
  // Назад по следу → шаги.
  const steps = [];
  let x = n, y = m;
  for (let d = trace.length - 1; d > 0; d--) {
    const vv = trace[d], k = x - y;
    const pk = (k === -d || (k !== d && vv[off + k - 1] < vv[off + k + 1])) ? k + 1 : k - 1;
    const px = vv[off + pk], py = px - pk;
    while (x > px && y > py) { steps.push('='); x--; y--; }
    steps.push(x === px ? '+' : '-');
    x = px; y = py;
  }
  while (x > 0 && y > 0) { steps.push('='); x--; y--; }
  steps.reverse();
  let ia = a0, ib = b0;
  for (const st of steps) {
    if (st === '=') { push({eq: true, a: ia, b: ib, n: 1}); ia++; ib++; }
    else if (st === '-') { push({eq: false, aFrom: ia, aTo: ia + 1, bFrom: ib, bTo: ib}); ia++; }
    else { push({eq: false, aFrom: ia, aTo: ia, bFrom: ib, bTo: ib + 1}); ib++; }
  }
}

const TOK = /[\p{L}\p{N}_]+|\s+|[^\p{L}\p{N}_\s]/gu;
export function diffWords(x, y) {
  const ta = x.match(TOK) || [], tb = y.match(TOK) || [];
  const out = {a: [], b: []};
  if (ta.length * tb.length > 160000) return {a: [[0, x.length]], b: [[0, y.length]]};
  const pa = [0], pb = [0];
  for (const t of ta) pa.push(pa[pa.length - 1] + t.length);
  for (const t of tb) pb.push(pb[pb.length - 1] + t.length);
  const ops = diffLines(ta, tb);
  const add = (list, s, e) => { if (e <= s) return; const l = list[list.length - 1]; if (l && l[1] === s) l[1] = e; else list.push([s, e]); };
  for (const o of ops) if (!o.eq) { add(out.a, pa[o.aFrom], pa[o.aTo]); add(out.b, pb[o.bFrom], pb[o.bTo]); }
  return out;
}
