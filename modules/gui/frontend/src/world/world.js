// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Модель мира (контур 1, живёт в воркере). Полная картина присланного мира: активности, ленты, сообщения,
// чанки (текст — в арене байтами), тела бинарных чанков, мета, глобальные, состояния модулей и тулов,
// оповещения, процессы, факты. Плюс узелки — следы умерших активностей, которые есть только у фронтенда.
//
// Модель не знает ни о DOM, ни о кадрах: её меняют операции ниже, а их зовёт применитель кадра (apply.js).
// Что изменилось с прошлого раза — отметки «грязного» (takeChanges).

import { createTable, alloc, release, reserveSlots } from './table.js';
import { createFiles, applyFilesI } from './files.js';
import { T } from '../stream/codec078/format.js';
import { createArena, put, drop, text as arenaText, wantsCompact, compact } from './arena.js';

export const KIND = Object.freeze({ AGENT: 1, TOOL: 2, ROOM: 3 });
export const KIND_BY_NAME = Object.freeze({ agent: KIND.AGENT, tool: KIND.TOOL, room: KIND.ROOM });

// Флаги активности.
// FADING — узелок дотаял и гаснет на экране (шаг 1 растворения): запись и лента живы до «тело освобождено» (freeGhost).
export const AF = Object.freeze({ ALIVE: 1, ROOT: 2, LAUNCH_CHECK: 4, FADING: 8 });

// Отметки «грязного» активности.
export const AD = Object.freeze({
  NEW: 1,       // появилась в модели (рождение, I-кадр, оживление узелка)
  DIED: 2,      // умерла в системе — стала узелком
  ATTR: 4,      // поля или мета
  FEED: 8,      // лента: состав или содержимое сообщений (подробности — в отметках сообщений)
  FEED_RESET: 16, // лента собрана заново целиком (I-кадр): отметок сообщений нет, читать всю ленту
});

// Отметки сообщения.
export const MD = Object.freeze({
  NEW: 1,       // новое в ленте
  CONTENT: 2,   // содержимое заменено целиком
  TAIL: 4,      // дописано: всё до (tailChunk, tailByte) не менялось
  META: 8,
});

export const CHUNK = Object.freeze({ TEXT: 1, BINARY: 2 });
export const BODY = Object.freeze({ HERE: 1, DEFERRED: 2, FILE: 3, FETCHING: 4, FAILED: 5 });
export const AUTHOR = Object.freeze({ NONE: 0, ACTIVITY: 1, SERVICE: 2 });
export const AUTHOR_BY_NAME = Object.freeze({ none: AUTHOR.NONE, activity: AUTHOR.ACTIVITY, service: AUTHOR.SERVICE });

// Растворение узелка — в два шага (Д-26):
//   1) узелок без держателей ждёт GHOST_FADE_MS и помечается FADING — граф начинает гасить бусину, запись и лента живы
//      (меню, история во вкладке работают, пока бусину видно);
//   2) граф сообщил «тело освобождено» → freeGhost → узелок уходит из модели (dissolve, gone).
// Страховка: «освобождено» не пришло за GHOST_FREE_MS (нет графа, событие потерялось) — уходит сам.
export const GHOST_FADE_MS = 4000;
export const GHOST_FREE_MS = 15000;
const NOTIFICATIONS_KEEP = 2000;

