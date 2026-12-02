// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Зеркало модели (главный поток). Накатывает пачки изменений от ядра контура 1 в такте часов и раздаёт
// представлениям, что изменилось. Держит:
//   - таблицу активностей целиком (ленты, индексы — слоты ядра): её читают граф и дерево;
//   - ленты только подписанных активностей (то, что открыто на экране) — материализованные объекты;
//   - глобальные переменные мира (их мало, они плоские): globals + watchGlobal(имя, fn);
//   - состояния модулей в кадре (последнее значение, обычными объектами): modules + watchModule(имя, fn);
//   - дерево файлов: корни и содержимое подписанных папок (files; подписка — fsWatch);
//   - приборы: статистику потока и модели, журнал, оповещения — для консоли.
//
// Пачки приходят когда угодно, применяются только в такте (порядок 10: после шины, до представлений), после
// чего ядру уходит ack — следующая пачка не придёт раньше (обратное давление: медленный главный поток получает
// реже, но крупнее; невидимая вкладка — ни одной лишней работы).

import { Clock } from '../core/clock.js';
import { createLink } from '../world/link.js';
import { createFeedState, applyFeedPack } from './feed-state.js';
import { NOTICE } from '../stream/command/schema.js';

const LOG_KEEP = 500;
const NOTES_KEEP = 500;

