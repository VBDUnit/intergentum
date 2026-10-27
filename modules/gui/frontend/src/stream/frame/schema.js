// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Раскладка записей кадра снимка — одна таблица. Источники правды в дистрибутиве:
//   docs_ru/dev/registries/SNAPSHOT_RECORDS.md (генерируется из kernel/snapshots/records.py) — записи кадра;
//   kernel/serialization/structural/kinds.py — мета, чанки, тело, сообщение;
//   docs_ru/design/design_snapshot_frame_format.md — правила читателя.
// Первое поле каждой записи — версия раскладки (1; у тела 0x0044 — 2, со знаком тела: kinds.py BODY_VERSION). Имена
// полей ниже — после версии; индекс поля = позиция + 1. Формат кадра 2 (16.10.2026): в заголовке хеш паспорта машины и
// главная комната мира, у активности — состояние оболочки процессной комнаты, новая запись дописывания текста 0x021D.
// Использование в горячем коде: const A = REC.ACTIVITY.F;  rec.fields[A.id]  — без объектов-обёрток.

export const LAYOUT_VERSION = 1;
export const FRAME_FORMAT_VERSION = 2;

// описание записи: метка, имена полей после версии, версия раскладки (общее с записями канала команд)
export function defineRecord(label, names, version = LAYOUT_VERSION) {
  const F = {};
  names.forEach((n, i) => { F[n] = i + 1; });
  return Object.freeze({ label, version, size: names.length + 1, names: Object.freeze(names), F: Object.freeze(F) });
}

export const REC = Object.freeze({
  // Служебные записи обхода значений (структурный слой, values.py): общий объект и ссылка на него.
  SHARED_OBJECT: defineRecord(0x0010, ['number', 'packed']),
  OBJECT_LINK: defineRecord(0x0011, ['number']),

  // Структурный слой.
  META: defineRecord(0x0030, ['entries']),                                    // кортеж (область, имя, владелец, значение)
  BINARY_CHUNK_BODY_REF: defineRecord(0x0040, ['id', 'hint', 'ext', 'size', 'body', 'meta']),
  TEXT_CHUNK: defineRecord(0x0041, ['id', 'hint', 'ext', 'text', 'meta']),
  BINARY_CHUNK_INLINE: defineRecord(0x0042, ['id', 'hint', 'ext', 'size', 'data', 'meta']),
  BINARY_CHUNK_FILE: defineRecord(0x0043, ['id', 'hint', 'ext', 'size',
    'fileKind', 'path', 'fileSize', 'mtimeNs', 'hashes', 'hashChunkSize', 'meta']),
  BODY: defineRecord(0x0044, ['number', 'sign', 'form', 'payload'], 2),   // sign — знак тела (текст ключа) или None
  MESSAGE: defineRecord(0x0100, ['id', 'authorKind', 'author', 'time', 'generation', 'meta', 'chunks']),

  // Структуры мира.
  FEED: defineRecord(0x0101, ['generation', 'messages']),
  ACTIVITY: defineRecord(0x0102, ['id', 'kind', 'emitter', 'room', 'toolName', 'owner', 'args', 'launchCheck', 'created',
    'lineage', 'isRoot', 'meta', 'feed', 'rootRoom', 'isolation', 'shellState']),   // shellState — ordered/connecting/attached у процессной комнаты
  LINEAGE_CARD: defineRecord(0x0103, ['kind', 'id', 'room', 'toolName']),
  GLOBAL_VAR: defineRecord(0x0105, ['name', 'value']),
  MODULE_STATE: defineRecord(0x0106, ['module', 'kind', 'value']),

  // Зона кадра.
  FRAME_HEADER: defineRecord(0x0200, ['formatVersion', 'kind', 'number', 'base', 'time', 'pid', 'world', 'epoch',
    'kernelHash', 'environment', 'moduleHashes', 'contextId', 'selection', 'bodiesPolicy', 'processes', 'coherence',
    'passportHash', 'mainRoom']),
  TOOL_STATE: defineRecord(0x0201, ['activity', 'kind', 'value', 'owner']),
  NOTIFICATION: defineRecord(0x0202, ['time', 'level', 'code', 'source', 'payload', 'context']),
  PROCESS: defineRecord(0x0203, ['mode', 'pid', 'name', 'startToken', 'parent', 'path']),
  FACT: defineRecord(0x0204, ['name', 'time', 'value']),
  KERNEL_STATE: defineRecord(0x0205, ['timeouts']),
  CHILD_FRAME: defineRecord(0x0206, ['room', 'kind', 'number', 'base', 'bytes']),   // room — оболочка процессной комнаты у родителя
  ACTIVITY_CREATED: defineRecord(0x0210, ['activity']),
  ACTIVITY_REMOVED: defineRecord(0x0211, ['id', 'kind', 'room']),
  MESSAGE_ADDED: defineRecord(0x0212, ['activity', 'message']),
  MESSAGE_INSERTED: defineRecord(0x0213, ['activity', 'position', 'message']),
  MESSAGE_REMOVED: defineRecord(0x0214, ['activity', 'message']),
  MESSAGE_CHANGED: defineRecord(0x0215, ['activity', 'message']),
  MESSAGE_APPENDED: defineRecord(0x0216, ['activity', 'message', 'chunks']),
  META_SET: defineRecord(0x0217, ['carrierKind', 'carrier', 'area', 'name', 'owner', 'value']),
  META_DELETED: defineRecord(0x0218, ['carrierKind', 'carrier', 'area', 'name', 'owner']),
  GLOBAL_SET: defineRecord(0x0219, ['name', 'value']),
  GLOBAL_DELETED: defineRecord(0x021a, ['name']),
  PROCESS_APPEARED: defineRecord(0x021b, ['mode', 'pid', 'name', 'startToken', 'parent', 'path', 'time']),
  PROCESS_DISAPPEARED: defineRecord(0x021c, ['mode', 'pid', 'name', 'startToken', 'parent', 'path', 'time']),
  // текстовый чанк `position` дописан в конец (склейка ядра): новый текст = прежний + addition; id чанка — chunkId
  // (None — ленивый); после него добавлены чанки `chunks` (1.15г: стрим — только хвост)
  MESSAGE_TEXT_EXTENDED: defineRecord(0x021d, ['activity', 'message', 'position', 'chunkId', 'addition', 'metaDelta', 'chunks']),
});