export function createWorld() {
  const w = {
    A: createTable('activities', {
      flags: Uint8Array, kind: Uint8Array, dirty: Uint8Array,
      emitter: Int32Array, room: Int32Array, root: Int32Array,
      holds: Uint32Array,      // сколько существующих (живых или узелков) активностей держат эту как эмиттера/комнату
      created: Float64Array,   // мкс эпохи
      fadeFrom: Float64Array,  // мс (часы воркера), когда узелок остался без держателей; 0 — не тает
      feedGen: Float64Array,   // поколение ленты от ядра
    }, ['id', 'emitterId', 'roomId', 'rootId', 'toolName', 'owner', 'isolation', 'shellState', 'args', 'lineage', 'meta',
      'feed']),
    M: createTable('messages', {
      act: Int32Array, dirty: Uint8Array, authorKind: Uint8Array,
      time: Float64Array, gen: Float64Array,
      tailChunk: Uint32Array, tailByte: Uint32Array,
    }, ['id', 'author', 'meta', 'chunks']),
    C: createTable('chunks', {
      msg: Int32Array, kind: Uint8Array,
      textOff: Uint32Array, textLen: Uint32Array,
      size: Float64Array, body: Int32Array,
    }, ['id', 'hint', 'ext', 'meta']),
    B: createTable('bodies', { state: Uint8Array, refs: Uint32Array, size: Float64Array },
      ['token', 'data', 'head', 'info']),
    arena: createArena(),
    byId: new Map(),            // id активности → слот
    msgById: new Map(),         // id сообщения → слот (id сообщений уникальны в системе)
    chunksById: new Map(),      // id чанка → [слоты] (один чанк может лежать в нескольких сообщениях)
    bodyByToken: new Map(),     // знак отложенного тела → слот тела
    globals: new Map(),
    globalsDirty: new Set(),    // имена глобальных, изменившихся с прошлого takeChanges
    modulesDirty: new Set(),    // имена модулей, чьё состояние в кадре изменилось с прошлого takeChanges
    modulesReset: false,        // после I-кадра — отдать состояния модулей целиком
    globalsReset: false,        // был I-кадр: глобальные заданы заново целиком
    modules: new Map(),         // имя модуля → {i: значение | undefined, p: [значения после i]}
    files: createFiles(),       // дерево файлов из состояния модуля files (files.js; в modules не идёт)
    moduleMeta: new Map(),      // имя модуля → Map ключ меты → значение
    tools: new Map(),           // id активности тула → {owner, i, p: []}
    facts: new Map(),
    processes: new Map(),       // `${pid}:${жетон}` → {mode, pid, name, startToken, parent, path, time}
    kernelState: null,
    notifications: [],
    // отметки
    epoch: 0,                   // номер применения (кадра)
    resets: 0,                  // сколько было I-кадров
    dirtyActs: [], dirtyMsgs: [],
    goneActs: [],               // [{slot, sgen, id}] — слоты, ушедшие из модели (узелок растворился / замещение)
    goneMsgs: [],               // [{slot, sgen, act}]
    fading: new Set(),          // узелки-кандидаты на таяние (holds == 0)
    going: new Map(),           // слот → мс начала шага 1 (FADING): гаснут на экране, ждут freeGhost
    waiting: new Map(),         // id активности → [[слот, поколение слота, поле]] — ссылки, ждущие адресата
    unseen: null,               // во время I-кадра: живые слоты, ещё не встреченные в нём
    frame: null,                // последний применённый кадр: {kind, number, world, epoch, contextId}
    newNotes: [],               // оповещения с прошлого takeChanges
  };
  return w;
}

// Архивный I/P загружается отдельно. От уже показанной модели берём только адреса активностей.
export function archiveWorld({ slots, generations, resets }) {
  const w = createWorld();
  w.archiveSlots = new Map([...slots.values()].map(item => [item.id, item]));
  reserveSlots(w.A, generations, slots);
  w.resets = resets;
  return w;
}

export function finishArchiveWorld(w) {
  const slots = w.archiveSlots;
  if (!slots) return;
  for (const { id, slot, sgen } of slots.values()) {
    w.goneActs.push({ id, slot, sgen });
    w.A.sgen[slot]++;
    w.A.free.push(slot);
  }
  w.archiveSlots = null;
}

function allocActivity(w, id) {
  const reserved = w.archiveSlots?.get(id);
  if (reserved) w.archiveSlots.delete(id);
  return alloc(w.A, reserved?.slot);
}

// --- отметки ----------------------------------------------------------------------------------------------------

export function markAct(w, a, flag) {
  const A = w.A;
  if (A.dirty[a] === 0) w.dirtyActs.push(a);
  A.dirty[a] |= flag;
}

export function markMsg(w, m, flag) {
  const M = w.M;
  if (M.dirty[m] === 0) w.dirtyMsgs.push(m);
  M.dirty[m] |= flag;
  markAct(w, M.act[m], AD.FEED);
}

