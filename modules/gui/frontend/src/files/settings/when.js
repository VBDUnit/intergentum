// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* УСЛОВИЕ ПОКАЗА ПОЛЯ — разметка when: «показывать, только если другой ключ такой».

   Выражение простое: ключи того же файла (путь через точки), значения TOML (строки, числа, true / false, массивы),
   операции == != in, and / or / not, скобки. Пример: engines.enabled == true and mode in ["fast", "auto"].

   evalWhen(expr, data) → boolean; data — значения файла (как у tomllib). Плохое выражение — исключение. */

import { parse } from './toml-cst.js';
import { deepEqual } from '../../../vendor/controls/l1/value.js';

function tokens(s) {
  const out = [];
  let i = 0;
  while (i < s.length) {
    const c = s[i];
    if (/\s/.test(c)) { i++; continue; }
    if (c === '(' || c === ')') { out.push({ op: c }); i++; continue; }
    if (s.startsWith('==', i) || s.startsWith('!=', i)) { out.push({ op: s.slice(i, i + 2) }); i += 2; continue; }
    if (c === '"' || c === "'" || c === '[' || c === '{' || /[-+\d]/.test(c)) {
      // значение TOML: отрезаем самое длинное, что разбирается как значение
      let best = null;
      for (let j = s.length; j > i; j--) {
        const frag = s.slice(i, j);
        const r = parse('v = ' + frag);
        if (r.ok) { best = { val: r.data.v, len: j - i }; break; }
      }
      if (!best) throw new Error('bad value at ' + i);
      out.push({ val: best.val }); i += best.len; continue;
    }
    const m = /^(?:\.\/)?[A-Za-z_][A-Za-z0-9_.-]*/.exec(s.slice(i));
    if (!m) throw new Error('bad token at ' + i);
    const w = m[0];
    if (w === 'and' || w === 'or' || w === 'not' || w === 'in') out.push({ op: w });
    else if (w === 'true' || w === 'false') out.push({ val: w === 'true' });
    else out.push({ key: w });
    i += w.length;
  }
  return out;
}

const get = (data, path) => path.split('.').reduce((o, k) => (o && typeof o === 'object' ? o[k] : undefined), data);
const eq = deepEqual;

export function evalWhen(expr, data, scope) {
  const ts = tokens(expr);
  let p = 0;
  const peek = () => ts[p];
  const take = (op) => { if (ts[p] && ts[p].op === op) { p++; return true; } return false; };
  function primary() {
    if (take('(')) { const v = or(); if (!take(')')) throw new Error('missing )'); return v; }
    if (take('not')) return !primary();
    const t = ts[p++];
    if (!t) throw new Error('unexpected end');
    if ('val' in t) return t.val;
    if (t.key) return t.key.startsWith('./') ? get(scope, t.key.slice(2)) : get(data, t.key);
    throw new Error('unexpected ' + t.op);
  }
  function cmp() {
    const a = primary();
    const t = peek();
    if (t && t.op === '==') { p++; return eq(a, primary()); }
    if (t && t.op === '!=') { p++; return !eq(a, primary()); }
    if (t && t.op === 'in') { p++; const b = primary(); return Array.isArray(b) && b.some((x) => eq(x, a)); }
    return a;
  }
  function and() { let v = cmp(); while (take('and')) { const r = cmp(); v = !!v && !!r; } return v; }
  function or() { let v = and(); while (take('or')) { const r = and(); v = !!v || !!r; } return v; }
  const v = or();
  if (p !== ts.length) throw new Error('extra tokens');
  return !!v;
}
