// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Курсор по телу блока 078 — чтение значений по одному, без построения дерева (6.4 архитектуры).
// Применитель кадра знает раскладку записей и читает поля по порядку прямо в ленты модели; универсальный
// readValue зовётся только там, где значение произвольное (мета, аргументы, состояния модулей).
// Состояние — то же, что у универсального читателя (bodyState): одна таблица строк на блок.

import { T } from './format.js';
import { codecError, take, vint, stringSpan, stringAt, readValue, bodyState, openBlock, inflate } from './reader.js';

export { readValue as value, stringAt };

// Тело кадра, готовое к чтению курсором. → {empty: true} | {empty: false, st, compressed}
export async function openBody(u8, offset = 0) {
  const env = openBlock(u8, offset);
  if (env.empty) return { empty: true, end: env.end };
  if (!env.compressed) return { empty: false, st: bodyState(env.body, env.bodyStart), compressed: false, end: env.end };
  return { empty: false, st: bodyState(await inflate(env.body), 0), compressed: true, end: env.end };
}

export const atEnd = (st) => st.pos >= st.end;

export function peekType(st) {
  if (st.pos + 2 > st.end) throw codecError('truncated', st.base + st.pos, 'обрыв: ожидался id типа');
  return st.u8[st.pos] | (st.u8[st.pos + 1] << 8);
}

function typeAt(st) {
  const at = take(st, 2);
  return st.u8[at] | (st.u8[at + 1] << 8);
}

// Следующее значение — None? Если да, съесть его и вернуть true.
export function none(st) {
  if (peekType(st) !== T.NONE) return false;
  st.pos += 2;
  return true;
}

function fail(st, at, what) {
  return codecError('shape', st.base + at, what);
}

// Заголовок записи: → метка; число полей — в st.count. Глубина растёт, закрывать — leave(st).
export function recordHead(st) {
  const at = st.pos;
  if (typeAt(st) !== T.RECORD) throw fail(st, at, 'ожидалась запись');
  if (st.depth >= st.maxDepth) throw codecError('depth', st.base + at, `вложенность глубже предела ${st.maxDepth}`);
  st.depth++;
  const label = vint(st);
  st.count = vint(st);
  st.recAt = at;
  return label;
}

// Проверить, что открытая запись — вида d (метка, число полей, версия раскладки); версия съедается.
export function checkHead(st, d, label) {
  if (label !== d.label) throw fail(st, st.recAt, `ожидалась запись 0x${d.label.toString(16)}, встречена 0x${label.toString(16)}`);
  if (st.count !== d.size) throw fail(st, st.recAt, `у записи 0x${label.toString(16)} ${st.count} полей, ожидается ${d.size}`);
  const version = int(st), want = d.version ?? 1;
  if (version !== want) throw fail(st, st.recAt, `версия раскладки 0x${label.toString(16)} = ${version}, знаю ${want}`);
}

// Открыть запись известного вида: заголовок + проверка + версия.
export function enter(st, d) {
  checkHead(st, d, recordHead(st));
}

export function leave(st) {
  st.depth--;
}

// Кортеж или список: → число элементов (глубина растёт, закрывать — leave). None → −1 (глубина не растёт).
export function seq(st) {
  const at = st.pos;
  const t = typeAt(st);
  if (t === T.NONE) return -1;
  if (t !== T.TUPLE && t !== T.LIST) throw fail(st, at, 'ожидался кортеж');
  if (st.depth >= st.maxDepth) throw codecError('depth', st.base + at, `вложенность глубже предела ${st.maxDepth}`);
  st.depth++;
  return vint(st);
}

// Строка или None. → номер в таблице строк блока, −1 для None (байты: st.sOff[n], st.sLen[n]).
export function strRef(st) {
  const at = st.pos;
  const t = typeAt(st);
  if (t === T.NONE) return -1;
  return stringSpan(st, t, at);
}

// Строка или None → JS-строка | null.
export function str(st) {
  const n = strRef(st);
  return n < 0 ? null : stringAt(st, n);
}

// Целое любой ширины или None → number | null (вне 2^53 — BigInt, как у универсального читателя).
export function int(st) {
  const t = peekType(st);
  if (t === T.NONE) { st.pos += 2; return null; }
  if ((t >= T.I8 && t <= T.U64) || t === T.BIG_INT) return readValue(st);
  throw fail(st, st.pos, `ожидалось целое, встречен id 0x${t.toString(16)}`);
}

export function bool(st) {
  const at = st.pos;
  const t = typeAt(st);
  if (t === T.TRUE) return true;
  if (t === T.FALSE) return false;
  if (t === T.NONE) return null;
  throw fail(st, at, 'ожидалось логическое');
}

// Момент → микросекунды от эпохи (number); None → NaN.
export function micros(st) {
  const at = st.pos;
  const t = typeAt(st);
  if (t === T.NONE) return NaN;
  if (t !== T.DATETIME) throw fail(st, at, 'ожидался момент');
  const p = take(st, 9);
  return Number(st.dv.getBigInt64(p, true));
}

// Байты или None → вид Uint8Array на тело | null.
export function bytes(st) {
  const at = st.pos;
  const t = typeAt(st);
  if (t === T.NONE) return null;
  if (t !== T.BYTES) throw fail(st, at, 'ожидались байты');
  const length = vint(st);
  const p = take(st, length);
  return st.u8.subarray(p, p + length);
}

// Пропустить значение (строки внутри всё равно попадают в таблицу — на них могут сослаться дальше).
export function skip(st) {
  readValue(st);
}
