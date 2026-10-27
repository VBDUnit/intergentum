// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Базовый формат 078 — константы. Источник правды — код ядра: kernel/serialization/format.py.
// Если там что-то поменяется, меняется здесь и только здесь.

// Конверт блока.
export const START_MAGIC = Object.freeze([0x09, 0xf8, 0x2f, 0x01]);   // 19920905 LE
export const EMPTY_MAGIC = Object.freeze([0x09, 0xf8, 0x2f, 0x02]);   // вырожденный блок: ровно эти 4 байта
export const END_MAGIC = Object.freeze([
  0x05, 0x09, 0x19, 0x92, 0x92, 0x19, 0x09, 0x05,
  0x09, 0xe1, 0xcc, 0xb7, 0xcb, 0x13, 0x07, 0x00,                      // 1992090519920905 как u64 LE
]);
export const VERSION = 1;
export const FLAG_COMPRESSED = 0x0001;
export const RESERVED_FLAGS = 0xffff ^ FLAG_COMPRESSED;
export const HEAD_BYTES = 4 + 4 + 2;            // магия, u32 версия, u16 флаги (дальше — vint длины тела)
export const TAIL_BYTES = 8 + END_MAGIC.length; // u64 свёртка + конечная магия

// Идентификаторы типов значений (u16 LE перед телом значения).
export const T = Object.freeze({
  NONE: 0x0000, FALSE: 0x0001, TRUE: 0x0002,
  I8: 0x0003, I16: 0x0004, I32: 0x0005, I64: 0x0006,
  U8: 0x0007, U16: 0x0008, U32: 0x0009, U64: 0x000a,
  BIG_INT: 0x000d, F32: 0x000e, F64: 0x000f,
  STRING: 0x0010, STRING_REF: 0x0011, BYTES: 0x0012,
  DATETIME: 0x0013, TIMESPAN: 0x0014, DECIMAL: 0x0015, FRACTION: 0x0016,
  TUPLE: 0x0017, SET: 0x0018, LIST: 0x0020, DICT: 0x0021, RECORD: 0x0022,
});

// Пределы читателя (как у ядра по умолчанию, кроме размера блока — у фронтенда свой разумный потолок).
export const MAX_DEPTH = 32;
export const MAX_VINT_BYTES = 10;
export const MAX_BLOCK_BYTES = 512 * 1024 * 1024;
