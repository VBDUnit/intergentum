// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Ядро контура 1 (живёт в воркере): источник кадров → применитель → модель → пачки изменений главному потоку.
// Само по себе не знает, где запущено: post(msg, transfer) и onMessage(msg) — вся связь. Обёртки: worker.js
// (настоящий поток) и link.js (тот же код в главном потоке, если воркер недоступен).
//
// Протокол (главный → ядро):
//   {type:'start', source:{kind:'mock', scenario, seed, streaming, periodMs} | {kind:'backend', origin, token}}
//     — (пере)запуск источника
//   {type:'pause', on}  {type:'resync'}  {type:'ack'}  — ack: главный поток накатил пачку, можно следующую
//   {type:'subscribe', id} / {type:'unsubscribe', id}  — ленты, которые главный поток показывает
//   {type:'body', req, msg, sgen, index}  — тело бинарного чанка (сообщение по слоту и поколению, индекс чанка)
//   {type:'command', req, intent, args}  — намерение пользователя бекенду: ядро кодирует его в 078 и отдаёт источнику
//   {type:'fs_watch', ids}  — папки дерева файлов, раскрытые на экране (набор целиком): их содержимое — в пачках
//   {type:'freed', slot, sgen}  — граф погасил бусину гаснущего узелка (шаг 2 растворения, world.js — freeGhost)
// Ядро → главный:
//   {type:'pack', …}  — изменения (см. buildPack);  {type:'body', req, ok, bytes|error}
//   {type:'reply', req, status, reason, text, value}  — ответ бекенда на команду (разобран из 078)
//   {type:'notice', kind, value}  — уведомление модуля gui без запроса (разобрано из 078)
//
// Мир модуля в окне (решение владельца 30.10; бекенд — server/windows.py): уведомление world_view
// { module, source, position, banner, button, check_s } — окно показывает мир из кадров модуля вместо живого; null —
// снова живой. Что это за кадры и откуда они, gui не знает — это дело модуля. На это время живой источник остаётся
// подключённым (уведомления, команды), его кадры идут в отдельный живой мир (wLive), а на экране — мир из кадров,
// которые ядро тянет командой world_view_frames { fresh } (fresh — мир не из этого источника, начать с I). Из живого
// мира в пачку идут только состояния модулей: модели вкладок — пульты, не мир, и на это время они живые. Запрос один
// в полёте: новая позиция, пока ответ не пришёл, — следующий запрос после него (ответы применяются все, по порядку:
// курсор держит бекенд). Стоим на месте — раз в check_s тот же запрос: «источник жив?». Выход — новый мир и I-кадр
// живого источника. Тела чанков — у источника по знаку с пометкой подмены.

import { createWorld, takeChanges, sweepGhosts, nextGhostDueMs, freeGhost, AF, AD, MD, CHUNK, BODY, chunkText, plainValue } from './world.js';
import { META_AREA } from '../stream/frame/schema.js';
import { applyFrameBytes } from './apply.js';
import { dirListing, rootsListing } from './files.js';
import { createMockSource } from '../stream/mock/mock-source.js';
import { createBackendSource } from '../stream/backend/backend-source.js';
import { encodeCommand, decodeReply, decodeNotice } from '../stream/command/codec.js';

const PACK_MIN_MS = 16;            // не чаще кадра экрана
const LOG_KEEP = 200;

// Момент из заголовка кадра (078 datetime { us } | число) → мкс эпохи | null.
function frameUs(v) {
  if (v == null) return null;
  if (typeof v === 'number') return Number.isFinite(v) ? v : null;
  if (typeof v === 'bigint') return Number(v);
  if (typeof v === 'object' && v.us != null) return Number(v.us);
  return null;
}

