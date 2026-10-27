// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Писатель 078 (JS). Нужен макету потока: он порождает настоящие кадры байтами, и они идут через тот же
// читатель и применитель, что и живой поток. Порт kernel/serialization/writer.py для представления значений
// читателя (см. reader.js): Array → кортеж (список — если помечен LIST), number → минимальное целое или f64,
// BigInt → целое/big-int, объекты с полем t — редкие типы. Строки интернируются, как у ядра.

import { START_MAGIC, EMPTY_MAGIC, END_MAGIC, VERSION, FLAG_COMPRESSED, T, MAX_DEPTH } from './format.js';
import { foldChecksum, LIST } from './reader.js';

const ENC = new TextEncoder();

function createOut(cap = 1024) {
  const u8 = new Uint8Array(cap);
  return { u8, dv: new DataView(u8.buffer), pos: 0, strings: new Map(), depth: 0 };
}

function ensure(o, n) {
  if (o.pos + n <= o.u8.length) return;
  let cap = o.u8.length * 2;
  while (cap < o.pos + n) cap *= 2;
  const next = new Uint8Array(cap);
  next.set(o.u8.subarray(0, o.pos));
  o.u8 = next;
  o.dv = new DataView(next.buffer);
}

function u8(o, b) { ensure(o, 1); o.u8[o.pos++] = b; }
function u16(o, v) { ensure(o, 2); o.dv.setUint16(o.pos, v, true); o.pos += 2; }

export function writeVint(o, v) {
  ensure(o, 10);
  if (v < 0 || !Number.isSafeInteger(v)) throw new Error(`служебный varint: ${v}`);
  for (;;) {
    const b = v % 128;
    v = Math.floor(v / 128);
    if (v) o.u8[o.pos++] = b | 0x80; else { o.u8[o.pos++] = b; return; }
  }
}

function raw(o, bytes) { ensure(o, bytes.length); o.u8.set(bytes, o.pos); o.pos += bytes.length; }

function writeString(o, s) {
  const n = o.strings.get(s);
  if (n !== undefined) { u16(o, T.STRING_REF); writeVint(o, n); return; }
  o.strings.set(s, o.strings.size);
  const b = ENC.encode(s);
  u16(o, T.STRING); writeVint(o, b.length); raw(o, b);
}

// Целое: минимальная фиксированная ширина, как у ядра (беззнаковые для ≥ 0, знаковые для < 0); не влезло — big-int.
const UNSIGNED = [[T.U8, 1, 0xffn], [T.U16, 2, 0xffffn], [T.U32, 4, 0xffffffffn], [T.U64, 8, 0xffffffffffffffffn]];
const SIGNED = [[T.I8, 1, -0x80n], [T.I16, 2, -0x8000n], [T.I32, 4, -0x80000000n], [T.I64, 8, -0x8000000000000000n]];

function writeInt(o, v) {
  const big = BigInt(v);
  if (big >= 0n) {
    for (const [id, w, max] of UNSIGNED) if (big <= max) { u16(o, id); fixed(o, w, big, false); return; }
  } else {
    for (const [id, w, min] of SIGNED) if (big >= min) { u16(o, id); fixed(o, w, big, true); return; }
  }
  u16(o, T.BIG_INT);
  writeBigBody(o, big);
}

function fixed(o, width, big, signed) {
  ensure(o, width);
  const p = o.pos;
  if (width === 1) signed ? o.dv.setInt8(p, Number(big)) : o.dv.setUint8(p, Number(big));
  else if (width === 2) signed ? o.dv.setInt16(p, Number(big), true) : o.dv.setUint16(p, Number(big), true);
  else if (width === 4) signed ? o.dv.setInt32(p, Number(big), true) : o.dv.setUint32(p, Number(big), true);
  else signed ? o.dv.setBigInt64(p, big, true) : o.dv.setBigUint64(p, big, true);
  o.pos += width;
}

function writeBigBody(o, big) {
  const neg = big < 0n;
  let m = neg ? -big : big;
  const bytes = [];
  while (m > 0n) { bytes.push(Number(m & 0xffn)); m >>= 8n; }
  u8(o, neg ? 1 : 0);
  writeVint(o, bytes.length);
  raw(o, bytes);
}

