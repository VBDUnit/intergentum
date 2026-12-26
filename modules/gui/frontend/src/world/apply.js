// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Применитель кадра снимка к модели мира. Читает тело кадра курсором и пишет прямо в ленты модели —
// без промежуточного дерева значений (архитектура 6.4). Универсальный readValue — только для произвольных
// значений (мета, аргументы, состояния, оповещения) и редких записей.
//
// Кадр применяется целиком или не применяется (ошибка формы → исключение до изменений P-записей не откатывается,
// поэтому источник по ошибке обязан запросить I-кадр — пересинхронизация).
//
// Семантика записей — design_snapshot_frame_format.md §3–§5 и архитектура фронтенда 6.6.

import * as K from '../stream/codec078/cursor.js';
import { REC, TOP_LEVEL, BY_LABEL } from '../stream/frame/schema.js';
import { parseHeader, parseBody, frameError } from '../stream/frame/frame.js';
import { T } from '../stream/codec078/format.js';
import { applyFilesState } from './files.js';
import {
  KIND_BY_NAME, AF, AD, MD, CHUNK, AUTHOR_BY_NAME, upsertActivity, link, killActivity, beginReset, endReset,
  allocMessage, freeMessage, placeMessage, removeMessage, allocChunk, setChunkText, extendChunkText, rekeyChunk, addBody, refBody, unrefBody,
  markAct, markMsg, markTail, metaKey, metaSet, addNotification, maybeCompact, freeChunks, lineageGhosts,
} from './world.js';

// → {ok: true, kind, number, records} | {ok: false, reason: 'gap'|'world', detail}
// Ошибка формы — исключение.
// pulseNumber — номер пустого кадра, если его сказал поток (пульс с номером); иначе null.
export async function applyFrameBytes(w, u8, pulseNumber = null) {
  const opened = await K.openBody(u8);
  if (opened.end !== u8.length) throw frameError('trailing', `за блоком кадра ${u8.length - opened.end} лишних байт`);
  if (opened.empty) {
    // Вырожденный P: «ничего не изменилось», но номер кадра контекста ядро сдвигает и на нём — база следующего
    // настоящего P равна номеру последнего пустого. Номер известен — ставим его (старее нашего — уже было, мимо);
    // не известен (голый пульс, пустой кадр записи) — это ровно следующий кадр: +1.
    w.epoch++;
    let number = null;
    if (w.frame) {
      number = pulseNumber === null ? w.frame.number + 1 : Math.max(w.frame.number, pulseNumber);
      w.frame.number = number;
    }
    return { ok: true, kind: 'P', number, records: 0, degenerate: true };
  }
  return applyBody(w, opened.st);
}

export function applyBody(w, st) {
  const header = parseHeader(K.value(st));
  const prev = w.frame;
  if (header.kind === 'P') {
    if (!prev) return { ok: false, reason: 'gap', detail: 'P-кадр без базы: I ещё не было' };
    if (!sameWorld(prev, header)) return { ok: false, reason: 'world', detail: 'P-кадр другого мира или контекста' };
    if (header.base !== prev.number) return { ok: false, reason: 'gap', detail: `P-кадр на базе ${header.base}, у нас ${prev.number}` };
  }

  // Тела: идут сразу за заголовком, номера — на этот кадр.
  const bodies = [-1];
  while (!K.atEnd(st) && peekLabel(st) === REC.BODY.label) {
    const b = parseBody(K.value(st), bodies.length);
    const s = addBody(w, {
      form: b.form, size: b.size, data: b.data, token: b.token ?? null, head: b.head ?? null,
      info: b.form === 'deferred' ? b.deferred : b.form === 'file' ? b.file : null,
    });
    // Кадр держит свои тела ссылкой до конца применения (письмо сессии модулей 06.11). Известный знак возвращает слот
    // тела, который держат только старые чанки; сброс старых лент в этом же кадре (upsertActivity → freeChunk) отпустил
    // бы его до того, как новые чанки кадра на него сошлются, — новые чанки смотрели бы на свободный слот, слот выдавался
    // заново, и в конце сброса тело освобождалось второй раз: «bodies: слот N уже свободен» посреди I-кадра.
    refBody(w, s);
    bodies.push(s);
  }

  w.epoch++;
  const cx = { w, st, bodies, records: 0, unknown: 0, ignored: 0, anomalies: [] };
  if (header.kind === 'I') beginReset(w);
  while (!K.atEnd(st)) applyRecord(cx);
  if (header.kind === 'I') endReset(w);
  lineageGhosts(w);       // недостающие предки — узелками по родословной (после кадра: в I эмиттер мог прийти позже)
  // Удержание кадра снято: тела, на которые в кадре никто не сослался (ссылка держит тело), уходят сразу.
  for (let i = 1; i < bodies.length; i++) unrefBody(w, bodies[i]);
  maybeCompact(w);

  w.frame = {
    kind: header.kind, number: header.number, world: header.world, pid: header.pid, epoch: header.epoch, contextId: header.contextId,
    time: header.time, bodiesPolicy: header.bodiesPolicy, selection: header.selection, mainRoom: header.mainRoom,
  };
  return { ok: true, kind: header.kind, number: header.number, records: cx.records, unknown: cx.unknown, ignored: cx.ignored, anomalies: cx.anomalies };
}