export function createCore(post) {
  let w = createWorld();
  let worldSeq = 0;                // растёт при перезапуске источника: у зеркала — новый мир с нуля
  let source = null;
  let awaitingAck = false, packTimer = null, ghostTimer = null;
  const subs = new Map();          // id активности → {slot, sgen} последней отправки ленты (−1 — ещё не отправлялась)
  let fsWatch = new Set();         // id папок дерева файлов, раскрытых на экране
  const fsFresh = new Set();       // подписанные, но ещё не отправленные (или после I) — отдать целиком
  let log = [];                    // события для консоли с прошлой пачки
  let queue = Promise.resolve();   // кадры применяются строго по одному
  const st = {
    frames: 0, iFrames: 0, pFrames: 0, degenerate: 0, bytes: 0, applyMs: 0, applyMax: 0, lastKind: '', lastNumber: null,
    anomalies: 0, errors: 0, gaps: 0, packs: 0, packBytes: 0, ghostsDissolved: 0, startedAt: performance.now(),
  };
  const note = (level, text) => { log.push({ t: Date.now(), level, text }); if (log.length > LOG_KEEP) log.shift(); };

  // Новый мир с нуля (смена источника, подмена мира и выход из неё): у зеркала — новый мир, ленты — заново.
  function freshWorld() {
    w = createWorld();
    worldSeq++;
    subs.forEach((s) => { s.slot = -1; });
    fsFresh.clear(); for (const id of fsWatch) fsFresh.add(id);
  }

  function startSource(cfg) {
    if (source) source.stop();
    leaveView(false);
    freshWorld();
    Object.assign(st, { frames: 0, iFrames: 0, pFrames: 0, degenerate: 0, bytes: 0, applyMs: 0, applyMax: 0, anomalies: 0, errors: 0, gaps: 0 });
    if (cfg.kind === 'backend') {
      source = createBackendSource(cfg);
      note('info', `бекенд: ${cfg.origin}`);
    } else if (cfg.kind === 'mock') {
      source = createMockSource(cfg);
      note('info', `макет потока: сценарий ${cfg.scenario || 'calm'}, стриминг ${cfg.streaming || 'changed'}`);
    } else { note('error', `источник ${cfg.kind} неизвестен`); return; }
    // связь с бекендом (есть / нет) — окну сразу, мимо очереди кадров: о пропаже связи кадры не скажут
    if (source.watchLink) source.watchLink((v) => post({ type: 'link', online: v.online, reason: v.reason || null }));
    // уведомления — в той же очереди, что кадры: после кадров, пришедших раньше них
    source.start((u8, pulse) => { queue = queue.then(() => onFrame(u8, pulse)); }, (u8) => { queue = queue.then(() => onNotice(u8)); });
  }

  // Уведомление: байты записи NOTICE (макет) или уже разобранное { kind, value } (источник «бекенд» разбирает поток сам).
  async function onNotice(u8) {
    try {
      const n = u8 instanceof Uint8Array ? await decodeNotice(u8) : u8;
      // «живой мир» приходит пустым значением (null из 078 канал отдаёт и как {}): мир модуля — только с модулем
      const spec = (v) => (v && typeof v === 'object' && v.module ? v : null);
      if (n.kind === 'world_view') onView(spec(n.value));
      else if (n.kind === 'hello' && n.value && 'world_view' in n.value) onView(spec(n.value.world_view));
      post({ type: 'notice', kind: n.kind, value: n.value });
    } catch (e) { note('error', `уведомление не разобрано: ${e.message}`); }
  }

  // --- мир модуля в окне ------------------------------------------------------------------------------------------

  let view = null;                // { spec, busy, again, fresh, timer }
  let wLive = null;               // живой мир на время подмены: из него — состояния модулей (пульты вкладок)
  let viewReq = 1 << 30;           // номера своих команд (не пересекаются с командами главного потока)
  // значения 078 модуля (строка, число, словарь…) — сравнение по строению
  const sameValue = (a, b) => {
    if (a === b) return true;
    if (!a || !b || typeof a !== 'object' || typeof b !== 'object') return false;
    const ka = Object.keys(a), kb = Object.keys(b);
    return ka.length === kb.length && ka.every((k) => sameValue(a[k], b[k]));
  };
  const sameSource = (a, b) => !!a && !!b && a.module === b.module && sameValue(a.source, b.source);

  function onView(spec) {
    if (!spec) { leaveView(true); return; }
    if (view && sameSource(view.spec, spec)) {
      view.spec = spec;
      pullFrames();
      return;
    }
    if (!view) note('info', `мир модуля ${spec.module} вместо живого`);
    clearTimeout(view && view.timer);
    view = { spec, busy: false, again: false, fresh: true, timer: 0 };
    if (!wLive) wLive = w;          // живой мир остаётся — его кадры идут дальше, пульты модулей не прыгают
    freshWorld();
    schedulePack();
    pullFrames();
  }

  // live — вернуться к живому миру (новый мир и I-кадр живого источника); false — источник и так меняется
  function leaveView(live) {
    if (!view) return;
    clearTimeout(view.timer);
    view = null;
    wLive = null;
    if (!live) return;
    note('info', 'снова живой мир');
    freshWorld();
    schedulePack();
    if (source) source.requestI();
  }

  async function pullFrames() {
    const pb = view;
    if (!pb) return;
    if (pb.busy) { pb.again = true; return; }
    pb.busy = true;
    clearTimeout(pb.timer);
    try {
      for (;;) {
        pb.again = false;
        const req = ++viewReq;
        const r = await decodeReply(await source.command(encodeCommand({ requestId: req, intent: 'world_view_frames', args: { fresh: pb.fresh } })));
        if (view !== pb) return;
        if (r.status !== 'done') { note('warn', `кадры мира модуля: ${r.reason || r.status} ${r.text || ''}`); break; }
        const v = r.value || {};
        if (v.gone) { leaveView(true); return; }
        pb.fresh = false;
        for (const u8 of v.frames || []) {
          const res = await applyFrameBytes(w, u8);
          if (view !== pb) return;
          if (!res.ok) { note('warn', `мир модуля: разрыв цепочки (${res.detail}) — заново с I`); pb.fresh = true; pb.again = true; break; }
        }
        schedulePack();
        if (!v.more && !pb.again) break;
      }
    } catch (e) {
      // Исключение посреди кадра (письмо сессии модулей 06.11) оставляет мир полусброшенным: I-кадр оборван между
      // beginReset и endReset, слоты могут быть выданы дважды. Продолжать на нём нельзя — каждая следующая пачка падала
      // бы, и экран замирал до перезагрузки. Поэтому — новый мир и сразу заново с I.
      if (view === pb) {
        note('error', `кадры мира модуля: ${e.message} — мир заново с I`);
        freshWorld(); schedulePack();
        pb.fresh = true; pb.retry = true;
      }
    } finally {
      if (view === pb) {
        pb.busy = false;
        const s = Math.max(1, Number(pb.spec.check_s) || 2);
        const soon = pb.retry; pb.retry = false;
        pb.timer = setTimeout(pullFrames, soon ? 0 : s * 1000);   // «источник жив?» и новые кадры, если модуль дописал
      }
    }
  }

  // pulse — номер пустого кадра у пульса с номером (null — голый пульс или обычный кадр)
  async function onFrame(u8, pulse = null) {
    const t0 = performance.now();
    let r;
    try {
      // окно показывает мир модуля — живые кадры идут в живой мир (из него — пульты модулей); на экране — мир модуля
      r = await applyFrameBytes(view && wLive ? wLive : w, u8, pulse);
    } catch (e) {
      // мир, в котором кадр оборвался, битый (см. pullFrames) — I-кадр применяется в новый, а не поверх
      st.errors++;
      note('error', `кадр не применён: ${e.message}; мир заново, прошу I-кадр`);
      if (view && wLive) wLive = createWorld(); else { freshWorld(); schedulePack(); }
      source.requestI();
      return;
    }
    const dt = performance.now() - t0;
    st.frames++; st.bytes += u8.length;
    if (!r.ok) {
      st.gaps++;
      note('warn', `разрыв цепочки (${r.detail}); прошу I-кадр`);
      source.requestI();
      return;
    }
    if (r.degenerate) st.degenerate++;
    else if (r.kind === 'I') { st.iFrames++; note('info', `I-кадр №${r.number}: ${u8.length} байт, ${dt.toFixed(1)} мс`); }
    else st.pFrames++;
    if (r.kind !== 'I') { st.applyMs += dt; st.applyMax = Math.max(st.applyMax, dt); }
    st.lastKind = r.degenerate ? 'P0' : r.kind;
    if (r.number !== null) st.lastNumber = r.number;
    if (r.anomalies && r.anomalies.length) { st.anomalies += r.anomalies.length; for (const a of r.anomalies.slice(0, 5)) note('warn', a); }
    scheduleGhosts();
    // Пустой кадр («ничего не изменилось») пачку не порождает: главному потоку нечего делать. Только статистика
    // для консоли — не чаще раза в секунду.
    if (!r.degenerate || performance.now() - lastPackAt > 1000) schedulePack();
  }

  // --- узелки -------------------------------------------------------------------------------------------------

  function scheduleGhosts() {
    clearTimeout(ghostTimer);
    const due = nextGhostDueMs(w, performance.now());
    if (due === Infinity) return;
    ghostTimer = setTimeout(() => {
      const n = sweepGhosts(w, performance.now());
      st.ghostsDissolved += n;
      scheduleGhosts();
      if (n) schedulePack();
    }, Math.max(50, due));
  }

  // --- пачки --------------------------------------------------------------------------------------------------

  let packDue = false, lastPackAt = 0;
  function schedulePack() {
    packDue = true;
    if (awaitingAck || packTimer) return;
    packTimer = setTimeout(sendPack, PACK_MIN_MS);
  }

  function sendPack() {
    packTimer = null;
    if (awaitingAck) return;
    packDue = false;
    const pack = buildPack();
    awaitingAck = true;
    lastPackAt = performance.now();
    st.packs++;
    post(pack, pack.transfer);
    delete pack.transfer;
  }

  function buildPack() {
    const ch = takeChanges(w, view && wLive ? wLive : w);
    const A = w.A;
    // Активности: строки «как есть сейчас» для изменённых. Числа — typed arrays (передача владения).
    const n = ch.acts.length;
    const rows = {
      slot: new Int32Array(n), sgen: new Uint32Array(n), dirty: new Uint8Array(n), flags: new Uint8Array(n),
      kind: new Uint8Array(n), emitter: new Int32Array(n), room: new Int32Array(n), root: new Int32Array(n),
      created: new Float64Array(n), feedLen: new Uint32Array(n),
      id: new Array(n), toolName: new Array(n), owner: new Array(n), meta: new Array(n),
    };
    for (let i = 0; i < n; i++) {
      const a = ch.acts[i], d = ch.actFlags[i];
      rows.slot[i] = a; rows.sgen[i] = A.sgen[a]; rows.dirty[i] = d; rows.flags[i] = A.flags[a]; rows.kind[i] = A.kind[a];
      rows.emitter[i] = A.emitter[a]; rows.room[i] = A.room[a]; rows.root[i] = A.root[a]; rows.created[i] = A.created[a];
      rows.feedLen[i] = A.feed[a].length;
      rows.id[i] = A.id[a]; rows.toolName[i] = A.toolName[a]; rows.owner[i] = A.owner[a];
      // мета — у новых и изменённых; убрали всю — пустой список (null — «не менялась», зеркало оставило бы прежнюю)
      rows.meta[i] = d & (AD.NEW | AD.ATTR) ? (A.meta[a] ? [...A.meta[a].values()].map((e) => [e.area, e.name, e.owner, e.value]) : []) : null;
    }
    const gone = { slot: Int32Array.from(ch.goneActs, (g) => g.slot), sgen: Uint32Array.from(ch.goneActs, (g) => g.sgen), id: ch.goneActs.map((g) => g.id) };
    const feeds = buildFeeds(ch);
    const fs = buildFs();
    const avgP = st.pFrames ? st.applyMs / st.pFrames : 0;
    const pack = {
      type: 'pack', world: worldSeq, epoch: ch.epoch, resets: ch.resets, rows, gone, feeds, fs,
      // время последнего кадра (мкс эпохи) — когда случилось то, что в пакете (смерти — для «завершил работу в …»)
      time: frameUs(w.frame && w.frame.time),
      notifications: ch.notifications.map(plainNotification),
      globals: ch.globals,          // null | {reset, set: [[имя, значение]], deleted: [имена]}
      modules: ch.modules,          // null | {reset, set: [[модуль, последнее состояние]], frames: [[модуль, {reset, i, p}]]}
      log, stats: {
        ...st, applyAvg: avgP, source: source ? source.stats() : null,
        world: {
          acts: A.live, ghosts: countGhosts(), msgs: w.M.live, chunks: w.C.live, bodies: w.B.live,
          arena: w.arena.top, arenaGarbage: w.arena.garbage, waiting: w.waiting.size, fading: w.fading.size,
          files: { entries: w.files.live, used: w.files.used, budget: w.files.budget, watched: fsWatch.size },
          globals: w.globals.size, modules: [...w.modules.keys()], processes: w.processes.size,
          frame: w.frame ? { kind: w.frame.kind, number: w.frame.number, policy: w.frame.bodiesPolicy } : null,
        },
      },
      transfer: [rows.slot.buffer, rows.sgen.buffer, rows.dirty.buffer, rows.flags.buffer, rows.kind.buffer, rows.emitter.buffer,
        rows.room.buffer, rows.root.buffer, rows.created.buffer, rows.feedLen.buffer, gone.slot.buffer, gone.sgen.buffer],
    };
    log = [];
    return pack;
  }

  // Дерево файлов: корни — при изменении (и после I); подписанные папки — целиком, если поменялись или только что
  // подписаны; подписанной папки больше нет — в gone. → null | { reset, budget, used, roots?, dirs: [{id, entries, more}], gone: [id] }
  function buildFs() {
    const F = w.files;
    const reset = F.reset;
    if (reset) { for (const id of fsWatch) fsFresh.add(id); }
    if (!reset && !F.rootsDirty && !fsFresh.size && !F.dirty.size) return null;
    const out = { reset, budget: F.budget, used: F.used, cut: F.cut, roots: reset || F.rootsDirty ? rootsListing(F) : null, dirs: [], gone: [] };
    const want = new Set(fsFresh);
    for (const id of F.dirty) if (fsWatch.has(id)) want.add(id);
    for (const id of want) {
      const l = dirListing(F, id);
      if (l) out.dirs.push(l); else out.gone.push(id);
    }
    F.reset = false; F.rootsDirty = false; F.dirty.clear(); fsFresh.clear();
    return out;
  }

  function countGhosts() {
    let g = 0;
    const A = w.A;
    for (let a = 0; a < A.top; a++) if (A.used[a] && !(A.flags[a] & AF.ALIVE)) g++;
    return g;
  }

  // Ленты подписанных активностей: целиком при подписке/пересборке/смене слота, иначе — дельта.
  function buildFeeds(ch) {
    if (subs.size === 0) return [];
    const out = [];
    const byAct = new Map();
    ch.msgs.forEach((m, i) => {
      const a = w.M.act[m];
      let e = byAct.get(a);
      if (!e) byAct.set(a, (e = { msgs: [], flags: [] }));
      e.msgs.push(m); e.flags.push(ch.msgFlags[i]);
    });
    const goneByAct = new Set(ch.goneMsgs.map((g) => g.act));
    const actDirty = new Map(ch.acts.map((a, i) => [a, ch.actFlags[i]]));
    for (const [id, sub] of subs) {
      let a = w.byId.get(id);
      if (a === undefined) {
        if (sub.slot !== -2) { out.push({ id, closed: true }); sub.slot = -2; }
        continue;
      }
      // У комнаты с корневой лента — у корневой (кадры адресуют её).
      if (w.A.root[a] >= 0) a = w.A.root[a];
      const full = sub.slot !== a || sub.sgen !== w.A.sgen[a] || ((actDirty.get(a) || 0) & AD.FEED_RESET);
      if (full) {
        sub.slot = a; sub.sgen = w.A.sgen[a];
        out.push({ id, act: a, full: true, order: Int32Array.from(w.A.feed[a]), msgs: w.A.feed[a].map(plainMessage) });
        continue;
      }
      const e = byAct.get(a);
      if (!e && !goneByAct.has(a)) continue;
      const delta = { id, act: a, full: false, order: null, msgs: [], tails: [] };
      let structural = goneByAct.has(a);
      if (e) {
        e.msgs.forEach((m, i) => {
          const f = e.flags[i];
          if (f & MD.NEW) structural = true;
          if (f & (MD.NEW | MD.CONTENT | MD.META)) delta.msgs.push(plainMessage(m));
          else if (f & MD.TAIL) delta.tails.push(plainTail(m));
        });
      }
      if (structural) delta.order = Int32Array.from(w.A.feed[a]);
      out.push(delta);
    }
    return out;
  }

  // Поле ответа модели, из которого сделан чанк: модуль инференса кладёт размышление, текст и вызовы тулов отдельными
  // чанками с полулокальной метой inference.field = 'thinking' | 'content' | 'tool_calls' (inference/build/view.py).
  // Прежнее временное имя (thinking = true) — тоже размышление: его кладёт макет потока старых записей.
  function chunkField(meta) {
    if (!meta) return null;
    for (const e of meta.values()) {
      if (e.name === 'inference.field' && typeof e.value === 'string') return e.value;
      if (e.name === 'thinking' && e.value === true) return 'thinking';
    }
    return null;
  }

  function plainChunk(c) {
    const C = w.C;
    if (C.kind[c] === CHUNK.TEXT) {
      const out = { kind: 'text', id: C.id[c], hint: C.hint[c], ext: C.ext[c], text: chunkText(w, c) };
      const field = chunkField(C.meta[c]);
      if (field) out.field = field;
      if (field === 'thinking') out.thinking = true;
      return out;
    }
    const b = C.body[c];
    return { kind: 'binary', id: C.id[c], hint: C.hint[c], ext: C.ext[c], size: C.size[c], body: w.B.state[b] };
  }

  function plainMessage(m) {
    const M = w.M;
    return {
      slot: m, sgen: M.sgen[m], id: M.id[m], authorKind: M.authorKind[m], author: M.author[m], timeUs: M.time[m], gen: M.gen[m],
      chunks: M.chunks[m].map(plainChunk), meta: plainMeta(M.meta[m]),
    };
  }

  // Мета сообщения для главного потока: глобальная и полулокальная (чужой локальной интерфейсу не видно), значения —
  // обычными объектами. Нужна видам нод тулов (вид читает ленту своего тула вместе с метой).
  function plainMeta(map) {
    if (!map) return [];
    const out = [];
    for (const e of map.values()) if (e.area !== META_AREA.LOCAL) out.push({ area: e.area, name: e.name, owner: e.owner, value: plainValue(e.value) });
    return out;
  }

  // Хвост: чанки с tailChunk; у первого из них — только текст с tailByte (байты, не символы: режем арену).
  function plainTail(m) {
    const M = w.M, C = w.C;
    const list = M.chunks[m];
    const from = M.tailChunk[m];
    const chunks = [];
    for (let i = from; i < list.length; i++) {
      const c = list[i];
      if (i === from && M.tailByte[m] > 0 && C.kind[c] === CHUNK.TEXT) {
        const off = C.textOff[c] + M.tailByte[m];
        chunks.push({ kind: 'text-tail', text: new TextDecoder().decode(w.arena.u8.subarray(off, C.textOff[c] + C.textLen[c])) });
      } else chunks.push(plainChunk(c));
    }
    return { slot: m, sgen: M.sgen[m], from, chunks };
  }

  function plainNotification(n) {
    return { time: n.time ? n.time.us : null, level: n.level, code: n.code, source: n.source, payload: typeof n.payload === 'string' ? n.payload : '[значение]' };
  }

  // --- тела ---------------------------------------------------------------------------------------------------

  // Запуск ядра, чьи кадры пришли: идентичность мира (сегмент, pid корня, жетон старта корня) и pid процесса, снявшего
  // кадр. Знак тела — ключ блока, он уникален только внутри одного запуска процесса (после перезапуска системы те же
  // номера — другие тела), а бекенд разрешает браузеру кешировать тело навсегда; в адрес тела входит запуск — тело
  // прошлого запуска из кеша браузера не подменит тело этого (Б-32).
  const runOf = (frame) => (frame ? [...(frame.world || []), frame.pid].map(String).join('.') : '');

  async function fetchBody({ req, msg, sgen, index }) {
    const M = w.M, C = w.C, B = w.B;
    if (!M.used[msg] || M.sgen[msg] !== sgen) { post({ type: 'body', req, ok: false, error: 'сообщения уже нет' }); return; }
    const c = M.chunks[msg][index];
    if (c === undefined || C.kind[c] !== CHUNK.BINARY) { post({ type: 'body', req, ok: false, error: 'это не бинарный чанк' }); return; }
    const b = C.body[c];
    const bsgen = B.sgen[b];
    if (B.state[b] === BODY.HERE) { const copy = B.data[b].slice(); post({ type: 'body', req, ok: true, bytes: copy }, [copy.buffer]); return; }
    if (B.state[b] !== BODY.DEFERRED && B.state[b] !== BODY.FAILED) { post({ type: 'body', req, ok: false, error: `тело в состоянии ${B.state[b]}` }); return; }
    B.state[b] = BODY.FETCHING;
    try {
      const bytes = view && source.fetchViewBody
        ? await source.fetchViewBody(B.token[b], C.hint[c]) : await source.fetchBody(B.token[b], runOf(w.frame));
      if (B.used[b] && B.sgen[b] === bsgen) { B.state[b] = BODY.HERE; B.data[b] = bytes; }
      const copy = bytes.slice();
      post({ type: 'body', req, ok: true, bytes: copy }, [copy.buffer]);
    } catch (e) {
      if (B.used[b] && B.sgen[b] === bsgen) B.state[b] = BODY.FAILED;
      post({ type: 'body', req, ok: false, error: e.message });
    }
  }

  // --- команды бекенду -----------------------------------------------------------------------------------------
  // Кодек — здесь (в воркере): главный поток шлёт намерение объектом, источнику уходят байты 078, ответ — разобранным.
  async function runCommand(msg) {
    const reply = (status, reason = null, text = null, value = null) => post({ type: 'reply', req: msg.req, status, reason, text, value });
    if (!source || typeof source.command !== 'function') { reply('error', 'no_backend'); return; }
    try {
      const bytes = encodeCommand({ requestId: msg.req, intent: msg.intent, args: msg.args || {} });
      const r = await decodeReply(await source.command(bytes));
      if (r.requestId !== msg.req) { reply('error', 'reply_mismatch', `ответ на ${r.requestId}, ждали ${msg.req}`); return; }
      reply(r.status, r.reason, r.text, r.value);
    } catch (e) {
      note('error', `команда ${msg.intent}: ${e.message}`);
      reply('error', 'transport', e.message);
    }
  }

  return {
    onMessage(msg) {
      switch (msg.type) {
        case 'hello': post({ type: 'hello' }); break;
        case 'start': startSource(msg.source); break;
        case 'pause': if (source) source.pause(msg.on); note('info', msg.on ? 'поток на паузе' : 'поток идёт'); schedulePack(); break;
        case 'resync': if (source) source.requestI(); note('info', 'запрошен I-кадр'); break;
        case 'ack':
          awaitingAck = false;
          if (packDue) schedulePack();
          break;
        case 'subscribe': subs.set(msg.id, { slot: -1, sgen: 0 }); schedulePack(); break;
        case 'unsubscribe': subs.delete(msg.id); break;
        case 'fs_watch': {
          const next = new Set(msg.ids || []);
          for (const id of next) if (!fsWatch.has(id)) fsFresh.add(id);
          fsWatch = next;
          if (fsFresh.size) schedulePack();
          break;
        }
        case 'body': fetchBody(msg); break;
        case 'command': runCommand(msg); break;
        case 'mock': if (source && source.debug) { source.debug(msg.op, msg.args); schedulePack(); } break;   // отладка стенда
        // граф погасил бусину узелка (шаг 2 растворения, world.js — sweepGhosts / freeGhost)
        case 'freed': if (freeGhost(w, msg.slot, msg.sgen)) { st.ghostsDissolved++; scheduleGhosts(); schedulePack(); } break;
        default: note('warn', `незнакомое сообщение ${msg.type}`);
      }
    },
  };
}
