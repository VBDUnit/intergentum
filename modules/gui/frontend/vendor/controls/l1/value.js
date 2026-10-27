// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Простые значения (строки, числа, логические, null, массивы, обычные объекты, Uint8Array) без JSON: сравнение,
// ключ для кешей и дедупа, показ человеку, строковый литерал JS. JSON в системе — только для внешнего мира.

const plainObject = (v) => v !== null && typeof v === 'object' && !Array.isArray(v) && !(v instanceof Uint8Array);

// Глубокое равенство. Порядок ключей объекта не важен; NaN равен NaN.
export function deepEqual(a, b) {
  if (a === b) return true;
  if (typeof a === 'number' && typeof b === 'number') return Number.isNaN(a) && Number.isNaN(b);
  if (a === null || b === null || typeof a !== 'object' || typeof b !== 'object') return false;
  if (a instanceof Uint8Array || b instanceof Uint8Array) {
    if (!(a instanceof Uint8Array && b instanceof Uint8Array) || a.length !== b.length) return false;
    for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
    return true;
  }
  if (Array.isArray(a) !== Array.isArray(b)) return false;
  if (Array.isArray(a)) {
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i++) if (!deepEqual(a[i], b[i])) return false;
    return true;
  }
  const ka = Object.keys(a), kb = Object.keys(b);
  if (ka.length !== kb.length) return false;
  for (const k of ka) if (!Object.prototype.hasOwnProperty.call(b, k) || !deepEqual(a[k], b[k])) return false;
  return true;
}

// Ключ значения для кешей и дедупа: равные (deepEqual) значения дают одну строку, разные — разные. Ключи объекта —
// по алфавиту. Внутренняя форма, не формат обмена: наружу не уходит и не разбирается обратно.
export function valueKey(v) {
  if (v === undefined) return 'u';
  if (v === null) return 'n';
  switch (typeof v) {
    case 'string': return 's' + v.length + ':' + v;
    case 'number': return 'd' + String(v) + ';';
    case 'boolean': return v ? 't' : 'f';
    case 'bigint': return 'b' + v.toString() + ';';
    default: break;
  }
  if (v instanceof Uint8Array) return 'x' + v.length + ':' + Array.prototype.join.call(v, ',') + ';';
  if (Array.isArray(v)) return '[' + v.map(valueKey).join('') + ']';
  if (plainObject(v)) return '{' + Object.keys(v).sort().map((k) => valueKey(k) + valueKey(v[k])).join('') + '}';
  return 'o' + String(v) + ';';
}

// Короткий показ значения человеку (сообщения об ошибках, подписи): строки — в кавычках.
export function showValue(v) {
  if (typeof v === 'string') return '«' + v + '»';
  if (v === undefined) return 'undefined';
  if (v === null) return 'null';
  if (Array.isArray(v)) return '[' + v.map(showValue).join(', ') + ']';
  if (plainObject(v)) return '{' + Object.keys(v).map((k) => k + ': ' + showValue(v[k])).join(', ') + '}';
  return String(v);
}

// Строковый литерал JS для вставки в код скрипта страницы: кавычки, обратный слеш, переводы строк и '<' экранированы.
export function jsString(s) {
  let out = '"';
  for (const ch of String(s)) {
    const c = ch.codePointAt(0);
    if (ch === '"' || ch === '\\') out += '\\' + ch;
    else if (ch === '<' || ch === '>' || ch === '&' || c < 0x20 || c === 0x2028 || c === 0x2029) {
      out += '\\u' + c.toString(16).padStart(4, '0');
    } else out += ch;
  }
  return out + '"';
}