// Отметить «дописано с позиции» (минимум по окну).
export function markTail(w, m, chunkIndex, byte) {
  const M = w.M;
  if (M.dirty[m] & MD.TAIL) {
    if (chunkIndex < M.tailChunk[m] || (chunkIndex === M.tailChunk[m] && byte < M.tailByte[m])) {
      M.tailChunk[m] = chunkIndex; M.tailByte[m] = byte;
    }
  } else { M.tailChunk[m] = chunkIndex; M.tailByte[m] = byte; }
  markMsg(w, m, MD.TAIL);
}

// Изменения глобальных переменных: целиком после I-кадра, иначе — изменённые имена.
function takeGlobals(w) {
  if (!w.globalsReset && w.globalsDirty.size === 0) return null;
  const reset = w.globalsReset;
  const names = reset ? [...w.globals.keys()] : [...w.globalsDirty];
  const set = [], deleted = [];
  for (const n of names) { if (w.globals.has(n)) set.push([n, w.globals.get(n)]); else deleted.push(n); }
  w.globalsReset = false;
  w.globalsDirty.clear();
  return { reset, set, deleted };
}

// Состояние модуля в кадре для главного потока: последнее значение (P поверх I), словари 078 — обычными объектами.
// Смысл значения — дело модуля; фронтенду нужно состояние своего модуля gui (язык ядра после перезапуска и т.п.).
export function plainValue(v) {
  if (Array.isArray(v)) return v.map(plainValue);
  if (v && typeof v === 'object' && v.t === T.DICT) { const o = {}; v.keys.forEach((k, i) => { o[String(k)] = plainValue(v.values[i]); }); return o; }
  return v;
}

// frames — кадры состояния модуля как есть, для тех, кто складывает итог сам (вкладки модулей): после нового I —
// { reset: true, i, p: все P после него }, дальше — { reset: false, p: только новые P }. sentP — сколько P уже отдано.
function takeModules(w) {
  if (!w.modulesReset && w.modulesDirty.size === 0) return null;
  const reset = w.modulesReset;
  const names = reset ? [...w.modules.keys()] : [...w.modulesDirty];
  const set = [], frames = [];
  for (const n of names) {
    const s = w.modules.get(n);
    if (!s) continue;
    set.push([n, plainValue(s.p.length ? s.p[s.p.length - 1] : s.i)]);
    const fresh = reset || s.sentP === undefined;
    frames.push([n, { reset: fresh, i: fresh ? plainValue(s.i) : undefined, p: s.p.slice(fresh ? 0 : s.sentP).map(plainValue) }]);
    s.sentP = s.p.length;
  }
  w.modulesReset = false;
  w.modulesDirty.clear();
  return { reset, set, frames };
}

// Забрать накопленное и сбросить. Потребитель один (мост к главному потоку). modulesFrom — мир, из которого брать
// состояния модулей (окно показывает мир модуля: пульты модулей — по живому миру, world/core.js).
export function takeChanges(w, modulesFrom = w) {
  const out = {
    epoch: w.epoch, resets: w.resets,
    acts: [...new Set(w.dirtyActs)].filter((a) => w.A.used[a]), msgs: [...new Set(w.dirtyMsgs)].filter((m) => w.M.used[m]),
    goneActs: w.goneActs, goneMsgs: w.goneMsgs,
    notifications: w.newNotes,
    globals: takeGlobals(w),
    modules: takeModules(modulesFrom),
  };
  // Флаги снимаем после копирования списков: потребитель читает их через w.A.dirty / w.M.dirty — поэтому отдаём копии.
  out.actFlags = out.acts.map((a) => w.A.dirty[a]);
  out.msgFlags = out.msgs.map((m) => w.M.dirty[m]);
  for (const a of w.dirtyActs) w.A.dirty[a] = 0;
  for (const m of w.dirtyMsgs) w.M.dirty[m] = 0;
  w.dirtyActs = []; w.dirtyMsgs = []; w.goneActs = []; w.goneMsgs = [];
  w.newNotes = [];
  return out;
}

// --- активности -------------------------------------------------------------------------------------------------