export function createMirror() {
  const link = createLink();
  const packs = [];
  const watchers = new Set();
  const versionWatchers = new Set();
  const globalWatchers = new Map();   // имя глобальной → Set(fn)
  const moduleWatchers = new Map();   // имя модуля → Set(fn)
  const moduleFrameWatchers = new Map();   // имя модуля → Set(fn) — кадры состояния (I и список P)
  const moduleFrames = new Map();     // имя модуля → { i, p: [] } — с последнего I
  const listeners = new Map();        // тип сообщения ядра (кроме pack/body) → Set(fn) — канал команд и др.
  const feedSubs = new Map();     // id → {refs, state, listeners:Set}
  const bodyReqs = new Map();
  let reqSeq = 0;
  let viewIntent = 0, viewScope = 0;
  const viewWatchers = new Set();
  let viewState = { phase: 'idle', intent: 0, shown: null };
  function viewStatus(value) {
    if (value.intent !== viewIntent) return;
    if (value.scope != null) viewScope = value.scope;
    viewState = { ...viewState, ...value };
    for (const fn of viewWatchers) fn(viewState);
  }
  function hasInterface() {
    for (const slot of byId.values()) {
      if (m.alive(slot) && A.toolName[slot] === 'launch_gui') return true;
    }
    return false;
  }
  let fsWatched = [];              // раскрытые папки дерева — последний набор (новому воркеру после перезапуска)
  let kernelVersion = null;

  function setKernelVersion(value) {
    const version = typeof value === 'string' ? value.trim() || null : null;
    if (version === kernelVersion) return;
    kernelVersion = version;
    for (const fn of versionWatchers) fn(version);
  }

  const A = {
    cap: 0, present: null, sgen: null, flags: null, kind: null, emitter: null, room: null, root: null, created: null,
    feedLen: null, id: [], toolName: [], owner: [], meta: [],
  };
  growActs(1024);
  const byId = new Map();

  const m = {
    A, byId, link,
    stats: null, log: [], notifications: [], packsApplied: 0, world: 0, mainRoom: null, lastApplyMs: 0, epoch: 0, resets: 0,
    liveCount: 0,
    messageEditorRich: true, guiActivityId: null,
    look: null,   // последние настройки вида для представлений, смонтированных после уведомления
    currentFeedChunk(ref) {
      const state = feedSubs.get(ref.activity)?.state;
      const msg = state && !state.closed && state.byId.get(ref.message);
      const index = msg && msg.chunks.findIndex(chunk => chunk.id === ref.cid && chunk.previewVersion === ref.version);
      return msg && index >= 0 ? { slot: msg.slot, sgen: msg.sgen, index } : null;
    },
    // управление источником
    sourceCfg: null,
    start(source) {
      m.sourceCfg = { ...source };
      m.paused = false;
      m.guiActivityId = null;
      setKernelVersion(null);
      link.send({ type: 'start', source });
    },
    // Версия подключённого бекенда из hello, включая показ записи вместо живого мира.
    watchKernelVersion(fn) {
      versionWatchers.add(fn);
      fn(kernelVersion);
      return () => versionWatchers.delete(fn);
    },
    paused: false,
    pause(on) { m.paused = on; link.send({ type: 'pause', on }); },
    resync() { link.send({ type: 'resync' }); },
    // граф погасил бусину узелка (флаг FADING) — шаг 2 растворения: модель отпускает запись (world.js, freeGhost)
    freed(slot, sgen) { link.send({ type: 'freed', slot, sgen, world: m.world }); },
    worldView: {
      begin() {
        const intent = ++viewIntent;
        for (const r of bodyReqs.values()) r.reject(new Error('представление меняется'));
        bodyReqs.clear();
        viewStatus({ phase: 'loading', intent });
        link.send({ type: 'view_intent', intent });
        return intent;
      },
      get state() { return viewState; },
      watch(fn) { viewWatchers.add(fn); return () => viewWatchers.delete(fn); },
    },
    // представления: fn(changes) в такте, когда что-то изменилось
    watch(fn) { watchers.add(fn); return () => watchers.delete(fn); },
    // глобальная переменная мира: fn(значение | undefined) сразу (если известна) и при каждом изменении
    globals: new Map(),
    watchGlobal(name, fn) {
      let set = globalWatchers.get(name);
      if (!set) globalWatchers.set(name, (set = new Set()));
      set.add(fn);
      if (m.globals.has(name)) fn(m.globals.get(name));
      return () => set.delete(fn);
    },
    // состояние модуля в кадре: fn(значение | undefined) сразу (если известно) и при каждом изменении
    modules: new Map(),
    watchModule(name, fn) {
      let set = moduleWatchers.get(name);
      if (!set) moduleWatchers.set(name, (set = new Set()));
      set.add(fn);
      if (m.modules.has(name)) fn(m.modules.get(name));
      return () => set.delete(fn);
    },
    // кадры состояния модуля как есть — для тех, кто складывает итог сам (вкладки модулей): fn(state, delta) сразу
    // (если известно) и при каждом новом кадре; state = { i, p: [все P после I] }, delta = { reset, p: [новые P] };
    // reset — пришёл новый I (state.p — с него), иначе state.p вырос на delta.p
    watchModuleFrames(name, fn) {
      let set = moduleFrameWatchers.get(name);
      if (!set) moduleFrameWatchers.set(name, (set = new Set()));
      set.add(fn);
      const st = moduleFrames.get(name);
      if (st) fn(st, { reset: true, p: st.p });
      return () => set.delete(fn);
    },
    moduleFramesOf(name) { return moduleFrames.get(name) || null; },
    // прочие сообщения ядра по типу (ответы на команды — src/link/commands.js)
    listen(type, fn) {
      let set = listeners.get(type);
      if (!set) listeners.set(type, (set = new Set()));
      set.add(fn);
      return () => set.delete(fn);
    },
    openFeed, fetchBody,
    // заглянуть в ленту, если её уже кто-то открыл (своей подписки не заводит): state | null
    peekFeed(id) { const sub = feedSubs.get(id); return sub && sub.state.ready ? sub.state : null; },
    // Дерево файлов из кадров: roots — записи корней; dirs — id папки → { entries, more } (только подписанные);
    // changes.fs = { reset, roots: bool, dirs: [id], gone: [id] }. Подписка — набором целиком (раскрытые папки).
    files: { roots: [], dirs: new Map(), budget: 0, used: 0, cut: false },
    fsWatch(ids) { fsWatched = [...ids]; link.send({ type: 'fs_watch', ids: fsWatched }); },
    // отладка стенда (только макет): например { op: 'fs_touch', args: { id } } — файл «поменял агент»
    mockDebug(op, args) { link.send({ type: 'mock', op, args }); },
    alive: (a) => (A.flags[a] & 1) === 1,
  };

  // Воркер перезапущен сторожем (world/link.js): новый не знает ничего. Мир — новый (следующий пакет его соберёт:
  // m.world не совпадёт ни с каким номером), источник, подписки лент и дерева, пауза — заново; тела, которых ждали от
  // старого, не придут — отказ сразу; пакеты старого, не применённые ещё, — выброшены.
  link.onRestart(() => {
    packs.length = 0;
    m.world = null;
    m.guiActivityId = null;
    for (const [req, r] of bodyReqs) { bodyReqs.delete(req); r.reject(new Error('воркер перезапущен')); }
    if (m.sourceCfg) link.send({ type: 'start', source: m.sourceCfg });
    link.send({ type: 'view_intent', intent: viewIntent });
    if (m.paused) link.send({ type: 'pause', on: true });
    for (const id of feedSubs.keys()) link.send({ type: 'subscribe', id });
    if (fsWatched.length) link.send({ type: 'fs_watch', ids: fsWatched });
  });

  link.onMessage((msg) => {
    if (msg.type === 'pack') { packs.push(msg); Clock.wake(); }
    else if (msg.type === 'world_view_status') viewStatus(msg);
    else if (msg.type === 'modules') applyModules(msg.modules);
    else if (msg.type === 'body') {
      const r = bodyReqs.get(msg.req);
      if (!r) return;
      bodyReqs.delete(msg.req);
      if (msg.ok) r.resolve(msg.bytes); else r.reject(new Error(msg.error));
    } else {
      if (msg.type === 'notice' && msg.kind === 'hello') {
        m.messageEditorRich = msg.value?.message_editor_rich !== false;
        m.guiActivityId = msg.value?.gui ?? null;
        if (m.sourceCfg?.kind === 'backend') setKernelVersion(msg.value?.kernel_version);
      }
      if (msg.type === 'notice' && msg.kind === NOTICE.MESSAGE_EDITOR_RICH) m.messageEditorRich = msg.value !== false;
      if (msg.type === 'notice' && msg.kind === NOTICE.LOOK) m.look = msg.value;
      const set = listeners.get(msg.type);
      if (set) for (const fn of set) fn(msg);
    }
  });

  Clock.add({
    name: 'mirror', order: 10,
    nextDueMs: () => (packs.length ? 0 : Infinity),
    tick() {
      if (!packs.length) return;
      const t0 = performance.now();
      // world — источник перезапущен, мир новый; diedUs — время смерти по кадру (параллельно died; null — неизвестно:
      // смерть пришла в I-кадре или перезагрузке — когда умерла на самом деле, не знаем)
      const changes = { created: [], died: [], diedUs: [], attr: [], feed: [], gone: [], resets: false, world: false, fs: null };
      const mainRoom = m.mainRoom;
      const received = packs.splice(0), accepted = [];
      for (const p of received) {
        const ok = (p.intent == null || p.intent === viewIntent) && (p.scope == null || p.scope === viewScope) &&
          (!p.view || !viewState.spec || p.view.revision === viewState.spec.revision);
        if (ok) { applyPack(p, changes); accepted.push(p); }
        else link.send({ type: 'ack', seq: p.seq, accepted: false });
      }
      m.lastApplyMs = performance.now() - t0;
      if (changes.created.length || changes.died.length || changes.attr.length || changes.feed.length || changes.gone.length ||
          changes.resets || changes.fs || mainRoom !== m.mainRoom) {
        for (const fn of watchers) fn(changes);
      }
      for (const p of accepted) {
        if (p.view && p.intent === viewIntent) {
          viewStatus({ phase: 'published', intent: p.intent, shown: p.view, spec: p.view, hasInterface: hasInterface() });
        }
        link.send({ type: 'ack', seq: p.seq, accepted: true });
      }
    },
  });

  // --- активности ---------------------------------------------------------------------------------------------

  function growActs(cap) {
    const old = A.cap;
    const lane = (arr, Ctor) => { const n = new Ctor(cap); if (arr) n.set(arr.subarray(0, old)); return n; };
    A.present = lane(A.present, Uint8Array); A.sgen = lane(A.sgen, Uint32Array); A.flags = lane(A.flags, Uint8Array);
    A.kind = lane(A.kind, Uint8Array); A.emitter = lane(A.emitter, Int32Array); A.room = lane(A.room, Int32Array);
    A.root = lane(A.root, Int32Array); A.created = lane(A.created, Float64Array); A.feedLen = lane(A.feedLen, Uint32Array);
    for (const k of ['id', 'toolName', 'owner', 'meta']) A[k].length = cap;
    A.cap = cap;
  }

  function applyPack(p, changes) {
    m.packsApplied++;
    m.mainRoom = p.mainRoom ?? null;
    const newWorld = p.world !== m.world;
    if (newWorld) {
      // Источник перезапущен: у ядра новый мир со слотами с нуля — всё старое уходит.
      for (let a = 0; a < A.cap; a++) if (A.present[a]) { A.present[a] = 0; changes.gone.push({ slot: a, id: A.id[a] }); }
      byId.clear();
      m.liveCount = 0;
      m.world = p.world;
      changes.resets = true;
      changes.world = true;
    }
    if (newWorld) { m.files.roots = []; m.files.dirs.clear(); m.files.budget = m.files.used = 0; m.files.cut = false; changes.fs = { reset: true, roots: true, dirs: [], gone: [] }; }
    if (p.fs) applyFs(p.fs, changes);
    m.epoch = p.epoch;
    const fresh0 = newWorld || p.resets !== m.resets;   // в этом пакете мир собран заново (I-кадр, перемотка)
    if (p.resets !== m.resets) {
      changes.resets = true;
      changes.archiveContinuation = !newWorld && p.view?.continuity != null;
      m.resets = p.resets;
    }
    // ушедшие — раньше строк: слот мог уйти и тут же занят новой активностью
    for (let i = 0; i < p.gone.slot.length; i++) {
      const a = p.gone.slot[i];
      if (A.present[a] && A.sgen[a] === p.gone.sgen[i]) {
        A.present[a] = 0;
        if (byId.get(A.id[a]) === a) byId.delete(A.id[a]);
        m.liveCount--;
        changes.gone.push({ slot: a, id: p.gone.id[i] });
      }
    }
    const r = p.rows;
    for (let i = 0; i < r.slot.length; i++) {
      const a = r.slot[i];
      while (a >= A.cap) growActs(A.cap * 2);
      const d = r.dirty[i];
      const fresh = !A.present[a] || A.sgen[a] !== r.sgen[i];
      if (fresh) { A.present[a] = 1; m.liveCount++; }
      A.sgen[a] = r.sgen[i]; A.flags[a] = r.flags[i]; A.kind[a] = r.kind[i];
      A.emitter[a] = r.emitter[i]; A.room[a] = r.room[i]; A.root[a] = r.root[i];
      A.created[a] = r.created[i]; A.feedLen[a] = r.feedLen[i];
      A.id[a] = r.id[i]; A.toolName[a] = r.toolName[i]; A.owner[a] = r.owner[i];
      if (r.meta[i] !== null) A.meta[a] = r.meta[i];
      else if (fresh) A.meta[a] = null;
      byId.set(r.id[i], a);
      if (fresh) changes.created.push(a);
      if (d & 2) { changes.died.push(a); changes.diedUs.push(fresh0 || p.time == null ? null : p.time); }
      if (!fresh && (d & 4)) changes.attr.push(a);
      if (d & (8 | 16)) changes.feed.push(a);
    }
    // приборы
    m.stats = p.stats;
    if (p.log.length) { m.log.push(...p.log); if (m.log.length > LOG_KEEP) m.log.splice(0, m.log.length - LOG_KEEP); }
    if (p.notifications.length) {
      m.notifications.push(...p.notifications);
      if (m.notifications.length > NOTES_KEEP) m.notifications.splice(0, m.notifications.length - NOTES_KEEP);
    }
    for (const f of p.feeds) applyFeed(f, newWorld);
    if (p.globals) applyGlobals(p.globals);
    if (p.modules) applyModules(p.modules);
  }

  // --- дерево файлов ---

  function applyFs(f, changes) {
    const M = m.files;
    const c = changes.fs || (changes.fs = { reset: false, roots: false, dirs: [], gone: [] });
    if (f.reset) { M.dirs.clear(); c.reset = true; }
    M.budget = f.budget; M.used = f.used; M.cut = !!f.cut;
    if (f.roots) { M.roots = f.roots; c.roots = true; }
    for (const d of f.dirs) { M.dirs.set(d.id, d); c.dirs.push(d.id); }
    for (const id of f.gone) { M.dirs.delete(id); c.gone.push(id); }
  }

  // --- глобальные ---------------------------------------------------------------------------------------------

  function applyGlobals(g) {
    const changed = new Set();
    if (g.reset) { for (const k of m.globals.keys()) changed.add(k); m.globals.clear(); }
    for (const [k, v] of g.set) { m.globals.set(k, v); changed.add(k); }
    for (const k of g.deleted) { m.globals.delete(k); changed.add(k); }
    for (const k of changed) {
      const set = globalWatchers.get(k);
      if (set) for (const fn of set) fn(m.globals.get(k));
    }
  }

  function applyModules(g) {
    const changed = new Set();
    if (g.reset) { for (const k of m.modules.keys()) changed.add(k); m.modules.clear(); }
    for (const [k, v] of g.set) { m.modules.set(k, v); changed.add(k); }
    for (const k of changed) {
      const set = moduleWatchers.get(k);
      if (set) for (const fn of set) fn(m.modules.get(k));
    }
    if (g.reset) moduleFrames.clear();
    for (const [k, f] of g.frames || []) {
      let st = moduleFrames.get(k);
      if (f.reset || !st) moduleFrames.set(k, (st = { i: f.i, p: f.p.slice() }));
      else st.p.push(...f.p);
      const set = moduleFrameWatchers.get(k);
      if (set) for (const fn of set) fn(st, { reset: !!f.reset, p: f.p });
    }
  }

  // --- ленты --------------------------------------------------------------------------------------------------

  // Открыть ленту активности (по id). listener(state, delta) зовётся в такте после изменений.
  // → закрывашка. state: {order: Int32Array, msgs: Map слот → сообщение, closed}
  function openFeed(id, listener) {
    let sub = feedSubs.get(id);
    if (!sub) {
      sub = { refs: 0, state: createFeedState(id), listeners: new Set() };
      feedSubs.set(id, sub);
      link.send({ type: 'subscribe', id });
    }
    sub.refs++;
    sub.listeners.add(listener);
    if (sub.state.ready) queueMicrotask(() => listener(sub.state, { full: true }));
    return () => {
      sub.listeners.delete(listener);
      if (--sub.refs === 0) { feedSubs.delete(id); link.send({ type: 'unsubscribe', id }); }
    };
  }

  function applyFeed(f, newWorld) {
    const sub = feedSubs.get(f.id);
    if (!sub) return;
    for (const msg of f.msgs || []) msg.activity = f.id;
    const delta = applyFeedPack(sub.state, f);
    if (newWorld) { delta.archive = false; delta.replacement = true; }
    for (const fn of sub.listeners) fn(sub.state, delta);
  }

  // --- тела ---------------------------------------------------------------------------------------------------

  // Тело бинарного чанка: сообщение по слоту и поколению, индекс чанка в сообщении. → Promise<Uint8Array>
  function fetchBody(msg, sgen, index) {
    const req = ++reqSeq;
    return new Promise((resolve, reject) => {
      bodyReqs.set(req, { resolve, reject });
      link.send({ type: 'body', req, msg, sgen, index, world: m.world });
    });
  }

  return m;
}
