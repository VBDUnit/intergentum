// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* РАЗБОР TOML 1.0 С ПОЗИЦИЯМИ. Без зависимостей.

   Задача — понять файл и знать, где в тексте что лежит, чтобы форма правила только значение ключа, не трогая
   комментарии, разметку и порядок. Файл заново не собирается.

   parse(text) → { ok: true, items, data, lines } | { ok: false, error: { line, col, offset, code, params, message } }
     code — вид ошибки (control, extra, unclosed_string, bad_escape, bad_key, expected_key, expected_value, bad_date,
     bad_value, array_sep, table_sep, expected_eq, expected_table_close, expected_aot_close, duplicate, closed_table,
     not_table); message — то же (для отладки)
     items — утверждения по порядку:
       { type: 'table', path, array, from, to, line }                     — заголовок [a.b] / [[a.b]] (from/to — строка)
       { type: 'kv', key, path, from, to, line, keyFrom, keyTo, value }    — ключ = значение (from/to — от ключа до
                                                                             конца значения; path — полный путь)
       { type: 'comment', text, from, to, line, own }                      — комментарий (own — целой строкой, иначе в хвосте)
       { type: 'blank', from, to, line }                                   — пустая строка
     value: { kind, value, from, to, raw, items?, entries? }
       kind: 'string' | 'integer' | 'float' | 'bool' | 'datetime' | 'array' | 'table' (таблица в строку)
       items — элементы массива; entries — [{ key, keyFrom, keyTo, value }] таблицы в строку
     data — значения как у tomllib: объекты, массивы, массивы таблиц; datetime — строкой.
   line — номер строки с 1; offset — символ в тексте. */

const WS = (c) => c === ' ' || c === '\t';
const BARE = /[A-Za-z0-9_-]/;
const ESC = { b: '\b', t: '\t', n: '\n', f: '\f', r: '\r', '"': '"', '\\': '\\' };   // TOML 1.0, как tomllib ядра
const RE_DT = /^(\d{4}-\d{2}-\d{2}([Tt ]\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-]\d{2}:\d{2})?)?|\d{2}:\d{2}:\d{2}(\.\d+)?)$/;
const RE_DEC = /^[+-]?(0|[1-9](_?\d)*)$/;
const RE_HEX = /^0x[0-9a-fA-F](_?[0-9a-fA-F])*$/, RE_OCT = /^0o[0-7](_?[0-7])*$/, RE_BIN = /^0b[01](_?[01])*$/;
const RE_FLOAT = /^[+-]?(0|[1-9](_?\d)*)((\.\d(_?\d)*)([eE][+-]?\d(_?\d)*)?|[eE][+-]?\d(_?\d)*)$/;
const RE_SPECIAL = /^[+-]?(inf|nan)$/;

// дата и время в своих пределах: месяц, день месяца (с високосным), часы, минуты, секунды, смещение
function dateOk(w) {
  const d = /^(\d{4})-(\d{2})-(\d{2})/.exec(w);
  if (d) {
    const y = +d[1], m = +d[2], day = +d[3];
    if (m < 1 || m > 12 || day < 1) return false;
    const leap = (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0;
    const dim = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1];
    if (day > dim) return false;
  }
  const t = /(\d{2}):(\d{2}):(\d{2})/.exec(d ? w.slice(10) : w);
  if (t && (+t[1] > 23 || +t[2] > 59 || +t[3] > 60)) return false;
  const o = /[+-](\d{2}):(\d{2})$/.exec(w.slice(d ? 10 : 0));
  if (o && t && (+o[1] > 23 || +o[2] > 59)) return false;
  return true;
}

// Ошибка — кодом (текст на языке интерфейса — у вида: settingsForm.toml.<код>), с параметрами.
class TomlError extends Error {
  constructor(code, offset, params) { super(code); this.code = code; this.offset = offset; this.params = params || null; }
}

// Метки на объектах data: как определена таблица (для запрета повторов). WeakMap — не мешает значениям.
const DEF = new WeakMap();   // obj → 'header' | 'implicit' | 'inline' | 'dotted' | 'array-item'