// Активность в модели по id. В I-кадре активность с тем же id — та же активность, живая она у нас или узелок:
// слот сохраняется (граф не теряет ноду), поля, флаги и лента перезаписываются присланным, таяние узелка
// снимается (умрёт снова в этом же кадре или следующем — растает заново). Узелок здесь — не только оживление в
// системе: I-кадр «назад во времени» (опорный кадр раньше нашего мира) присылает уже умершую у нас активность ещё
// живой, а следующие P снова её убивают. Замена слотом рвала эту цепочку: граф растворял и рождал заново всю ветку
// (тело, ребро, потомков) — укладка на такт видела оба тела, и мир прыгал вбок (Б-18). Расхождение
// «тело в графе мёртвое / тает, а модель жива» разрешает привязка графа (graph-binding.js, перерождение тела).
// Вне I-кадра id, занятый узелком, — оживление: полная замена (новый слот, новое поколение; зомби с остатками
// яркости и флагов быть не может). Живая с тем же id в P-кадре — сбой потока: тоже замена, чтобы модель осталась
// верной присланному.
export function upsertActivity(w, id) {
  const old = w.byId.get(id);
  if (old !== undefined) {
    const A = w.A;
    const same = w.unseen && ((A.flags[old] & AF.ALIVE) ? w.unseen.has(old) : true);
    if (same) {
      w.unseen.delete(old);
      for (const m of A.feed[old]) freeMessage(w, m, true);
      A.feed[old] = [];
      A.fadeFrom[old] = 0;
      w.fading.delete(old);
      w.going.delete(old);
      markAct(w, old, AD.ATTR | AD.FEED_RESET);
      return old;
    }
    dissolve(w, old);
  }
  const a = allocActivity(w, id);
  const A = w.A;
  A.id[a] = id;
  A.flags[a] = AF.ALIVE;
  A.emitter[a] = -1; A.room[a] = -1; A.root[a] = -1;
  A.feed[a] = [];
  w.byId.set(id, a);
  markAct(w, a, AD.NEW);
  return a;
}

// Ссылки активности на другие (эмиттер, комната, корневая у комнаты) — по id. Если адресата нет в модели,
// ссылка ждёт в w.waiting и разрешается, когда активность с таким id появится (порядок в I-кадре, оживление
// узелка). Адресат вне присланного мира не появится никогда — ребра нет, и это нормально (1.4а).
const REF_EMITTER = 0, REF_ROOM = 1, REF_ROOT = 2;

export function link(w, a) {
  const A = w.A;
  resolveRef(w, a, REF_EMITTER, A.emitterId[a]);
  resolveRef(w, a, REF_ROOM, A.roomId[a]);
  resolveRef(w, a, REF_ROOT, A.rootId[a]);
  // Те, кто ждал эту активность.
  const waiters = w.waiting.get(A.id[a]);
  if (waiters) {
    w.waiting.delete(A.id[a]);
    for (const [slot, sgen, field] of waiters) {
      if (A.used[slot] && A.sgen[slot] === sgen) setRef(w, slot, field, a);
    }
  }
}

function resolveRef(w, a, field, id) {
  if (id === null || laneOf(w, field)[a] >= 0) return;
  const target = w.byId.get(id);
  if (target !== undefined && target !== a) { setRef(w, a, field, target); return; }
  const list = w.waiting.get(id);
  const entry = [a, w.A.sgen[a], field];
  if (list) list.push(entry); else w.waiting.set(id, [entry]);
}

function laneOf(w, field) {
  return field === REF_EMITTER ? w.A.emitter : field === REF_ROOM ? w.A.room : w.A.root;
}

// Держание: активность держит эмиттера и комнату (узелок с держателями не тает). Корневая — не держание.
function setRef(w, a, field, target) {
  const A = w.A;
  laneOf(w, field)[a] = target;
  if (field === REF_EMITTER) { hold(w, target); if (A.room[a] === target) unhold(w, target); }
  else if (field === REF_ROOM && A.emitter[a] !== target) hold(w, target);
  markAct(w, a, AD.ATTR);
}

