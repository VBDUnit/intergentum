// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Строители записей кадра — зеркало строителей kernel/snapshots/records.py и укладчиков kinds.py.
// Нужны макету потока (он пишет настоящие кадры) и тестам. Порядок полей — schema.js; проверка — тесты
// на golden-кадрах (сборка строителями даёт те же байты).

import { T } from '../codec078/format.js';
import { REC, FRAME_FORMAT_VERSION } from './schema.js';

// версия раскладки — своя у записи (schema.js: у тела 0x0044 — 2)
const r = (d, ...fields) => {
  if (fields.length + 1 !== d.size) throw new Error(`строитель 0x${d.label.toString(16)}: ${fields.length + 1} полей, нужно ${d.size}`);
  return { t: T.RECORD, label: d.label, fields: [d.version, ...fields] };
};
export const time = (us) => ({ t: T.DATETIME, us, aware: true });
export const dict = (obj) => ({ t: T.DICT, keys: Object.keys(obj), values: Object.values(obj) });

// мета: entries — [[область, имя, владелец, значение], …]
export const meta = (entries = []) => r(REC.META, entries.map((e) => [e[0], e[1], e[2] ?? null, e[3]]));

export const textChunk = (id, text, { hint = null, ext = 'txt', meta: m = meta() } = {}) =>
  r(REC.TEXT_CHUNK, id, hint, ext, text, m);
export const binaryChunkRef = (id, size, bodyNumber, { hint = null, ext = null, meta: m = meta() } = {}) =>
  r(REC.BINARY_CHUNK_BODY_REF, id, hint, ext, size, bodyNumber, m);

// sign — знак тела (текст ключа тела блока ядра) или null
export const bodyBytes = (number, data, sign = null) => r(REC.BODY, number, sign, 'bytes', data);
// payload отложенного тела: (знак, размер, расположение, путь, отпечаток, хеши, размер куска, температура, причина, шапка)
export const bodyDeferred = (number, token, size, { placement = 'in_memory', temperature = 'hot', reason = 'policy', head = null } = {}) =>
  r(REC.BODY, number, token, 'deferred', [token, size, placement, null, null, null, null, temperature, reason, head]);

export const message = (id, { authorKind = 'none', author = null, timeUs, generation = 1, meta: m = meta(), chunks = [] }) =>
  r(REC.MESSAGE, id, authorKind, author, time(timeUs), generation, m, chunks);

export const feed = (generation, messages) => r(REC.FEED, generation, messages);
export const lineageCard = (kind, id, room, toolName) => r(REC.LINEAGE_CARD, kind, id, room, toolName);

export function activity(a) {
  return r(REC.ACTIVITY, a.id, a.kind, a.emitter ?? null, a.room ?? null, a.toolName ?? null, a.owner ?? null,
    a.args ?? [], a.launchCheck ?? false, time(a.createdUs), a.lineage ?? [], a.isRoot ?? false, a.meta ?? meta(),
    a.feed === undefined ? feed(0, []) : a.feed, a.rootId ?? null, a.isolation ?? null, a.shellState ?? null);
}

export function header({ kind, number, base = null, timeUs, pid = 1, world = ['intergentum-mock', 1, 1], epoch = 'mock',
  kernelHash = '0'.repeat(32), environment = ['mock', '0', 'js', '0'], moduleHashes = [], contextId = 'mock_ctx',
  selection = null, bodiesPolicy = 'skip', processes = 'none', passportHash = null, mainRoom = null }) {
  return r(REC.FRAME_HEADER, FRAME_FORMAT_VERSION, kind, number, base, time(timeUs), pid, world, epoch, kernelHash, environment,
    moduleHashes, contextId, selection, bodiesPolicy, processes, null, passportHash, mainRoom);
}

export const activityCreated = (act) => r(REC.ACTIVITY_CREATED, act);
export const activityRemoved = (id, kind, room) => r(REC.ACTIVITY_REMOVED, id, kind, room ?? null);
export const messageAdded = (actId, msg) => r(REC.MESSAGE_ADDED, actId, msg);
export const messageInserted = (actId, position, msg) => r(REC.MESSAGE_INSERTED, actId, position, msg);
export const messageRemoved = (actId, msgId) => r(REC.MESSAGE_REMOVED, actId, msgId);
export const messageChanged = (actId, msg) => r(REC.MESSAGE_CHANGED, actId, msg);
export const messageAppended = (actId, msgId, chunks) => r(REC.MESSAGE_APPENDED, actId, msgId, chunks);
// склейка ядра (0x021D): текстовый чанк №position дописан addition; chunkId — id нового чанка (null — ленивый)
export const messageTextExtended = (actId, msgId, position, chunkId, addition, chunks = []) =>
  r(REC.MESSAGE_TEXT_EXTENDED, actId, msgId, position, chunkId, addition, null, chunks);
export const metaSetRec = (carrierKind, carrier, area, name, owner, value) => r(REC.META_SET, carrierKind, carrier, area, name, owner ?? null, value);
export const metaDeletedRec = (carrierKind, carrier, area, name, owner) => r(REC.META_DELETED, carrierKind, carrier, area, name, owner ?? null);
export const moduleState = (name, kind, value) => r(REC.MODULE_STATE, name, kind, value);
export const notification = (timeUs, level, code, source, payload, context = []) =>
  r(REC.NOTIFICATION, time(timeUs), level, code, source, payload, context);
export const globalVar = (name, value) => r(REC.GLOBAL_VAR, name, value);
