// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Читатель 078: байты блока → значения. Порт kernel/serialization/reader.py, те же проверки в том же порядке:
// магии, версия, флаги, длина, свёртка, конечная магия — до расжатия и до разбора тела. Любая несходимость —
// ошибка с позицией (Error с полями code и pos), не тихий пропуск.
//
// Представление значений в JS (без классов; обычные данные, которые можно отдать через postMessage):
//   None → null; bool → boolean; строка → string (интернированные — один и тот же объект строки);
//   целое → number, если безопасно (|v| ≤ 2^53−1), иначе BigInt; float → number;
//   bytes → Uint8Array (вид на исходный буфер, без копии); tuple и list → Array (различие для фронтенда неважно);
//   редкие типы — объекты с полем t (идентификатор типа):
//     record   {t: T.RECORD,   label, fields: Array}
//     datetime {t: T.DATETIME, us (мкс от эпохи, number|BigInt), aware: boolean}
//     timespan {t: T.TIMESPAN, us}
//     decimal  {t: T.DECIMAL,  text}
//     fraction {t: T.FRACTION, num: BigInt, den: BigInt}
//     set      {t: T.SET,      items: Array}
//     dict     {t: T.DICT,     keys: Array, values: Array}   (порядок — как на проводе)

import {
  START_MAGIC, EMPTY_MAGIC, END_MAGIC, VERSION, FLAG_COMPRESSED, RESERVED_FLAGS, HEAD_BYTES, TAIL_BYTES,
  T, MAX_DEPTH, MAX_VINT_BYTES, MAX_BLOCK_BYTES,
} from './format.js';

const UTF8 = new TextDecoder('utf-8', { fatal: true });

// Пометка «это список, а не кортеж» на массиве (для писателя: точный обратный путь). Только у списков — они редки.
export const LIST = Symbol('078.list');
const SAFE = Number.MAX_SAFE_INTEGER;

export function codecError(code, pos, detail) {
  const e = new Error(`078 @${pos}: ${detail}`);
  e.code = code;
  e.pos = pos;
  return e;
}

function same(u8, at, magic) {
  for (let i = 0; i < magic.length; i++) if (u8[at + i] !== magic[i]) return false;
  return true;
}

// vint: группы по 7 бит, младшие первыми, не длиннее MAX_VINT_BYTES. Возвращает число; позиция — в st.pos.
// Значение больше 2^53−1 для служебного числа (длина, счётчик, метка, номер строки) бессмысленно — ошибка.
function vintAt(u8, st, limit) {
  const start = st.pos;
  let value = 0, mul = 1, p = start;
  for (;;) {
    if (p >= limit) throw codecError('truncated', st.base + start, 'обрыв внутри служебного varint');
    const b = u8[p++];
    value += (b & 0x7f) * mul;
    if (!(b & 0x80)) break;
    mul *= 128;
    if (p - start >= MAX_VINT_BYTES) throw codecError('vint', st.base + start, `служебный varint длиннее ${MAX_VINT_BYTES} байт`);
  }
  if (value > SAFE) throw codecError('vint', st.base + start, 'служебный varint больше 2^53−1');
  st.pos = p;
  return value;
}

// Свёртка тела «как едет»: XOR 8-байтовых слов LE, хвост дополнен нулями. Считаем двумя половинами по 32 бита.
export function foldChecksum(u8, from, to) {
  const dv = new DataView(u8.buffer, u8.byteOffset, u8.byteLength);
  let lo = 0, hi = 0, p = from;
  const whole = from + ((to - from) & ~7);
  for (; p < whole; p += 8) { lo ^= dv.getUint32(p, true); hi ^= dv.getUint32(p + 4, true); }
  if (p < to) {
    const tail = new Uint8Array(8);
    tail.set(u8.subarray(p, to));
    const tv = new DataView(tail.buffer);
    lo ^= tv.getUint32(0, true); hi ^= tv.getUint32(4, true);
  }
  return [lo >>> 0, hi >>> 0];
}