function hold(w, a) {
  w.A.holds[a]++;
  if (w.fading.has(a)) { w.fading.delete(a); w.A.fadeFrom[a] = 0; }
}

function unhold(w, a) {
  const A = w.A;
  A.holds[a]--;
  if (A.holds[a] === 0 && !(A.flags[a] & (AF.ALIVE | AF.FADING))) w.fading.add(a);   // гаснущий уже идёт к шагу 2
}

// Предки по родословной (владелец, 16.10.2026: граф показывает, что реально было, со всеми промежуточными предками).
// Эмиттера активности нет в модели, но он есть в её родословной: ядро помнит всех предков в комнате, и умерших
// (агента рождает тул create_agent, тул давно кончился). Недостающих предков модель заводит узелками по карточкам
// родословной — от ближайшего (последняя карточка — сам эмиттер) вверх, пока не встретится известный: живой родитель
// или уже узелок. Дальше всё штатно: дети держат узелки, граф и дерево показывают цепочку, узелки тают, когда уйдёт
// последний потомок; придёт настоящая запись предка — узелок замещается ей (upsertActivity).
// Зовётся в конце применения кадра: в I-кадре эмиттер может прийти позже ребёнка. → сколько узелков заведено.
export function lineageGhosts(w) {
  if (w.waiting.size === 0) return 0;
  const A = w.A;
  let n = 0;
  for (const [id, list] of [...w.waiting]) {
    if (w.byId.has(id)) continue;
    for (const [slot, sgen, field] of list) {
      if (field !== REF_EMITTER || !A.used[slot] || A.sgen[slot] !== sgen) continue;
      const cards = A.lineage[slot];
      if (!Array.isArray(cards) || !cards.length || cards[cards.length - 1].id !== id) continue;
      n += ghostChain(w, cards, A.created[slot]);
      break;              // цепочка заведена; остальные ждавшие этого id разрешились при её связывании
    }
  }
  return n;
}

function ghostChain(w, cards, created) {
  const A = w.A;
  let n = 0;
  for (let k = cards.length - 1; k >= 0 && !w.byId.has(cards[k].id); k--) {
    const c = cards[k];
    const g = allocActivity(w, c.id);
    A.id[g] = c.id;
    A.kind[g] = KIND_BY_NAME[c.kind] || 0;
    A.toolName[g] = c.toolName;
    A.emitterId[g] = k > 0 ? cards[k - 1].id : null;
    A.roomId[g] = c.room;
    A.lineage[g] = cards.slice(0, k);
    A.created[g] = created;           // времени рождения в карточке нет: не позже потомка
    A.flags[g] = 0;                   // узелок: в системе этой активности уже нет
    A.emitter[g] = -1; A.room[g] = -1; A.root[g] = -1;
    A.feed[g] = [];
    w.byId.set(c.id, g);
    markAct(w, g, AD.NEW);
    link(w, g);                       // ждавшие его (ребёнок) держат его; его эмиттер — следующая карточка
    n++;
  }
  return n;
}

// Смерть в системе: активность становится узелком. Лента остаётся (архив).
export function killActivity(w, a) {
  const A = w.A;
  if (!(A.flags[a] & AF.ALIVE)) return;
  A.flags[a] &= ~AF.ALIVE;
  markAct(w, a, AD.DIED);
  if (A.holds[a] === 0) w.fading.add(a);
}