function sameWorld(prev, h) {
  return prev.contextId === h.contextId && prev.epoch === h.epoch && String(prev.world) === String(h.world);
}

function peekLabel(st) {
  if (K.peekType(st) !== T.RECORD) return -1;
  const save = st.pos, depth = st.depth;
  const label = K.recordHead(st);
  st.pos = save; st.depth = depth;
  return label;
}

// Записи, которые проще и дешевле прочитать целиком (редкие): перемотать к началу записи и прочитать значение.
function rewindGeneric(st) {
  st.pos = st.recAt;
  K.leave(st);
  return K.value(st).fields;
}

function applyRecord(cx) {
  const { w, st } = cx;
  const label = K.recordHead(st);
  cx.records++;
  switch (label) {
    case REC.ACTIVITY.label:
      K.checkHead(st, REC.ACTIVITY, label);
      readActivityBody(cx);
      K.leave(st);
      return;
    case REC.ACTIVITY_CREATED.label:
      K.checkHead(st, REC.ACTIVITY_CREATED, label);
      K.enter(st, REC.ACTIVITY);
      readActivityBody(cx);
      K.leave(st);
      K.leave(st);
      return;
    case REC.ACTIVITY_REMOVED.label: {
      K.checkHead(st, REC.ACTIVITY_REMOVED, label);
      const id = K.str(st); K.str(st); K.str(st);
      K.leave(st);
      const a = w.byId.get(id);
      if (a === undefined) cx.anomalies.push(`смерть неизвестной активности ${id}`);
      else killActivity(w, a);
      return;
    }
    case REC.MESSAGE_ADDED.label:
    case REC.MESSAGE_INSERTED.label: {
      const inserted = label === REC.MESSAGE_INSERTED.label;
      K.checkHead(st, inserted ? REC.MESSAGE_INSERTED : REC.MESSAGE_ADDED, label);
      const a = activityFor(cx, K.str(st));
      const position = inserted ? K.int(st) : -1;
      if (a < 0) { K.skip(st); K.leave(st); return; }
      const m = readMessage(cx, a);
      K.leave(st);
      const old = w.msgById.get(w.M.id[m]);
      placeMessage(w, a, m, position);
      if (old !== undefined && old !== m) cx.anomalies.push(`повтор сообщения ${w.M.id[m]}`);
      return;
    }
    case REC.MESSAGE_REMOVED.label: {
      K.checkHead(st, REC.MESSAGE_REMOVED, label);
      const a = activityFor(cx, K.str(st));
      const id = K.str(st);
      K.leave(st);
      if (a >= 0 && !removeMessage(w, a, id)) cx.anomalies.push(`удаление неизвестного сообщения ${id}`);
      return;
    }
    case REC.MESSAGE_CHANGED.label: {
      K.checkHead(st, REC.MESSAGE_CHANGED, label);
      const a = activityFor(cx, K.str(st));
      if (a < 0) { K.skip(st); K.leave(st); return; }
      const fresh = readMessage(cx, a);
      K.leave(st);
      const id = w.M.id[fresh];
      const old = findMessage(w, a, id, fresh);
      if (old < 0) { cx.anomalies.push(`изменение неизвестного сообщения ${id}`); placeMessage(w, a, fresh, -1); return; }
      adopt(w, old, fresh);
      return;
    }
    case REC.MESSAGE_APPENDED.label: {
      K.checkHead(st, REC.MESSAGE_APPENDED, label);
      const a = activityFor(cx, K.str(st));
      const id = K.str(st);
      const m = a >= 0 ? findMessage(w, a, id, -1) : -1;
      const n = K.seq(st);
      if (m < 0) {
        if (a >= 0) cx.anomalies.push(`дописывание в неизвестное сообщение ${id}`);
        for (let i = 0; i < n; i++) K.skip(st);
      } else {
        const list = w.M.chunks[m];
        const from = list.length;
        for (let i = 0; i < n; i++) list.push(readChunk(cx, m));
        if (n > 0) markTail(w, m, from, 0);
      }
      if (n >= 0) K.leave(st);
      K.leave(st);
      return;
    }
    case REC.MESSAGE_TEXT_EXTENDED.label: {
      // текстовый чанк `position` дописан в конец (склейка ядра, 1.15г) + чанки после него: лента дописывает хвост
      K.checkHead(st, REC.MESSAGE_TEXT_EXTENDED, label);
      const a = activityFor(cx, K.str(st));
      const id = K.str(st);
      const m = a >= 0 ? findMessage(w, a, id, -1) : -1;
      const k = K.int(st);
      const chunkId = K.str(st);
      const s = K.strRef(st);
      K.skip(st);                                            // дельта меты — зарезервировано
      const list = m >= 0 ? w.M.chunks[m] : null;
      const c = list && k >= 0 && k < list.length ? list[k] : -1;
      if (m < 0 || c < 0 || w.C.kind[c] !== CHUNK.TEXT) {
        if (a >= 0) cx.anomalies.push(m < 0 ? `дописывание текста в неизвестное сообщение ${id}` : `дописывание в не текстовый чанк №${k} сообщения ${id}`);
        K.skip(st);
      } else {
        const was = s >= 0 ? extendChunkText(w, c, st.u8, st.sOff[s], st.sLen[s]) : w.C.textLen[c];
        const renamed = w.C.id[c] !== chunkId;
        rekeyChunk(w, c, chunkId);
        const n = K.seq(st);
        const from = list.length;
        for (let i = 0; i < n; i++) list.push(readChunk(cx, m));
        if (n >= 0) K.leave(st);
        // хвост — с дописанного места; если текст не дописан, а только чанки — с первого нового
        if (renamed || (s >= 0 && st.sLen[s] > 0)) markTail(w, m, k, was);
        else if (n > 0) markTail(w, m, from, 0);
      }
      K.leave(st);
      return;
    }
    case REC.META_SET.label:
    case REC.META_DELETED.label: {
      const set = label === REC.META_SET.label;
      K.checkHead(st, set ? REC.META_SET : REC.META_DELETED, label);
      const carrierKind = K.str(st), carrier = K.str(st), area = K.str(st), name = K.str(st), owner = K.str(st);
      const value = set ? K.value(st) : undefined;
      K.leave(st);
      applyMeta(cx, carrierKind, carrier, area, name, owner, set, value);
      return;
    }
    default:
      applyGeneric(cx, label);
  }
}

