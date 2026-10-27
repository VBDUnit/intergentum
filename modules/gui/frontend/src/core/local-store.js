// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Память браузера (localStorage) — запомненные мелочи окна: раскладка, ширина панели, раскрытые папки, выбор вида.
// Значение укладывается своим форматом 078 (блок без сжатия), байты — в строку base64: хранилище браузера принимает
// только строки (base64 здесь разрешён владельцем 26.10.2026 — только для памяти браузера). Чтение синхронное.
// Хранилища нет, запрещено или запись битая — «ничего не помним» (fallback), окно работает и без памяти.

import { encodeBlock } from '../stream/codec078/writer.js';
import { openBlock, readBody } from '../stream/codec078/reader.js';
import { toDict, fromDict } from '../stream/command/codec.js';
import { T } from '../stream/codec078/format.js';

const PREFIX = '078:';

function toBase64(u8) {
  let s = '';
  for (let i = 0; i < u8.length; i += 0x8000) s += String.fromCharCode.apply(null, u8.subarray(i, i + 0x8000));
  return btoa(s);
}

function fromBase64(text) {
  const s = atob(text);
  const u8 = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) u8[i] = s.charCodeAt(i);
  return u8;
}

const plain = (v) => v !== null && typeof v === 'object' && !Array.isArray(v) && !(v instanceof Uint8Array);
const pack = (v) => (plain(v) ? toDict(v) : Array.isArray(v) ? v.map(pack) : v);
const unpack = (v) => (v && v.t === T.DICT ? fromDict(v) : Array.isArray(v) ? v.map(unpack) : v);

export function loadValue(key, fallback) {
  try {
    const text = localStorage.getItem(key);
    if (!text || !text.startsWith(PREFIX)) return fallback;
    const env = openBlock(fromBase64(text.slice(PREFIX.length)));
    if (env.empty || env.compressed) return fallback;
    const values = readBody(env.body, env.bodyStart);
    return values.length === 1 ? unpack(values[0]) : fallback;
  } catch (e) {
    return fallback;
  }
}

export function saveValue(key, value) {
  try { localStorage.setItem(key, PREFIX + toBase64(encodeBlock([pack(value)]))); } catch (e) { /* без запоминания */ }
}
