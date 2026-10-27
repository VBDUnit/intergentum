// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Кадр снимка: значения блока 078 → {заголовок, тела, записи}. Правила — design_snapshot_frame_format.md §6:
//   пустой блок (EMPTY_MAGIC) — вырожденный P без записей;
//   первая запись — заголовок 0x0200, иначе это не кадр;
//   записи тел 0x0044 — сразу за заголовком, номера 1, 2, … по порядку;
//   незнакомая метка — данные (сохраняем как есть), незнакомая версия или число полей знакомой — ошибка.
// Здесь только форма кадра. Смысл записей (что они делают с миром) — у применителя модели.

import { T } from '../codec078/format.js';
import { REC, BY_LABEL, BODY_FORM, DEFERRED, FILE_REF, FRAME_FORMAT_VERSION } from './schema.js';
import { showValue } from '../../../vendor/controls/l1/value.js';

export function frameError(code, detail) {
  const e = new Error(`кадр: ${detail}`);
  e.code = code;
  return e;
}

export const isRecord = (v) => v !== null && typeof v === 'object' && v.t === T.RECORD;

// Проверка записи знакомого вида: метка, версия раскладки, число полей. Возвращает поля.
export function expect(v, d, where) {
  if (!isRecord(v) || v.label !== d.label)
    throw frameError('shape', `${where}: ожидалась запись 0x${d.label.toString(16)}`);
  checkLayout(v, d, where);
  return v.fields;
}

function checkLayout(rec, d, where) {
  const f = rec.fields;
  if (f[0] !== d.version)
    throw frameError('layout-version', `${where}: версия раскладки 0x${d.label.toString(16)} = ${f[0]}, знаю ${d.version}`);
  if (f.length !== d.size)
    throw frameError('layout-size', `${where}: у 0x${d.label.toString(16)} ${f.length} полей, ожидается ${d.size}`);
}

// Знакомая запись любого вида — проверить раскладку; незнакомая — вернуть false (это данные).
export function checkKnown(rec, where) {
  const d = BY_LABEL.get(rec.label);
  if (!d) return false;
  checkLayout(rec, d, where);
  return true;
}

export function parseHeader(v) {
  const H = REC.FRAME_HEADER.F;
  const f = expect(v, REC.FRAME_HEADER, 'заголовок');
  if (f[H.formatVersion] !== FRAME_FORMAT_VERSION)
    throw frameError('format-version', `версия формата кадра ${f[H.formatVersion]}, знаю ${FRAME_FORMAT_VERSION}`);
  const kind = f[H.kind];
  if (kind !== 'I' && kind !== 'P') throw frameError('kind', `вид кадра ${showValue(kind)}`);
  return {
    kind,
    number: f[H.number],
    base: f[H.base],
    time: f[H.time],
    pid: f[H.pid],
    world: f[H.world],
    epoch: f[H.epoch],
    kernelHash: f[H.kernelHash],
    environment: f[H.environment],
    moduleHashes: f[H.moduleHashes],
    contextId: f[H.contextId],
    selection: f[H.selection],
    bodiesPolicy: f[H.bodiesPolicy],
    processes: f[H.processes],
    coherence: f[H.coherence],
    passportHash: f[H.passportHash],
    mainRoom: f[H.mainRoom],     // id главной комнаты мира; null — нет или вне выборки
  };
}

// Тело чанка. bytes — байты здесь же; file — ссылка на файл на стороне бекенда; deferred — заглушка: байтов нет,
// есть знак и размер, по которым тело запрашивается у бекенда (намерение «скачать тело»).
export function parseBody(v, expectedNumber) {
  const B = REC.BODY.F;
  const f = expect(v, REC.BODY, `тело №${expectedNumber}`);
  if (f[B.number] !== expectedNumber) throw frameError('body-order', `тело №${f[B.number]} на месте №${expectedNumber}`);
  const form = f[B.form], p = f[B.payload];
  const sign = f[B.sign] ?? null;
  switch (form) {
    case BODY_FORM.BYTES:
      if (!(p instanceof Uint8Array)) throw frameError('body', `тело №${expectedNumber}: форма bytes без байтов`);
      return { number: expectedNumber, form, size: p.length, data: p, sign };
    case BODY_FORM.FILE:
      if (!Array.isArray(p) || p.length !== 6) throw frameError('body', `тело №${expectedNumber}: ссылка на файл не по форме`);
      return { number: expectedNumber, form, size: p[FILE_REF.size], file: p, sign };
    case BODY_FORM.DEFERRED:
      if (!Array.isArray(p) || p.length !== 10) throw frameError('body', `тело №${expectedNumber}: отложенное тело не по форме`);
      return {
        number: expectedNumber, form, size: p[DEFERRED.size],
        token: p[DEFERRED.token], placement: p[DEFERRED.placement], temperature: p[DEFERRED.temperature],
        reason: p[DEFERRED.reason], head: p[DEFERRED.head], deferred: p, sign,
      };
    default:
      throw frameError('body', `тело №${expectedNumber}: форма ${showValue(form)} не существует`);
  }
}

