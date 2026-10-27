// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Кодек канала команд: команда и ответ — блок 078 с одной записью (schema.js). Работает в воркере контура 1
// (главный поток отдаёт и получает уже разобранное) и у источника (макет потока; позже — транспорт к бекенду).

import { T } from '../codec078/format.js';
import { encodeBlock } from '../codec078/writer.js';
import { decodeBlock } from '../codec078/reader.js';
import { expect } from '../frame/frame.js';
import { CMD } from './schema.js';

const V = 1;
const rec = (d, ...fields) => ({ t: T.RECORD, label: d.label, fields: [V, ...fields] });

// Объект ↔ словарь 078, вглубь: вложенный обычный объект — словарь, массив — кортеж (элементы — так же); строки,
// числа, байты, null и уже готовые значения 078 ({t: …}) — как есть.
const plain = (v) => v !== null && typeof v === 'object' && !(v instanceof Uint8Array) && !Array.isArray(v) && v.t === undefined;
const toValue = (v) => (Array.isArray(v) ? v.map(toValue) : plain(v) ? toDict(v) : v);
export const toDict = (obj) => ({ t: T.DICT, keys: Object.keys(obj || {}), values: Object.values(obj || {}).map(toValue) });
const fromValue = (v) => (Array.isArray(v) ? v.map(fromValue) : v && v.t === T.DICT ? fromDict(v) : v);
export function fromDict(v) {
  if (!v || v.t !== T.DICT) return {};
  const out = {};
  v.keys.forEach((k, i) => { out[k] = fromValue(v.values[i]); });
  return out;
}

async function one(bytes, d, where) {
  const { values } = await decodeBlock(bytes);
  if (values.length !== 1) throw new Error(`${where}: в блоке ${values.length} значений, ожидается одна запись`);
  return expect(values[0], d, where);
}

export function encodeCommand({ requestId, intent, args }) {
  return encodeBlock([rec(CMD.COMMAND, requestId, intent, toDict(args))]);
}

export async function decodeCommand(bytes) {
  const F = CMD.COMMAND.F;
  const f = await one(bytes, CMD.COMMAND, 'команда');
  return { requestId: f[F.requestId], intent: f[F.intent], args: fromDict(f[F.args]) };
}

export function encodeReply({ requestId, status, reason = null, text = null, value = null }) {
  return encodeBlock([rec(CMD.REPLY, requestId, status, reason, text, value === null ? null : toDict(value))]);
}

export async function decodeReply(bytes) {
  const F = CMD.REPLY.F;
  const f = await one(bytes, CMD.REPLY, 'ответ на команду');
  const v = f[F.value];
  return { requestId: f[F.requestId], status: f[F.status], reason: f[F.reason], text: f[F.text], value: v ? fromDict(v) : null };
}

export function encodeNotice({ position = null, kind, value = null }) {
  return encodeBlock([rec(CMD.NOTICE, position, kind, value === null ? null : toDict(value))]);
}

export async function decodeNotice(bytes) {
  const F = CMD.NOTICE.F;
  const f = await one(bytes, CMD.NOTICE, 'уведомление');
  const v = f[F.value];
  return { position: f[F.position], kind: f[F.kind], value: v ? fromDict(v) : {} };
}