function enter(o) {
  if (o.depth >= MAX_DEPTH) throw new Error(`078: вложенность глубже ${MAX_DEPTH}`);
  o.depth++;
}

function writeItems(o, id, items) {
  enter(o);
  u16(o, id);
  writeVint(o, items.length);
  for (const x of items) writeValue(o, x);
  o.depth--;
}

export function writeValue(o, v) {
  if (v === null || v === undefined) { u16(o, T.NONE); return; }
  switch (typeof v) {
    case 'boolean': u16(o, v ? T.TRUE : T.FALSE); return;
    case 'string': writeString(o, v); return;
    case 'bigint': writeInt(o, v); return;
    case 'number':
      if (Number.isSafeInteger(v) && !Object.is(v, -0)) writeInt(o, v);
      else { u16(o, T.F64); ensure(o, 8); o.dv.setFloat64(o.pos, v, true); o.pos += 8; }
      return;
  }
  if (v instanceof Uint8Array) { u16(o, T.BYTES); writeVint(o, v.length); raw(o, v); return; }
  if (Array.isArray(v)) { writeItems(o, v[LIST] ? T.LIST : T.TUPLE, v); return; }
  switch (v.t) {
    case T.RECORD:
      enter(o);
      u16(o, T.RECORD); writeVint(o, v.label); writeVint(o, v.fields.length);
      for (const x of v.fields) writeValue(o, x);
      o.depth--;
      return;
    case T.DATETIME:
      u16(o, T.DATETIME); ensure(o, 9); o.dv.setBigInt64(o.pos, BigInt(v.us), true); o.pos += 8; u8(o, v.aware ? 1 : 0);
      return;
    case T.TIMESPAN: u16(o, T.TIMESPAN); ensure(o, 8); o.dv.setBigInt64(o.pos, BigInt(v.us), true); o.pos += 8; return;
    case T.DECIMAL: u16(o, T.DECIMAL); writeString(o, v.text); return;
    case T.FRACTION: u16(o, T.FRACTION); writeBigBody(o, BigInt(v.num)); writeBigBody(o, BigInt(v.den)); return;
    case T.SET: writeItems(o, T.SET, v.items); return;
    case T.DICT:
      enter(o);
      u16(o, T.DICT); writeVint(o, v.keys.length);
      for (let i = 0; i < v.keys.length; i++) { writeValue(o, v.keys[i]); writeValue(o, v.values[i]); }
      o.depth--;
      return;
  }
  throw new Error('078: значение без укладки');
}

// Значения верхнего уровня → блок (синхронно, без сжатия). Пустой список → вырожденный блок.
export function encodeBlock(values) {
  if (values.length === 0) return Uint8Array.from(EMPTY_MAGIC);
  const o = createOut();
  for (const v of values) writeValue(o, v);
  return envelope(o.u8.subarray(0, o.pos), 0);
}

// Со сжатием (zlib, асинхронно — так устроен CompressionStream).
export async function encodeBlockCompressed(values) {
  if (values.length === 0) return Uint8Array.from(EMPTY_MAGIC);
  const o = createOut();
  for (const v of values) writeValue(o, v);
  const stream = new Blob([o.u8.subarray(0, o.pos)]).stream().pipeThrough(new CompressionStream('deflate'));
  const body = new Uint8Array(await new Response(stream).arrayBuffer());
  return envelope(body, FLAG_COMPRESSED);
}

function envelope(body, flags) {
  const o = createOut(body.length + 64);
  raw(o, START_MAGIC);
  ensure(o, 6);
  o.dv.setUint32(o.pos, VERSION, true); o.pos += 4;
  o.dv.setUint16(o.pos, flags, true); o.pos += 2;
  writeVint(o, body.length);
  raw(o, body);
  const [lo, hi] = foldChecksum(body, 0, body.length);
  ensure(o, 8);
  o.dv.setUint32(o.pos, lo, true); o.dv.setUint32(o.pos + 4, hi, true); o.pos += 8;
  raw(o, END_MAGIC);
  return o.u8.slice(0, o.pos);
}