// Конверт блока с позиции offset. Ничего не разбирает внутри тела.
// → {empty: true, end} | {empty: false, compressed, body: Uint8Array (вид), bodyStart, end}
export function openBlock(u8, offset = 0, maxBlockBytes = MAX_BLOCK_BYTES) {
  const total = u8.length;
  if (offset < 0 || offset > total) throw codecError('range', offset, `позиция вне данных длиной ${total}`);
  if (total - offset < 4) throw codecError('truncated', offset, 'обрыв: стартовая магия — 4 байта');
  if (same(u8, offset, EMPTY_MAGIC)) return { empty: true, end: offset + 4 };
  if (!same(u8, offset, START_MAGIC)) throw codecError('magic', offset, 'на месте стартовой магии чужие байты');
  if (total - offset < HEAD_BYTES + 1) throw codecError('truncated', offset, 'обрыв заголовка блока');
  const dv = new DataView(u8.buffer, u8.byteOffset, u8.byteLength);
  const version = dv.getUint32(offset + 4, true);
  if (version !== VERSION) throw codecError('version', offset + 4, `версия формата ${version}, ожидается ${VERSION}`);
  const flags = dv.getUint16(offset + 8, true);
  if (flags & RESERVED_FLAGS) throw codecError('flags', offset + 8, `резервные флаги 0x${flags.toString(16)} обязаны быть нулём`);
  const st = { pos: offset + HEAD_BYTES, base: 0 };
  const length = vintAt(u8, st, total);
  if (length > maxBlockBytes) throw codecError('size', offset + HEAD_BYTES, `тело ${length} байт больше предела ${maxBlockBytes}`);
  const bodyStart = st.pos, bodyEnd = bodyStart + length;
  if (bodyEnd + TAIL_BYTES > total) throw codecError('truncated', bodyStart, `обрыв: блок обещает тело ${length} байт и хвост ${TAIL_BYTES}`);
  const [lo, hi] = foldChecksum(u8, bodyStart, bodyEnd);
  if (dv.getUint32(bodyEnd, true) !== lo || dv.getUint32(bodyEnd + 4, true) !== hi)
    throw codecError('checksum', bodyEnd, 'свёртка тела не сошлась');
  if (!same(u8, bodyEnd + 8, END_MAGIC)) throw codecError('checksum', bodyEnd + 8, 'конечная магия не сошлась');
  return {
    empty: false,
    compressed: (flags & FLAG_COMPRESSED) !== 0,
    body: u8.subarray(bodyStart, bodyEnd),
    bodyStart,
    end: bodyEnd + TAIL_BYTES,
  };
}

// Расжатие тела (zlib, как zlib.compressobj() ядра). Асинхронно — так устроен DecompressionStream.
// Потолок размера проверяется по ходу, чтобы «бомба» не съела память.
export async function inflate(body, maxBlockBytes = MAX_BLOCK_BYTES) {
  const stream = new Blob([body]).stream().pipeThrough(new DecompressionStream('deflate'));
  const reader = stream.getReader();
  const parts = [];
  let size = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.length;
      if (size > maxBlockBytes) {
        reader.cancel();
        throw codecError('size', 0, `расжатое тело больше предела ${maxBlockBytes} байт`);
      }
      parts.push(value);
    }
  } catch (e) {
    if (e.code) throw e;
    throw codecError('inflate', 0, `сжатое тело не расжимается: ${e.message}`);
  }
  if (parts.length === 1) return parts[0];
  const out = new Uint8Array(size);
  let at = 0;
  for (const part of parts) { out.set(part, at); at += part.length; }
  return out;
}

// --- разбор тела -------------------------------------------------------------------------------------------------
// Состояние разбора — обычный объект; функции ниже — без замыканий, чтобы движок их хорошо оптимизировал.

export function take(st, count) {
  const start = st.pos, end = start + count;
  if (end > st.end) throw codecError('truncated', st.base + start, `тело обещает ${count} байт, до конца тела ${st.end - start}`);
  st.pos = end;
  return start;
}

export function vint(st) {
  return vintAt(st.u8, st, st.end);
}

// Короткие ASCII-строки (идентификаторы, имена) — без TextDecoder: вызов декодера дороже самой строки.
function decodeString(u8, from, to) {
  if (to - from <= 32) {
    let s = '';
    for (let i = from; i < to; i++) {
      const c = u8[i];
      if (c >= 0x80) return UTF8.decode(u8.subarray(from, to));
      s += String.fromCharCode(c);
    }
    return s;
  }
  return UTF8.decode(u8.subarray(from, to));
}