function applyGeneric(cx, label) {
  const { w, st } = cx;
  switch (label) {
    case REC.GLOBAL_VAR.label:
    case REC.GLOBAL_SET.label: { const f = rewindGeneric(st); w.globals.set(f[1], f[2]); w.globalsDirty.add(f[1]); return; }
    case REC.GLOBAL_DELETED.label: { const f = rewindGeneric(st); w.globals.delete(f[1]); w.globalsDirty.add(f[1]); return; }
    case REC.MODULE_STATE.label: {
      const f = rewindGeneric(st);
      const name = f[1];
      // дерево файлов — своя модель, не общий словарь состояний модулей
      if (name === 'files') { applyFilesState(w.files, f[2], f[3]); return; }
      let s = w.modules.get(name);
      if (!s || f[2] === 'i') { s = { i: undefined, p: [] }; w.modules.set(name, s); }
      if (f[2] === 'i') s.i = f[3]; else s.p.push(f[3]);
      s.epoch = w.epoch;
      w.modulesDirty.add(name);
      return;
    }
    case REC.TOOL_STATE.label: {
      const f = rewindGeneric(st);
      let s = w.tools.get(f[1]);
      if (!s || f[2] === 'i') { s = { owner: f[4], i: undefined, p: [] }; w.tools.set(f[1], s); }
      if (f[2] === 'i') s.i = f[3]; else s.p.push(f[3]);
      s.epoch = w.epoch;
      return;
    }
    case REC.NOTIFICATION.label: {
      const f = rewindGeneric(st);
      addNotification(w, { time: f[1], level: f[2], code: f[3], source: f[4], payload: f[5], context: f[6], epoch: w.epoch });
      return;
    }
    case REC.PROCESS.label:
    case REC.PROCESS_APPEARED.label: {
      const f = rewindGeneric(st);
      w.processes.set(`${f[2]}:${f[4]}`, { mode: f[1], pid: f[2], name: f[3], startToken: f[4], parent: f[5], path: f[6], time: f[7] ?? null });
      return;
    }
    case REC.PROCESS_DISAPPEARED.label: { const f = rewindGeneric(st); w.processes.delete(`${f[2]}:${f[4]}`); return; }
    case REC.FACT.label: { const f = rewindGeneric(st); w.facts.set(f[1], { time: f[2], value: f[3] }); return; }
    case REC.KERNEL_STATE.label: { const f = rewindGeneric(st); w.kernelState = f[1]; return; }
    case REC.CHILD_FRAME.label: {
      // Вложенный кадр процессной комнаты (по id её оболочки у родителя): храним как есть, не применяем (миры детей
      // — следующий шаг).
      const f = rewindGeneric(st), C = REC.CHILD_FRAME.F;
      (w.childFrames || (w.childFrames = new Map())).set(String(f[C.room]),
        { kind: f[C.kind], number: f[C.number], base: f[C.base], bytes: f[C.bytes].slice() });
      return;
    }
    default: {
      // Незнакомая метка — данные: пропускаем поля. Знакомая и допустимая верхним уровнем, но без смысла для
      // модели (карточка родословной, лента вне активности) — тоже пропускаем. Знакомая не на своём месте
      // (тело после записей, второй заголовок, чанк) — ошибка формы.
      const known = BY_LABEL.has(label);
      if (known && !TOP_LEVEL.has(label)) throw frameError('shape', `запись 0x${label.toString(16)} не на своём месте`);
      if (known && (label === REC.BODY.label || label === REC.FRAME_HEADER.label))
        throw frameError('shape', `запись 0x${label.toString(16)} не на своём месте`);
      for (let i = 0; i < st.count; i++) K.skip(st);
      K.leave(st);
      if (known) cx.ignored++; else cx.unknown++;
    }
  }
}