// values — массив значений блока (reader.decodeBlock().values).
// → {degenerate, kind, header|null, bodies: Array (индекс = номер тела, [0] пуст), records: Array, unknown: число}
export function parseFrame(values) {
  if (values.length === 0) return { degenerate: true, kind: 'P', header: null, bodies: [null], records: [], unknown: 0 };
  const header = parseHeader(values[0]);
  const bodies = [null];
  let i = 1;
  for (; i < values.length; i++) {
    const v = values[i];
    if (!isRecord(v) || v.label !== REC.BODY.label) break;
    bodies.push(parseBody(v, bodies.length));
  }
  const records = [];
  let unknown = 0;
  for (; i < values.length; i++) {
    const v = values[i];
    if (!isRecord(v)) throw frameError('shape', `значение №${i} верхнего уровня — не запись`);
    if (v.label === REC.BODY.label) throw frameError('body-order', `запись тела №${i} после записей мира`);
    if (v.label === REC.FRAME_HEADER.label) throw frameError('shape', `второй заголовок на месте №${i}`);
    if (!checkKnown(v, `запись №${i}`)) unknown++;
    records.push(v);
  }
  return { degenerate: false, kind: header.kind, header, bodies, records, unknown };
}

// --- мелкие помощники для потребителей ------------------------------------------------------------------------

// Значение с общими объектами (0x0010/0x0011; values.py) → обычное значение. Нумерация — на один вызов укладки,
// поэтому разворачивается одно значение за раз (например, аргументы активности). Кольца сохраняются ссылками.
export function unshare(value) {
  const defs = new Map(), built = new Map();
  const S = REC.SHARED_OBJECT, L = REC.OBJECT_LINK;
  (function index(v) {
    if (Array.isArray(v)) { v.forEach(index); return; }
    if (v === null || typeof v !== 'object' || v instanceof Uint8Array) return;
    if (v.t === T.RECORD) {
      if (v.label === S.label) defs.set(v.fields[S.F.number], v.fields[S.F.packed]);
      v.fields.forEach(index);
    } else if (v.t === T.SET) v.items.forEach(index);
    else if (v.t === T.DICT) { v.keys.forEach(index); v.values.forEach(index); }
  })(value);
  if (defs.size === 0) return value;
  function build(v) {
    if (Array.isArray(v)) return v.map(build);
    if (v === null || typeof v !== 'object' || v instanceof Uint8Array) return v;
    if (v.t === T.RECORD) {
      if (v.label === S.label || v.label === L.label) {
        const n = v.fields[1];
        if (built.has(n)) return built.get(n);
        if (!defs.has(n)) throw frameError('shared', `ссылка на общий объект №${n} без определения`);
        const def = defs.get(n);
        // Заготовка для колец: массив заполняется после регистрации.
        if (Array.isArray(def)) { const out = []; built.set(n, out); def.forEach((x) => out.push(build(x))); return out; }
        if (def && def.t === T.DICT) {
          const out = { t: T.DICT, keys: [], values: [] };
          built.set(n, out);
          def.keys.forEach((k, j) => { out.keys.push(build(k)); out.values.push(build(def.values[j])); });
          return out;
        }
        const out = build(def); built.set(n, out); return out;
      }
      return { t: T.RECORD, label: v.label, fields: v.fields.map(build) };
    }
    if (v.t === T.SET) return { t: T.SET, items: v.items.map(build) };
    if (v.t === T.DICT) return { t: T.DICT, keys: v.keys.map(build), values: v.values.map(build) };
    return v;
  }
  return build(value);
}