// Таблица интернирования — позиции строк в теле (sOff/sLen), JS-строка декодируется лениво (sStr).
// Так курсор может скопировать байты текста в арену модели, не создавая строку вовсе (6.4 архитектуры).
// Строка, прочитанная универсально, проверяется на UTF-8 сразу; байты, скопированные курсором, — нет
// (их пишет ядро из str; при показе декодер заменяет битое символом замены).
//
// stringSpan: прочитать строку (0x0010/0x0011) и вернуть её номер в таблице; позиция байтов — st.sOff[n].
export function stringSpan(st, typeId, at) {
  if (typeId === T.STRING) {
    const length = vintAt(st.u8, st, st.end);
    const from = take(st, length);
    st.sOff.push(from); st.sLen.push(length); st.sStr.push(undefined);
    return st.sOff.length - 1;
  }
  if (typeId === T.STRING_REF) {
    const n = vintAt(st.u8, st, st.end);
    if (n >= st.sOff.length) throw codecError('string-ref', st.base + at, `ссылка на строку №${n}, встречено строк ${st.sOff.length}`);
    return n;
  }
  throw codecError('type', st.base + at, `ожидалась строка, встречен id 0x${typeId.toString(16)}`);
}

export function stringAt(st, n) {
  let text = st.sStr[n];
  if (text === undefined) {
    const from = st.sOff[n];
    try { text = decodeString(st.u8, from, from + st.sLen[n]); }
    catch { throw codecError('utf8', st.base + from, 'строка не UTF-8'); }
    st.sStr[n] = text;
  }
  return text;
}

function readString(st, typeId, at) {
  return stringAt(st, stringSpan(st, typeId, at));
}

function readBigIntBody(st) {
  const signAt = take(st, 1);
  const sign = st.u8[signAt];
  if (sign > 1) throw codecError('bigint', st.base + signAt, `байт знака big-int ${sign}: допустимы 0 и 1`);
  const length = vintAt(st.u8, st, st.end);
  const from = take(st, length);
  let m = 0n;
  for (let i = from + length - 1; i >= from; i--) m = (m << 8n) | BigInt(st.u8[i]);
  return sign ? -m : m;
}

function narrow(big) {
  return big >= -9007199254740991n && big <= 9007199254740991n ? Number(big) : big;
}

function enter(st, at) {
  if (st.depth >= st.maxDepth) throw codecError('depth', st.base + at, `вложенность глубже предела ${st.maxDepth}`);
  st.depth++;
}

function readItems(st, at, asKey) {
  enter(st, at);
  const count = vintAt(st.u8, st, st.end);
  // Счётчик не может превышать оставшиеся байты: каждое значение занимает минимум 2 байта id.
  if (count * 2 > st.end - st.pos) throw codecError('truncated', st.base + at, `коллекция обещает ${count} значений`);
  const items = new Array(count);
  for (let i = 0; i < count; i++) items[i] = readValue(st, asKey);
  st.depth--;
  return items;
}