function activityFor(cx, id) {
  const a = cx.w.byId.get(id);
  if (a === undefined) { cx.anomalies.push(`запись о неизвестной активности ${id}`); return -1; }
  return a;
}

function findMessage(w, a, id, except) {
  const m = w.msgById.get(id);
  if (m !== undefined && m !== except && w.M.act[m] === a) return m;
  // запасной путь: свежее сообщение уже заняло id в словаре — ищем в ленте
  for (const x of w.A.feed[a]) if (x !== except && w.M.id[x] === id) return x;
  return -1;
}

// --- активность -------------------------------------------------------------------------------------------------

function readActivityBody(cx) {
  const { w, st } = cx;
  const id = K.str(st);
  const a = upsertActivity(w, id);
  const A = w.A;
  A.kind[a] = KIND_BY_NAME[K.str(st)] || 0;
  A.emitterId[a] = K.str(st);
  A.roomId[a] = K.str(st);
  A.toolName[a] = K.str(st);
  A.owner[a] = K.str(st);
  A.args[a] = K.value(st);
  const launchCheck = K.bool(st);
  A.created[a] = K.micros(st);
  A.lineage[a] = readLineage(st);
  const isRoot = K.bool(st);
  A.meta[a] = readMeta(st);
  readFeed(cx, a);
  A.rootId[a] = K.str(st);
  A.isolation[a] = K.str(st);
  A.shellState[a] = K.str(st);
  A.flags[a] = AF.ALIVE | (isRoot ? AF.ROOT : 0) | (launchCheck ? AF.LAUNCH_CHECK : 0);
  link(w, a);
}

