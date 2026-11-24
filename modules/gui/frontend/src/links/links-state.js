// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* СВЯЗИ — что фронтенд знает о «кто кому может писать», ожиданиях и импульсах.

   Всё вычисляет бекенд (модуль gui): права — по запросу «кому может писать» (команда message_targets), ожидания и
   импульсы — уведомлениями (NOTICE). Фронтенд прав не разбирает, аргументов тулов не читает и ожиданий по именам нод
   не угадывает (2.5). Здесь — только кеш ответов и уведомлений; рисует граф (views/graph/links-layer.js).

   Когда переспрашивать «кому может писать X» (2.3 (В)): появился агент X; бекенд сказал «права X изменились»; новый
   мир; у X появился потомок — право по родословной («пишу своим потомкам») могло начать его покрывать, а событие
   «права изменились» при этом не приходит: право то же, изменился мир (владелец 05.11: консьерж и его ребёнок).
   Поэтому при рождении агента спрашиваем и его предков-агентов по цепочке эмиттеров — O(глубина), не O(N). Запросы копятся и уходят пачкой (BATCH_MS). Узелок агента растворился (gone) — его права забываем сами.

   Возможности (caps) приходят уведомлением CAPS; в уведомлении — только изменившиеся ключи, прочие остаются.

   API: caps { drawLinks, eraseLinks, cancelWaits, noteOne, noteTwo — { язык: шаблон }, createAgent / sendMessage — есть ли у GUI право
     создать агента / отправить сообщение (нет — кнопка выключена); emptyTask — «Создать агента» без
   задачи можно }; rights: Map id → { any,
   targets: Set, crossAny, cross: Set, except: Set — «кому угодно, кроме» }; waits: Map id тула → { from, target };
   canWrite(x, y, sameRoom) → true | false | null (не знаем); watch(fn(what)) — 'caps' | 'rights' | 'waits';
   onPulse(fn({ from, to, tool })). Архивные запросы относятся к подтверждённой позиции окна. */

import { INTENT } from '../link/commands.js';
import { NOTICE } from '../stream/command/schema.js';
import { KIND } from '../world/world.js';

const BATCH_MS = 120;