export function readValue(st, asKey = false) {
  const at = take(st, 2);
  const u8 = st.u8, dv = st.dv;
  const typeId = u8[at] | (u8[at + 1] << 8);
  let p;
  switch (typeId) {
    case T.NONE: return null;
    case T.FALSE: return false;
    case T.TRUE: return true;
    case T.U8: p = take(st, 1); return u8[p];
    case T.U16: p = take(st, 2); return dv.getUint16(p, true);
    case T.U32: p = take(st, 4); return dv.getUint32(p, true);
    case T.U64: p = take(st, 8); return narrow(dv.getBigUint64(p, true));
    case T.I8: p = take(st, 1); return dv.getInt8(p);
    case T.I16: p = take(st, 2); return dv.getInt16(p, true);
    case T.I32: p = take(st, 4); return dv.getInt32(p, true);
    case T.I64: p = take(st, 8); return narrow(dv.getBigInt64(p, true));
    case T.F32: p = take(st, 4); return dv.getFloat32(p, true);
    case T.F64: p = take(st, 8); return dv.getFloat64(p, true);
    case T.BIG_INT: return narrow(readBigIntBody(st));
    case T.STRING:
    case T.STRING_REF: return readString(st, typeId, at);
    case T.BYTES: {
      const length = vintAt(u8, st, st.end);
      p = take(st, length);
      return u8.subarray(p, p + length);
    }
    case T.DATETIME: {
      p = take(st, 9);
      const aware = u8[p + 8];
      if (aware > 1) throw codecError('datetime', st.base + p + 8, `флаг aware ${aware}: допустимы 0 и 1`);
      return { t: T.DATETIME, us: narrow(dv.getBigInt64(p, true)), aware: aware === 1 };
    }
    case T.TIMESPAN: p = take(st, 8); return { t: T.TIMESPAN, us: narrow(dv.getBigInt64(p, true)) };
    case T.DECIMAL: {
      const sAt = take(st, 2);
      // Текст не проверяется на «десятичность»: фронтенд с ним не считает, только показывает.
      return { t: T.DECIMAL, text: readString(st, u8[sAt] | (u8[sAt + 1] << 8), sAt) };
    }
    case T.FRACTION: {
      const num = readBigIntBody(st), den = readBigIntBody(st);
      if (den === 0n) throw codecError('fraction', st.base + at, 'знаменатель дроби равен нулю');
      return { t: T.FRACTION, num, den };
    }
    case T.TUPLE: return readItems(st, at, asKey);
    case T.LIST:
      if (asKey) throw codecError('key', st.base + at, 'список в роли ключа словаря');
      { const items = readItems(st, at, false); items[LIST] = true; return items; }
    case T.SET: return { t: T.SET, items: readItems(st, at, true) };
    case T.DICT: {
      if (asKey) throw codecError('key', st.base + at, 'словарь в роли ключа словаря');
      enter(st, at);
      const count = vintAt(u8, st, st.end);
      if (count * 4 > st.end - st.pos) throw codecError('truncated', st.base + at, `словарь обещает ${count} пар`);
      const keys = new Array(count), values = new Array(count);
      for (let i = 0; i < count; i++) { keys[i] = readValue(st, true); values[i] = readValue(st, false); }
      st.depth--;
      return { t: T.DICT, keys, values };
    }
    case T.RECORD: {
      if (asKey) throw codecError('key', st.base + at, 'запись в роли ключа словаря');
      enter(st, at);
      const label = vintAt(u8, st, st.end);
      const count = vintAt(u8, st, st.end);
      if (count * 2 > st.end - st.pos) throw codecError('truncated', st.base + at, `запись обещает ${count} полей`);
      const fields = new Array(count);
      for (let i = 0; i < count; i++) fields[i] = readValue(st, false);
      st.depth--;
      return { t: T.RECORD, label, fields };
    }
    default:
      throw codecError('unknown-type', st.base + at, `незнакомый id типа 0x${typeId.toString(16).padStart(4, '0')}`);
  }
}

// Тело (уже расжатое) → массив значений верхнего уровня. base — смещение тела в исходных байтах (для позиций
// в ошибках; у расжатого тела позиции внутренние, base = 0).
export function bodyState(body, base = 0, maxDepth = MAX_DEPTH) {
  return {
    u8: body,
    dv: new DataView(body.buffer, body.byteOffset, body.byteLength),
    pos: 0, end: body.length, base, sOff: [], sLen: [], sStr: [], depth: 0, maxDepth,
  };
}

export function readBody(body, base = 0, maxDepth = MAX_DEPTH) {
  const st = bodyState(body, base, maxDepth);
  const values = [];
  while (st.pos < st.end) values.push(readValue(st, false));
  return values;
}

// Блок целиком: конверт → (расжатие) → значения. → {values, end, compressed}
export async function decodeBlock(u8, offset = 0, opts = {}) {
  const maxBlock = opts.maxBlockBytes ?? MAX_BLOCK_BYTES;
  const env = openBlock(u8, offset, maxBlock);
  if (env.empty) return { values: [], end: env.end, compressed: false, empty: true };
  if (!env.compressed) return { values: readBody(env.body, env.bodyStart, opts.maxDepth), end: env.end, compressed: false, empty: false };
  const plain = await inflate(env.body, maxBlock);
  return { values: readBody(plain, 0, opts.maxDepth), end: env.end, compressed: true, empty: false };
}