// Родословная — кортеж карточек 0x0103, от самого раннего предка в комнате к эмиттеру → [{ kind, id, room, toolName }]
function readLineage(st) {
  const n = K.seq(st);
  if (n < 0) return [];
  const out = [];
  for (let i = 0; i < n; i++) {
    K.enter(st, REC.LINEAGE_CARD);
    out.push({ kind: K.str(st), id: K.str(st), room: K.str(st), toolName: K.str(st) });
    K.leave(st);
  }
  K.leave(st);
  return out;
}

function readFeed(cx, a) {
  const { w, st } = cx;
  if (K.none(st)) return;
  K.enter(st, REC.FEED);
  w.A.feedGen[a] = K.int(st);
  const n = K.seq(st);
  const feed = w.A.feed[a];
  for (let i = 0; i < n; i++) feed.push(readMessage(cx, a));
  K.leave(st);
  K.leave(st);
}

// --- мета -------------------------------------------------------------------------------------------------------

function readMeta(st) {
  K.enter(st, REC.META);
  const n = K.seq(st);
  let map = null;
  for (let i = 0; i < n; i++) {
    if (K.seq(st) !== 4) throw frameError('shape', 'запись меты — четвёрка (область, имя, владелец, значение)');
    const area = K.str(st), name = K.str(st), owner = K.str(st);
    map = metaSet(map, area, name, owner, K.value(st));
    K.leave(st);
  }
  K.leave(st);
  K.leave(st);
  return map;
}

function applyMeta(cx, carrierKind, carrier, area, name, owner, set, value) {
  const { w } = cx;
  const key = metaKey(area, name, owner);
  const edit = (map) => {
    if (set) return metaSet(map, area, name, owner, value);
    if (map) { map.delete(key); if (map.size === 0) return null; }
    return map;
  };
  switch (carrierKind) {
    case 'activity': {
      const a = w.byId.get(carrier);
      if (a === undefined) { cx.anomalies.push(`мета неизвестной активности ${carrier}`); return; }
      w.A.meta[a] = edit(w.A.meta[a]);
      markAct(w, a, AD.ATTR);
      return;
    }
    case 'message': {
      const m = w.msgById.get(carrier);
      if (m === undefined) { cx.anomalies.push(`мета неизвестного сообщения ${carrier}`); return; }
      w.M.meta[m] = edit(w.M.meta[m]);
      markMsg(w, m, MD.META);
      return;
    }
    case 'chunk': {
      const list = w.chunksById.get(carrier);
      if (!list) { cx.anomalies.push(`мета неизвестного чанка ${carrier}`); return; }
      for (const c of list) { w.C.meta[c] = edit(w.C.meta[c]); markMsg(w, w.C.msg[c], MD.META); }
      return;
    }
    case 'module': {
      const map = edit(w.moduleMeta.get(carrier) || null);
      if (map) w.moduleMeta.set(carrier, map); else w.moduleMeta.delete(carrier);
      return;
    }
    default:
      cx.anomalies.push(`мета носителя незнакомого вида ${carrierKind}`);
  }
}

// --- сообщение и чанки ------------------------------------------------------------------------------------------

function readMessage(cx, a) {
  const { w, st } = cx;
  K.enter(st, REC.MESSAGE);
  const m = allocMessage(w, a, K.str(st));
  const M = w.M;
  M.authorKind[m] = AUTHOR_BY_NAME[K.str(st)] ?? 0;
  const author = K.value(st);
  M.author[m] = author === null ? null : String(author);
  M.time[m] = K.micros(st);
  M.gen[m] = K.int(st);
  M.meta[m] = readMeta(st);
  const n = K.seq(st);
  const list = M.chunks[m];
  for (let i = 0; i < n; i++) list.push(readChunk(cx, m));
  K.leave(st);
  K.leave(st);
  return m;
}