// Уход из модели совсем: растворение узелка, замещение при оживлении, I-кадр.
export function dissolve(w, a) {
  const A = w.A;
  for (const m of A.feed[a] || []) freeMessage(w, m, true);
  if (A.emitter[a] >= 0) unhold(w, A.emitter[a]);
  if (A.room[a] >= 0 && A.room[a] !== A.emitter[a]) unhold(w, A.room[a]);
  // Те, кто держался за неё, держаться больше не за что: ссылки обнуляем (ребро пропадает) — ссылки снова ждут id:
  // оживи активность (новый слот) — рёбра восстановятся. Обход всех слотов — только если на неё есть ссылки: держатели
  // (holds > 0) или это корневая (на неё ссылается комната). Обычное растворение узелка (holds == 0) — без обхода.
  for (let i = 0; (A.holds[a] > 0 || (A.flags[a] & AF.ROOT)) && i < A.top; i++) {
    if (!A.used[i] || i === a) continue;
    if (A.emitter[i] === a) { A.emitter[i] = -1; resolveRef(w, i, REF_EMITTER, A.emitterId[i]); markAct(w, i, AD.ATTR); }
    if (A.room[i] === a) { A.room[i] = -1; resolveRef(w, i, REF_ROOM, A.roomId[i]); markAct(w, i, AD.ATTR); }
    if (A.root[i] === a) { A.root[i] = -1; resolveRef(w, i, REF_ROOT, A.rootId[i]); markAct(w, i, AD.ATTR); }
  }
  for (const id of [A.emitterId[a], A.roomId[a], A.rootId[a]]) {
    const list = id !== null ? w.waiting.get(id) : null;
    if (!list) continue;
    const rest = list.filter((e) => e[0] !== a);
    if (rest.length) w.waiting.set(id, rest); else w.waiting.delete(id);
  }
  w.byId.delete(A.id[a]);
  w.fading.delete(a);
  w.going.delete(a);
  w.goneActs.push({ slot: a, sgen: A.sgen[a], id: A.id[a] });
  A.dirty[a] = 0;
  release(A, a);
}

// Таяние узелков: тот, кто остался без держателей, через GHOST_FADE_MS начинает гаснуть (шаг 1), а ушедший с экрана
// (freeGhost) или не дождавшийся за GHOST_FREE_MS — растворяется (шаг 2). Каскад получается сам: растворился кончик —
// его эмиттер потерял держателя и начинает таять. → число перемен (пометки + растворения).
export function sweepGhosts(w, nowMs) {
  if (w.fading.size === 0 && w.going.size === 0) return 0;
  const A = w.A;
  let n = 0;
  for (const a of [...w.fading]) {
    if (A.fadeFrom[a] === 0) { A.fadeFrom[a] = nowMs; continue; }
    if (nowMs - A.fadeFrom[a] >= GHOST_FADE_MS) {
      w.fading.delete(a);
      A.flags[a] |= AF.FADING;
      w.going.set(a, nowMs);
      markAct(w, a, AD.ATTR);
      n++;
    }
  }
  for (const [a, t] of [...w.going]) if (nowMs - t >= GHOST_FREE_MS) { dissolve(w, a); n++; }
  return n;
}

// Шаг 2: граф погасил бусину и освободил тело. Слот и поколение — чтобы не задеть ожившую активность с тем же id.
// → растворён ли.
export function freeGhost(w, slot, sgen) {
  const A = w.A;
  if (!(slot >= 0 && slot < A.top && A.used[slot] && A.sgen[slot] === sgen && (A.flags[slot] & AF.FADING))) return false;
  dissolve(w, slot);
  return true;
}

export function nextGhostDueMs(w, nowMs) {
  if (w.fading.size === 0 && w.going.size === 0) return Infinity;
  let due = Infinity;
  for (const a of w.fading) {
    const f = w.A.fadeFrom[a];
    due = Math.min(due, f === 0 ? 0 : f + GHOST_FADE_MS - nowMs);
  }
  for (const t of w.going.values()) due = Math.min(due, t + GHOST_FREE_MS - nowMs);
  return Math.max(0, due);
}

// I-кадр: живой мир замещается целиком. Живые, что есть и в новом кадре, сохраняют слот (upsertActivity);
// живые, которых в новом кадре нет, уходят без узелка: исчезновение из присланного мира — не смерть (бекенд решает,
// что слать). Узелки остаются — их нет в системе, они только наши.
export function beginReset(w) {
  w.resets++;
  const A = w.A;
  w.unseen = new Set();
  for (let a = 0; a < A.top; a++) if (A.used[a] && (A.flags[a] & AF.ALIVE)) w.unseen.add(a);
  w.globals.clear(); w.globalsReset = true; w.globalsDirty.clear(); w.modules.clear(); w.modulesReset = true; w.modulesDirty.clear(); w.moduleMeta.clear(); w.tools.clear(); w.facts.clear(); w.processes.clear();
  w.kernelState = null;
  applyFilesI(w.files, null);   // I-кадр без дерева — дерева нет; с деревом — запись files 'i' зальёт его заново
}