export function parse(text) {
  const src = String(text);
  const n = src.length;
  let i = 0;
  const items = [];
  const data = {};
  DEF.set(data, 'root');
  let cur = data, curPath = [];
  const lineStarts = [0];
  for (let k = 0; k < n; k++) if (src.charCodeAt(k) === 10) lineStarts.push(k + 1);
  const lineOf = (off) => { let lo = 0, hi = lineStarts.length - 1; while (lo < hi) { const m = (lo + hi + 1) >> 1; if (lineStarts[m] <= off) lo = m; else hi = m - 1; } return lo + 1; };
  const fail = (code, at = i, params) => { throw new TomlError(code, at, params); };

  const skipWs = () => { while (i < n && WS(src[i])) i++; };
  const atEol = () => i >= n || src[i] === '\n' || (src[i] === '\r' && src[i + 1] === '\n');
  const eatEol = () => { if (src[i] === '\r') i++; if (src[i] === '\n') i++; };
  function comment() {
    if (src[i] !== '#') return null;
    const from = i;
    while (i < n && src[i] !== '\n' && !(src[i] === '\r' && src[i + 1] === '\n')) {
      const c = src.charCodeAt(i);
      if ((c < 0x20 && c !== 9) || c === 0x7f) fail('control');
      i++;
    }
    return { type: 'comment', text: src.slice(from, i), from, to: i, line: lineOf(from) };
  }
  // конец утверждения: пробелы, комментарий, конец строки
  function endLine() {
    skipWs();
    const c = comment();
    if (c) items.push(c);
    if (!atEol()) fail('extra');
    eatEol();
  }
  // пропуск пробелов, переводов строк и комментариев (внутри массивов)
  function skipWsNl() {
    for (;;) {
      skipWs();
      if (src[i] === '#') { comment(); continue; }
      if (src[i] === '\n' || (src[i] === '\r' && src[i + 1] === '\n')) { eatEol(); continue; }
      return;
    }
  }

  // --- строки ---
  function basicString() {
    i++;                                        // "
    let out = '';
    for (;;) {
      if (i >= n || src[i] === '\n' || src[i] === '\r') fail('unclosed_string');
      const c = src[i];
      if (c === '"') { i++; return out; }
      if (c === '\\') { out += escape(); continue; }
      const code = src.charCodeAt(i);
      if ((code < 0x20 && code !== 9) || code === 0x7f) fail('control');
      out += c; i++;
    }
  }
  function escape() {
    i++;                                        // \
    const c = src[i];
    if (c in ESC) { i++; return ESC[c]; }
    if (c === 'u' || c === 'U') {
      const len = c === 'u' ? 4 : 8;
      const hex = src.slice(i + 1, i + 1 + len);
      if (!/^[0-9a-fA-F]+$/.test(hex) || hex.length !== len) fail('bad_escape');
      const cp = parseInt(hex, 16);
      if (cp > 0x10ffff || (cp >= 0xd800 && cp <= 0xdfff)) fail('bad_escape');
      i += 1 + len;
      return String.fromCodePoint(cp);
    }
    fail('bad_escape');
  }
  function mlBasicString() {
    i += 3;
    if (src[i] === '\n') i++; else if (src[i] === '\r' && src[i + 1] === '\n') i += 2;
    let out = '';
    for (;;) {
      if (i >= n) fail('unclosed_string');
      if (src.startsWith('"""', i)) {
        let q = 3; while (src[i + q] === '"' && q < 5) q++;
        out += '"'.repeat(q - 3); i += q; return out;
      }
      const c = src[i];
      if (c === '\\') {
        // \ в конце строки — съесть перевод строки и пробелы
        let j = i + 1; while (WS(src[j])) j++;
        if (src[j] === '\n' || (src[j] === '\r' && src[j + 1] === '\n')) {
          i = j;
          while (i < n && (WS(src[i]) || src[i] === '\n' || src[i] === '\r')) i++;
          continue;
        }
        out += escape(); continue;
      }
      if (c === '\r' && src[i + 1] === '\n') { out += '\n'; i += 2; continue; }
      const code = src.charCodeAt(i);
      if ((code < 0x20 && code !== 9 && code !== 10) || code === 0x7f) fail('control');
      out += c; i++;
    }
  }
  function literalString() {
    i++;
    const from = i;
    while (i < n && src[i] !== "'") {
      if (src[i] === '\n' || src[i] === '\r') fail('unclosed_string');
      const code = src.charCodeAt(i);
      if ((code < 0x20 && code !== 9) || code === 0x7f) fail('control');
      i++;
    }
    if (i >= n) fail('unclosed_string');
    const s = src.slice(from, i); i++; return s;
  }
  function mlLiteralString() {
    i += 3;
    if (src[i] === '\n') i++; else if (src[i] === '\r' && src[i + 1] === '\n') i += 2;
    const from = i;
    for (;;) {
      if (i >= n) fail('unclosed_string');
      if (src.startsWith("'''", i)) {
        let q = 3; while (src[i + q] === "'" && q < 5) q++;
        const s = src.slice(from, i) + "'".repeat(q - 3); i += q;
        return s.replace(/\r\n/g, '\n');
      }
      const code = src.charCodeAt(i);
      if (code === 13 && src[i + 1] !== '\n') fail('control');
      if ((code < 0x20 && code !== 9 && code !== 10 && code !== 13) || code === 0x7f) fail('control');
      i++;
    }
  }

  // --- ключи ---
  function simpleKey() {
    const from = i;
    if (src[i] === '"') { if (src.startsWith('"""', i)) fail('bad_key'); return { name: basicString(), from, to: i }; }
    if (src[i] === "'") { if (src.startsWith("'''", i)) fail('bad_key'); return { name: literalString(), from, to: i }; }
    while (i < n && BARE.test(src[i])) i++;
    if (i === from) fail('expected_key');
    return { name: src.slice(from, i), from, to: i };
  }
  function key() {
    const parts = [simpleKey()];
    for (;;) {
      const save = i;
      skipWs();
      if (src[i] !== '.') { i = save; break; }
      i++; skipWs();
      parts.push(simpleKey());
    }
    return { names: parts.map((p) => p.name), from: parts[0].from, to: parts[parts.length - 1].to };
  }

  // --- значения ---
  function value() {
    const from = i;
    const c = src[i];
    if (c === '"') {
      const v = src.startsWith('"""', i) ? mlBasicString() : basicString();
      return { kind: 'string', value: v, from, to: i, raw: src.slice(from, i) };
    }
    if (c === "'") {
      const v = src.startsWith("'''", i) ? mlLiteralString() : literalString();
      return { kind: 'string', value: v, from, to: i, raw: src.slice(from, i) };
    }
    if (c === '[') return array();
    if (c === '{') return inlineTable();
    // голое слово: число, булево, дата
    let j = i;
    while (j < n && /[A-Za-z0-9_+\-.:]/.test(src[j])) j++;
    // дата и время через пробел
    if (/^\d{4}-\d{2}-\d{2}$/.test(src.slice(i, j)) && src[j] === ' ' && /^\d{2}:\d{2}/.test(src.slice(j + 1, j + 6))) {
      j++; while (j < n && /[0-9:.+\-Zz]/.test(src[j])) j++;
    }
    const w = src.slice(i, j);
    if (!w) fail('expected_value');
    i = j;
    const raw = w;
    if (w === 'true' || w === 'false') return { kind: 'bool', value: w === 'true', from, to: i, raw };
    if (RE_DT.test(w)) { if (!dateOk(w)) { i = from; fail('bad_date', i, { value: w }); } return { kind: 'datetime', value: w, from, to: i, raw }; }
    if (RE_DEC.test(w)) return { kind: 'integer', value: Number(w.replace(/_/g, '')), from, to: i, raw };
    if (RE_HEX.test(w)) return { kind: 'integer', value: parseInt(w.slice(2).replace(/_/g, ''), 16), from, to: i, raw };
    if (RE_OCT.test(w)) return { kind: 'integer', value: parseInt(w.slice(2).replace(/_/g, ''), 8), from, to: i, raw };
    if (RE_BIN.test(w)) return { kind: 'integer', value: parseInt(w.slice(2).replace(/_/g, ''), 2), from, to: i, raw };
    if (RE_FLOAT.test(w)) return { kind: 'float', value: Number(w.replace(/_/g, '')), from, to: i, raw };
    if (RE_SPECIAL.test(w)) return { kind: 'float', value: w.endsWith('nan') ? NaN : (w[0] === '-' ? -Infinity : Infinity), from, to: i, raw };
    i = from;
    fail('bad_value', i, { value: w });
  }
  function array() {
    const from = i;
    i++;
    const list = [];
    for (;;) {
      skipWsNl();
      if (src[i] === ']') { i++; break; }
      list.push(value());
      skipWsNl();
      if (src[i] === ',') { i++; continue; }
      if (src[i] === ']') { i++; break; }
      fail('array_sep');
    }
    return { kind: 'array', value: list.map(plain), items: list, from, to: i, raw: src.slice(from, i) };
  }
  function inlineTable() {
    const from = i;
    i++;
    const obj = {};
    DEF.set(obj, 'inline');
    const entries = [];
    skipWs();
    if (src[i] === '}') { i++; return { kind: 'table', value: obj, entries, from, to: i, raw: src.slice(from, i) }; }
    for (;;) {
      skipWs();
      const k = key();
      skipWs();
      if (src[i] !== '=') fail('expected_eq');
      i++; skipWs();
      const v = value();
      assign(obj, k.names, plain(v), k.from, 'inline-dotted');
      entries.push({ key: k.names, keyFrom: k.from, keyTo: k.to, value: v });
      skipWs();
      if (src[i] === ',') { i++; continue; }
      if (src[i] === '}') { i++; break; }
      fail('table_sep');
    }
    return { kind: 'table', value: obj, entries, from, to: i, raw: src.slice(from, i) };
  }
  const plain = (v) => v.value;

  // --- семантика: присвоение и таблицы ---
  function assign(base, names, val, at, how = 'dotted') {
    let o = base;
    for (let k = 0; k < names.length - 1; k++) {
      const nm = names[k];
      if (!(nm in o)) { const t = {}; DEF.set(t, how); o[nm] = t; o = t; continue; }
      const nx = o[nm];
      if (!nx || typeof nx !== 'object' || Array.isArray(nx)) fail('duplicate', at, { name: names.slice(0, k + 1).join('.') });
      const d = DEF.get(nx);
      if (d === 'inline') fail('closed_table', at, { name: nm });
      if (d === 'header' && how === 'dotted') fail('closed_table', at, { name: nm });
      if (Array.isArray(nx)) fail('not_table', at, { name: names.slice(0, k + 1).join('.') });
      o = nx;
    }
    const last = names[names.length - 1];
    if (last in o) fail('duplicate', at, { name: names.join('.') });
    o[last] = val;
  }
  function openTable(names, isArray, at) {
    let o = data;
    for (let k = 0; k < names.length; k++) {
      const nm = names[k];
      const lastPart = k === names.length - 1;
      if (lastPart && isArray) {
        if (!(nm in o)) { const arr = []; DEF.set(arr, 'aot'); o[nm] = arr; }
        const arr = o[nm];
        if (!Array.isArray(arr) || DEF.get(arr) !== 'aot') fail('duplicate', at, { name: names.join('.') });
        const t = {}; DEF.set(t, 'header'); arr.push(t); return t;
      }
      if (!(nm in o)) { const t = {}; DEF.set(t, lastPart ? 'header' : 'implicit'); o[nm] = t; o = t; continue; }
      let nx = o[nm];
      if (Array.isArray(nx)) {
        if (DEF.get(nx) !== 'aot') fail('not_table', at, { name: names.slice(0, k + 1).join('.') });
        nx = nx[nx.length - 1];
      } else if (!nx || typeof nx !== 'object') fail('duplicate', at, { name: names.slice(0, k + 1).join('.') });
      const d = DEF.get(nx);
      if (d === 'inline') fail('closed_table', at, { name: nm });
      if (lastPart) {
        if (d === 'header' || d === 'dotted') fail('duplicate', at, { name: names.join('.') });
        DEF.set(nx, 'header');
      }
      o = nx;
    }
    return o;
  }

  try {
    if (src.charCodeAt(0) === 0xfeff) i = 1;
    while (i < n) {
      const lineFrom = i;
      skipWs();
      if (atEol()) {
        if (i >= n && i === lineFrom) break;
        items.push({ type: 'blank', from: lineFrom, to: i, line: lineOf(lineFrom) });
        eatEol(); continue;
      }
      if (src[i] === '#') { items.push({ ...comment(), own: true }); eatEol(); continue; }
      if (src[i] === '[') {
        const from = i;
        const isArray = src[i + 1] === '[';
        i += isArray ? 2 : 1;
        skipWs();
        const k = key();
        skipWs();
        if (isArray ? !src.startsWith(']]', i) : src[i] !== ']') fail(isArray ? 'expected_aot_close' : 'expected_table_close');
        i += isArray ? 2 : 1;
        cur = openTable(k.names, isArray, from);
        curPath = k.names;
        items.push({ type: 'table', path: k.names, array: isArray, from, to: i, line: lineOf(from) });
        endLine(); continue;
      }
      const k = key();
      skipWs();
      if (src[i] !== '=') fail('expected_eq');
      i++; skipWs();
      if (atEol()) fail('expected_value');
      const v = value();
      assign(cur, k.names, plain(v), k.from);
      items.push({ type: 'kv', key: k.names, path: [...curPath, ...k.names], from: k.from, to: v.to, line: lineOf(k.from), keyFrom: k.from, keyTo: k.to, value: v, table: curPath });
      endLine();
    }
  } catch (e) {
    if (!(e instanceof TomlError)) throw e;
    const off = Math.min(e.offset, n);
    const line = lineOf(off);
    return { ok: false, error: { line, col: off - lineStarts[line - 1] + 1, offset: off, code: e.code, params: e.params, message: e.code } };
  }
  return { ok: true, items, data, lines: lineStarts };
}