function readChunk(cx, m) {
  const { w, st } = cx;
  const label = K.recordHead(st);
  switch (label) {
    case REC.TEXT_CHUNK.label: {
      K.checkHead(st, REC.TEXT_CHUNK, label);
      const c = allocChunk(w, m, CHUNK.TEXT, K.str(st));
      w.C.hint[c] = K.str(st);
      w.C.ext[c] = K.str(st);
      const s = K.strRef(st);
      if (s >= 0) setChunkText(w, c, st.u8, st.sOff[s], st.sLen[s]);
      w.C.meta[c] = readMeta(st);
      K.leave(st);
      return c;
    }
    case REC.BINARY_CHUNK_BODY_REF.label:
    case REC.BINARY_CHUNK_INLINE.label:
    case REC.BINARY_CHUNK_FILE.label: {
      const d = label === REC.BINARY_CHUNK_BODY_REF.label ? REC.BINARY_CHUNK_BODY_REF
        : label === REC.BINARY_CHUNK_INLINE.label ? REC.BINARY_CHUNK_INLINE : REC.BINARY_CHUNK_FILE;
      K.checkHead(st, d, label);
      const c = allocChunk(w, m, CHUNK.BINARY, K.str(st));
      const C = w.C;
      C.hint[c] = K.str(st);
      C.ext[c] = K.str(st);
      C.size[c] = K.int(st);
      let body;
      if (d === REC.BINARY_CHUNK_BODY_REF) {
        const number = K.int(st);
        body = cx.bodies[number];
        if (body === undefined || number < 1) throw frameError('dangling-body', `ссылка на тело №${number}, которого нет в кадре`);
      } else if (d === REC.BINARY_CHUNK_INLINE) {
        body = addBody(w, { form: 'bytes', size: C.size[c], data: K.bytes(st), token: null, head: null, info: null });
      } else {
        const info = [K.str(st), K.str(st), K.int(st), K.int(st), K.value(st), K.int(st)];
        body = addBody(w, { form: 'file', size: C.size[c], token: null, head: null, info });
      }
      C.body[c] = body;
      refBody(w, body);
      C.meta[c] = readMeta(st);
      K.leave(st);
      return c;
    }
    case REC.SHARED_OBJECT.label:
    case REC.OBJECT_LINK.label:
      // Общий объект внутри сообщения возможен только если один чанк встречен дважды в одном обходе укладки —
      // ядро укладывает каждый чанк своим обходом, так что это сбой потока.
      throw frameError('shape', 'общий объект (0x0010/0x0011) на месте чанка');
    default:
      throw frameError('shape', `на месте чанка запись 0x${label.toString(16)}`);
  }
}

// Изменение сообщения (конечный вид): содержимое свежего переезжает в старый слот — слот и позиция в ленте
// сохраняются. Если изменение — продолжение последнего текстового чанка (так ядро шлёт стриминг со склейкой,
// concatenate=True), отметка — «хвост», чтобы лента дописала только новое.
function adopt(w, old, fresh) {
  const M = w.M, C = w.C;
  const before = M.chunks[old], after = M.chunks[fresh];
  const tail = tailOf(w, before, after);
  freeChunks(w, old);
  M.chunks[old] = after;
  for (const c of after) C.msg[c] = old;
  M.chunks[fresh] = [];
  M.authorKind[old] = M.authorKind[fresh];
  M.author[old] = M.author[fresh];
  M.time[old] = M.time[fresh];
  M.gen[old] = M.gen[fresh];
  M.meta[old] = M.meta[fresh];
  freeMessage(w, fresh, true);              // словарь id указывает на старый слот (allocMessage не перебил)
  if (tail) markTail(w, old, tail[0], tail[1]);
  else markMsg(w, old, MD.CONTENT);
}

// Совпадает ли всё «до» с началом «после»? → [индекс чанка, байт] начала нового | null.
function tailOf(w, before, after) {
  if (after.length < before.length || before.length === 0) return null;
  const C = w.C, u8 = w.arena.u8;
  for (let i = 0; i < before.length; i++) {
    const b = before[i], a = after[i];
    if (C.kind[b] !== C.kind[a] || C.id[b] !== C.id[a]) return null;
    if (C.kind[b] !== CHUNK.TEXT) { if (C.body[b] !== C.body[a]) return null; continue; }
    const lb = C.textLen[b], la = C.textLen[a];
    const last = i === before.length - 1;
    if (last ? la < lb : la !== lb) return null;
    const ob = C.textOff[b], oa = C.textOff[a];
    for (let k = 0; k < lb; k++) if (u8[ob + k] !== u8[oa + k]) return null;
    if (last) {
      if (la > lb) return [i, lb];
      return after.length > before.length ? [before.length, 0] : null;
    }
  }
  return after.length > before.length ? [before.length, 0] : null;
}