export function endReset(w) {
  for (const a of w.unseen) if (w.A.used[a]) dissolve(w, a);
  w.unseen = null;
}

// --- сообщения и чанки ------------------------------------------------------------------------------------------

export function allocMessage(w, a, id) {
  const m = alloc(w.M);
  const M = w.M;
  M.act[m] = a;
  M.id[m] = id;
  M.chunks[m] = [];
  if (id !== null && !w.msgById.has(id)) w.msgById.set(id, m);   // повтор id (изменение) не перебивает живое
  return m;
}

export function freeChunks(w, m) {
  const list = w.M.chunks[m];
  for (const c of list) freeChunk(w, c);
  list.length = 0;
}

// quiet — без записи в goneMsgs (лента собирается заново целиком, потребитель и так перечитает её).
export function freeMessage(w, m, quiet = false) {
  const M = w.M;
  freeChunks(w, m);
  if (M.id[m] !== null && w.msgById.get(M.id[m]) === m) w.msgById.delete(M.id[m]);
  if (!quiet) w.goneMsgs.push({ slot: m, sgen: M.sgen[m], act: M.act[m], id: M.id[m] });
  M.dirty[m] = 0;
  release(M, m);
}

// Сообщение в ленту на позицию (−1 — в конец).
export function placeMessage(w, a, m, position) {
  const feed = w.A.feed[a];
  if (position < 0 || position >= feed.length) feed.push(m);
  else feed.splice(position, 0, m);
  markMsg(w, m, MD.NEW);
}

export function removeMessage(w, a, id) {
  const m = w.msgById.get(id);
  if (m === undefined || w.M.act[m] !== a) return false;
  const feed = w.A.feed[a];
  const at = feed.indexOf(m);
  if (at >= 0) feed.splice(at, 1);
  freeMessage(w, m);
  markAct(w, a, AD.FEED);
  return true;
}

export function allocChunk(w, m, kind, id) {
  const c = alloc(w.C);
  const C = w.C;
  C.msg[c] = m; C.kind[c] = kind; C.id[c] = id; C.body[c] = -1;
  if (id !== null) {
    const list = w.chunksById.get(id);
    if (list) list.push(c); else w.chunksById.set(id, [c]);
  }
  return c;
}

export function setChunkText(w, c, src, off, len) {
  const C = w.C;
  C.textOff[c] = put(w.arena, src, off, len);
  C.textLen[c] = len;
  C.size[c] = len;
}

// Дописать текст чанка в конец (запись кадра 0x021D, склейка ядра): прежние байты + добавка из src → новое место в
// арене, прежнее — в мусор арены. → длина прежнего текста (байт), с неё начинается новое.
export function extendChunkText(w, c, src, off, len) {
  const C = w.C, a = w.arena, was = C.textLen[c];
  const buf = new Uint8Array(was + len);
  buf.set(a.u8.subarray(C.textOff[c], C.textOff[c] + was), 0);
  buf.set(src.subarray(off, off + len), was);
  drop(a, was);
  C.textOff[c] = put(a, buf, 0, buf.length);
  C.textLen[c] = buf.length;
  C.size[c] = buf.length;
  return was;
}

// Сменить id чанка (дописанный текстовый чанк — новый чанк ядра; null — id ещё не выдан) — с поправкой указателя по id.
export function rekeyChunk(w, c, id) {
  const C = w.C, old = C.id[c];
  if (old === id) return;
  if (old !== null) {
    const list = w.chunksById.get(old);
    if (list) { const i = list.indexOf(c); if (i >= 0) list.splice(i, 1); if (!list.length) w.chunksById.delete(old); }
  }
  C.id[c] = id;
  if (id !== null) { const list = w.chunksById.get(id); if (list) list.push(c); else w.chunksById.set(id, [c]); }
}

