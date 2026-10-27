// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Общие помощники тестов: JS-значение читателя → форма эталона dump.py.
import { T } from '../../modules/gui/frontend/src/stream/codec078/format.js';

const hex = (u8) => Array.from(u8, (b) => b.toString(16).padStart(2, '0')).join('');
const bigOrNum = (v) => (typeof v === 'bigint' ? v.toString() : String(v));

// JS-значение → форма эталона (см. dump.py).
export function norm(v) {
  if (v === null || typeof v === 'boolean' || typeof v === 'string') return v;
  if (typeof v === 'bigint') return { big: v.toString() };
  if (typeof v === 'number') return v;
  if (v instanceof Uint8Array) return { bytes: hex(v) };
  if (Array.isArray(v)) return v.map(norm);
  switch (v.t) {
    case T.RECORD: return { L: v.label, F: v.fields.map(norm) };
    case T.DATETIME: return { dt: bigOrNum(v.us), aware: v.aware };
    case T.TIMESPAN: return { ts: bigOrNum(v.us) };
    case T.DECIMAL: return { dec: v.text };
    case T.FRACTION: return { frac: [v.num.toString(), v.den.toString()] };
    case T.SET: return { set: v.items.map(norm).sort((a, b) => cmpJson(a, b)) };
    case T.DICT: return { map: v.keys.map((k, i) => [norm(k), norm(v.values[i])]) };
  }
  throw new Error('неизвестная форма значения');
}
// Python сортирует json.dumps(sort_keys=True); воспроизводим тот же ключ.
function pyJson(x) {
  if (x === null) return 'null';
  if (typeof x === 'boolean') return x ? 'true' : 'false';
  if (typeof x === 'number') return Number.isInteger(x) ? String(x) : JSON.stringify(x);
  if (typeof x === 'string') return JSON.stringify(x).replace(/[\u007f-￿]/g, (c) => '\\u' + c.charCodeAt(0).toString(16).padStart(4, '0'));
  if (Array.isArray(x)) return '[' + x.map(pyJson).join(', ') + ']';
  return '{' + Object.keys(x).sort().map((k) => JSON.stringify(k) + ': ' + pyJson(x[k])).join(', ') + '}';
}
const cmpJson = (a, b) => (pyJson(a) < pyJson(b) ? -1 : pyJson(a) > pyJson(b) ? 1 : 0);