// Нагрузки записи тела по форме (kinds.py: DeferredPayload, FileReference). Это кортежи, не записи: индексы с нуля.
export const BODY_FORM = Object.freeze({ BYTES: 'bytes', FILE: 'file', DEFERRED: 'deferred' });
export const DEFERRED = Object.freeze({
  token: 0, size: 1, placement: 2, path: 3, fingerprint: 4, hashes: 5, hashChunkSize: 6, temperature: 7, reason: 8, head: 9,
});
export const FILE_REF = Object.freeze({ kind: 0, path: 1, size: 2, mtimeNs: 3, hashes: 4, hashChunkSize: 5 });
export const META_ENTRY = Object.freeze({ area: 0, name: 1, owner: 2, value: 3 });

// Словари значений полей (тексты как на проводе).
export const ACTIVITY_KIND = Object.freeze({ AGENT: 'agent', TOOL: 'tool', ROOM: 'room' });
export const AUTHOR_KIND = Object.freeze({ NONE: 'none', ACTIVITY: 'activity', SERVICE: 'service' });
export const META_AREA = Object.freeze({ GLOBAL: 'global', SEMILOCAL: 'semilocal', LOCAL: 'local' });
export const CARRIER_KIND = Object.freeze({ ACTIVITY: 'activity', MESSAGE: 'message', CHUNK: 'chunk', MODULE: 'module' });

// Метка → описание; для разбора и инструментов.
export const BY_LABEL = (() => {
  const m = new Map();
  for (const [name, d] of Object.entries(REC)) m.set(d.label, Object.freeze({ name, ...d }));
  return m;
})();

// Записи, которые вправе стоять в кадре верхним уровнем (records.py: FRAME_LABELS).
export const TOP_LEVEL = new Set([
  REC.FEED, REC.ACTIVITY, REC.LINEAGE_CARD, REC.GLOBAL_VAR, REC.MODULE_STATE, REC.FRAME_HEADER, REC.TOOL_STATE,
  REC.NOTIFICATION, REC.PROCESS, REC.FACT, REC.KERNEL_STATE, REC.CHILD_FRAME, REC.ACTIVITY_CREATED,
  REC.ACTIVITY_REMOVED, REC.MESSAGE_ADDED, REC.MESSAGE_INSERTED, REC.MESSAGE_REMOVED, REC.MESSAGE_CHANGED,
  REC.MESSAGE_APPENDED, REC.META_SET, REC.META_DELETED, REC.GLOBAL_SET, REC.GLOBAL_DELETED, REC.PROCESS_APPEARED,
  REC.PROCESS_DISAPPEARED, REC.MESSAGE_TEXT_EXTENDED, REC.BODY,
].map((d) => d.label));