function freeChunk(w, c) {
  const C = w.C;
  if (C.kind[c] === CHUNK.TEXT) drop(w.arena, C.textLen[c]);
  if (C.body[c] >= 0) unrefBody(w, C.body[c]);
  if (C.id[c] !== null) {
    const list = w.chunksById.get(C.id[c]);
    const i = list ? list.indexOf(c) : -1;
    if (i >= 0) list.splice(i, 1);
    if (list && list.length === 0) w.chunksById.delete(C.id[c]);
  }
  release(C, c);
}

export function chunkText(w, c) {
  return arenaText(w.arena, w.C.textOff[c], w.C.textLen[c]);
}

// Уплотнение арены, когда мусора больше половины.
export function maybeCompact(w) {
  if (!wantsCompact(w.arena)) return false;
  const C = w.C;
  compact(w.arena, (visit) => {
    for (let c = 0; c < C.top; c++) if (C.used[c] && C.kind[c] === CHUNK.TEXT) C.textOff[c] = visit(C.textOff[c], C.textLen[c]);
  });
  return true;
}

// --- тела -------------------------------------------------------------------------------------------------------

// Тело из записи кадра: b — {form, size, data?, token?, head?, info}. Отложенное тело с известным знаком
// переиспользует слот (одно тело — много чанков); байты копируются из буфера кадра (буфер кадра живёт один кадр).
export function addBody(w, b) {
  const B = w.B;
  if (b.token != null) {
    const known = w.bodyByToken.get(b.token);
    if (known !== undefined) return known;
  }
  const s = alloc(B);
  B.size[s] = b.size;
  B.info[s] = b.info;
  if (b.form === 'bytes') { B.state[s] = BODY.HERE; B.data[s] = b.data.slice(); }
  else if (b.form === 'file') B.state[s] = BODY.FILE;
  else {
    B.state[s] = BODY.DEFERRED;
    B.token[s] = b.token;
    B.head[s] = b.head ? b.head.slice() : null;
    w.bodyByToken.set(b.token, s);
  }
  return s;
}

export function refBody(w, s) { w.B.refs[s]++; }

export function unrefBody(w, s) {
  const B = w.B;
  if (--B.refs[s] > 0) return;
  if (B.token[s] !== null && w.bodyByToken.get(B.token[s]) === s) w.bodyByToken.delete(B.token[s]);
  release(B, s);
}

// --- мета -------------------------------------------------------------------------------------------------------

export const metaKey = (area, name, owner) => `${area}\u0000${name}\u0000${owner ?? ''}`;

/* Записи скоупа ключа меты (спецификация кадра, «значение ключа меты в кадре — хранилище как есть»; решение
   архитектора 28.10): у ключа, который держат скоупы, в кадре список, где записи скоупа — словари с меткой
   'kernel.scope' = true, а кроме них не больше одного элемента — само значение. Записи — данные ядра: интерфейс, как и
   модуль, видит значение без них; ключ только со скоупами — «нет». Метка — единственный признак: список словарей без
   неё — обычное значение. → { has, value } */
const SCOPE_MARK = 'kernel.scope';

function isScopeRecord(v) {
  if (!v || v.t !== T.DICT) return false;
  const i = v.keys.indexOf(SCOPE_MARK);
  return i >= 0 && v.values[i] === true;
}

export function metaValueOf(raw) {
  if (!Array.isArray(raw) || !raw.some(isScopeRecord)) return { has: true, value: raw };
  const rest = raw.filter((v) => !isScopeRecord(v));
  return rest.length ? { has: true, value: rest[0] } : { has: false, value: undefined };
}

export function metaSet(map, area, name, owner, raw) {
  const { has, value } = metaValueOf(raw);
  const key = metaKey(area, name, owner);
  if (!has) {
    if (map) { map.delete(key); if (map.size === 0) return null; }
    return map;
  }
  const m = map || new Map();
  m.set(key, { area, name, owner, value });
  return m;
}

// --- оповещения -------------------------------------------------------------------------------------------------

export function addNotification(w, n) {
  w.notifications.push(n);
  w.newNotes.push(n);
  if (w.notifications.length > NOTIFICATIONS_KEEP * 1.5) w.notifications.splice(0, w.notifications.length - NOTIFICATIONS_KEEP);
}