export function createLinksState(mirror, commands) {
  const A = mirror.A;
  const caps = { drawLinks: false, eraseLinks: false, cancelWaits: false, noteOne: {}, noteTwo: {}, emptyTask: true,
    createAgent: true, sendMessage: true };
  // шаблон текста описания: { язык: текст } на всех обязательных языках (schema.js, NOTICE.CAPS)
  const byLang = (v) => (v && typeof v === 'object' ? v : {});
  const rights = new Map();
  const liveWaits = new Map(), noWaits = new Map();
  const watchers = new Set(), pulses = new Set();
  const want = new Set();          // id — спросить в следующей пачке
  let timer = 0;
  let shown = null, queried = false, awaitingLive = false, archiveStatus = null;

  const emit = (what) => { for (const fn of watchers) fn(what); };
  const archived = () => shown !== null || awaitingLive;
  const isAgent = (slot) => A.present[slot] && A.kind[slot] === KIND.AGENT;
  const ANCESTRY_MAX = 64;         // цепочка эмиттеров длиннее — не бывает; предел — от кольца в модели
  function askWithAncestors(slot) {
    ask(A.id[slot]);
    for (let a = A.emitter[slot], k = 0; a >= 0 && k < ANCESTRY_MAX; a = A.emitter[a], k++) if (isAgent(a)) ask(A.id[a]);
  }

  // Номер вопроса по id: ответы пачек приходят в порядке готовности, а не отправки. Ответ применяется только к тем
  // id, для которых эта пачка — последний заданный вопрос (иначе ответ, заданный до «права изменились» или до нового
  // мира, затёр бы свежий).
  const asked = new Map();   // id → номер пачки последнего вопроса
  let batchNo = 0;
  function ask(id) { want.add(id); if (!timer) timer = setTimeout(flush, BATCH_MS); }
  async function flush() {
    timer = 0;
    const all = [...want]; want.clear();
    if (!archived()) await fetchTargets(all);
  }

  async function fetchTargets(all, proof = null) {
    if (!all.length) return;
    const session = proof ? mirror.worldView.state.session : null;
    const no = ++batchNo;
    for (const id of all) asked.set(id, no);
    const args = proof ? { world_view_shown: proof } : { activities: all };
    const r = await commands.send(INTENT.MESSAGE_TARGETS, args);
    const ids = all.filter((id) => asked.get(id) === no);
    if (!ids.length) return;
    for (const id of ids) asked.delete(id);
    if (proof) {
      const state = mirror.worldView.state;
      if (state.phase !== 'ready' || state.session !== session || state.intent !== proof.intent ||
          state.shown?.revision !== proof.revision) return;
    }
    const got = (r.value && r.value.rights) || {};
    if (proof && r.reason !== 'stale_world_view') {
      setArchiveStatus(r.status === 'done' ? (r.value?.incomplete ? 'partial' : null) : 'unavailable');
    }
    if (r.status === 'done') {
      for (const id of ids) {
        const v = got[id];
        if (!v) { rights.delete(id); continue; }
        rights.set(id, { any: !!v.any, targets: new Set(v.targets || []), crossAny: !!v.cross_any, cross: new Set(v.cross || []), except: new Set(v.except || []) });
      }
      emit('rights');
    }
  }

  function setArchiveStatus(status) {
    if (status === archiveStatus) return;
    archiveStatus = status;
    emit('archive_status');
  }

  function resetRights() {
    clearTimeout(timer); timer = 0;
    want.clear();
    asked.clear();
    rights.clear();
    queried = false;
    setArchiveStatus(null);
    emit('rights');
  }

  const offView = mirror.worldView.watch((state) => {
    if (state.phase === 'idle' && shown) {
      shown = null;
      awaitingLive = true;   // до I-кадра возврата в зеркале ещё архивные активности
      resetRights();
      return;
    }
    if ((state.phase !== 'published' && state.phase !== 'ready') || !state.shown) return;
    const { revision, intent } = state.shown;
    if (!shown || shown.revision !== revision || shown.intent !== intent) {
      shown = { revision, intent };
      awaitingLive = false;
      resetRights();
      emit('view');
    }
    if (state.phase === 'ready' && !queried) {
      queried = true;
      const all = [...mirror.byId.values()].filter((a) => isAgent(a) && mirror.alive(a)).map((a) => A.id[a]);
      fetchTargets(all, shown);
    }
  });

  const offWatch = mirror.watch((ch) => {
    // Новый мир: права — переспросить (created ниже принесёт всех агентов). Ожидания НЕ стираются: их источник —
    // уведомления, не кадры; сервер шлёт полный список при подключении окна, и он приходит раньше первого кадра —
    // стёртый новым миром, он пропал бы до следующей смены ожиданий. Линии рисуются только между живыми нодами.
    if (ch.world) {
      if (awaitingLive) { awaitingLive = false; emit('view'); }
      resetRights();
      emit('waits');
    }
    if (archived()) return;
    for (const a of ch.created) if (isAgent(a)) askWithAncestors(a);
    let gone = false;
    for (const g of ch.gone) if (rights.delete(g.id)) gone = true;
    if (gone) emit('rights');
  });

  const offNotice = mirror.listen('notice', ({ kind, value }) => {
    if (kind === NOTICE.CAPS) {
      const has = (k) => Object.prototype.hasOwnProperty.call(value, k);
      if (has('draw_links')) caps.drawLinks = !!value.draw_links;
      if (has('erase_links')) caps.eraseLinks = !!value.erase_links;
      if (has('cancel_waits')) caps.cancelWaits = !!value.cancel_waits;
      if (has('note_one')) caps.noteOne = byLang(value.note_one);
      if (has('note_two')) caps.noteTwo = byLang(value.note_two);
      if (has('empty_task')) caps.emptyTask = value.empty_task !== false;
      // права GUI на создание агента и на отправку сообщения (модуль gui проверяет при подключении и по событиям прав)
      if (has('create_agent')) caps.createAgent = value.create_agent !== false;
      if (has('send_message')) caps.sendMessage = value.send_message !== false;
      emit('caps');
    } else if (kind === NOTICE.GRANTS_CHANGED) { if (!archived()) ask(value.activity); }
    else if (kind === NOTICE.WAITS) {
      liveWaits.clear();
      for (const w of value.list || []) liveWaits.set(w.tool, { from: w.from, target: w.target });
      if (!archived()) emit('waits');
    } else if (kind === NOTICE.WAIT) {
      if (value.on) liveWaits.set(value.tool, { from: value.from, target: value.target }); else liveWaits.delete(value.tool);
      if (!archived()) emit('waits');
    } else if (kind === NOTICE.PULSE && !archived()) for (const fn of pulses) fn(value);
  });

  return {
    caps, rights,
    get archived() { return archived(); },
    get archiveStatus() { return archiveStatus; },
    get waits() { return archived() ? noWaits : liveWaits; },
    // может ли x писать y: true / false / null — ответа ещё нет (права x не спрошены)
    canWrite(x, y, sameRoom) {
      const r = rights.get(x);
      if (!r) return null;
      if (sameRoom ? r.targets.has(y) : r.cross.has(y)) return true;
      return (sameRoom ? r.any : r.crossAny) && !r.except.has(y);
    },
    watch(fn) { watchers.add(fn); return () => watchers.delete(fn); },
    onPulse(fn) { pulses.add(fn); return () => pulses.delete(fn); },
    destroy() { offWatch(); offNotice(); offView(); clearTimeout(timer); asked.clear(); },
  };
}
