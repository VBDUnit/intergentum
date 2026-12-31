// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ШИНА ВЫДЕЛЕНИЯ И НАМЕРЕНИЙ.

   Одна общая точка, через которую представления узнают о действиях пользователя друг друга, не зная друг
   о друге. Граф и дерево активностей синхронизируются только через неё.

   Состояния (по одному на приложение; значение — ссылка на объект или null):
     hovered  — последнее живое наведение            { kind, id }
     selected — что выделено                 { kind, id }
     settingsOf — чьи настройки сейчас на виду в панели { kind: 'activity', id } (граф подсвечивает ноду и ставит
                маркер, если она за краем)
     settingsQuiet — в настройках этой активности в работе поле, при котором ноду не подсвечивать { kind, id }
   kind: 'activity' | 'ghost' | 'room' | 'file' | … (расширяемо). id — внешний id (строка).

   События-намерения (без состояния): open, flyTo, showArchive, … — свободный словарь, имя + полезная нагрузка.

   Правила
   - Запись (set / emit) идёт из обработчиков ввода и только запоминает изменение + будит часы.
   - Рассылка подписчикам — в такт часов (order 0), т.е. все представления видят изменение в одном кадре.
   - У каждого изменения есть источник (from), чтобы представление не реагировало на своё же эхо.

   Чего не делает
   - Не знает, что такое граф или дерево. Не хранит модель мира. */

import { Clock } from './clock.js';

const state = { hovered: null, selected: null };
const pendingState = new Map();     // имя состояния → { value, from }
const pendingEvents = [];           // { name, payload, from }
const stateSubs = new Map();        // имя состояния → Set(fn(value, prev, from))
const eventSubs = new Map();        // имя события → Set(fn(payload, from))

function same(a, b) {
  if (a === b) return true;
  if (!a || !b) return false;
  return a.kind === b.kind && a.id === b.id;
}

// Порядок в Map — порядок смены цели. Уход из старого вида может
// прийти после входа в новый, чужую запись такой уход не снимает.
const hovers = new Map(), pendingHover = new Map(), hoverSubs = new Set();
const legacy = Symbol('hovered');
function hover(key, value, from) {
  const prev = pendingHover.get(key) || hovers.get(key);
  if (!value && (!prev?.value || prev.from !== from)) return;
  if (prev?.from === from && same(prev.value, value)) return;
  pendingHover.delete(key);
  pendingHover.set(key, { key, value, from });
  Clock.wake();
}

function flushHover() {
  const changes = [...pendingHover.values()];
  pendingHover.clear();
  for (const change of changes) {
    hovers.delete(change.key);
    if (change.value) hovers.set(change.key, change);
  }
  const last = [...hovers.values()].at(-1);
  pendingState.set('hovered', last || changes.at(-1));
  for (const fn of hoverSubs) {
    try { fn(changes); } catch (e) { console.error('[bus] подписчик наведений:', e); }
  }
}

function flush() {
  if (pendingHover.size) flushHover();
  if (pendingState.size) {
    const batch = Array.from(pendingState.entries());
    pendingState.clear();
    for (const [name, { value, from }] of batch) {
      const prev = state[name];
      if (same(prev, value)) continue;
      state[name] = value;
      const set = stateSubs.get(name);
      if (set) for (const fn of set) {
        try { fn(value, prev, from); } catch (e) { console.error('[bus] подписчик состояния «' + name + '» упал:', e); }
      }
    }
  }
  if (pendingEvents.length) {
    const batch = pendingEvents.splice(0, pendingEvents.length);
    for (const ev of batch) {
      const set = eventSubs.get(ev.name);
      if (set) for (const fn of set) {
        try { fn(ev.payload, ev.from); } catch (e) { console.error('[bus] подписчик события «' + ev.name + '» упал:', e); }
      }
    }
  }
}

Clock.add({ name: 'bus', order: 0, tick: flush, nextDueMs: () => (pendingHover.size || pendingState.size || pendingEvents.length ? 0 : Infinity) });

export const Bus = {
  hover,
  hovers: () => [...hovers.values()],
  watchHovers(fn) {
    hoverSubs.add(fn);
    return () => hoverSubs.delete(fn);
  },

  /* Текущее значение состояния. */
  get(name) { return state[name]; },

  /* Записать состояние (применится в ближайший такт). value — { kind, id } | null. */
  set(name, value, from) {
    if (name === 'hovered') return hover(legacy, value || null, from || '?');
    if (!(name in state)) state[name] = null;    // новые имена состояний разрешены (расширяемо)
    pendingState.set(name, { value: value || null, from: from || '?' });
    Clock.wake();
  },

  /* Подписка на состояние: fn(value, prev, from). Возвращает отписку. */
  watch(name, fn) {
    let set = stateSubs.get(name);
    if (!set) stateSubs.set(name, set = new Set());
    set.add(fn);
    return () => set.delete(fn);
  },

  /* Событие-намерение: разошлётся в ближайший такт. */
  emit(name, payload, from) {
    pendingEvents.push({ name, payload, from: from || '?' });
    Clock.wake();
  },

  /* Подписка на событие: fn(payload, from). Возвращает отписку. */
  on(name, fn) {
    let set = eventSubs.get(name);
    if (!set) eventSubs.set(name, set = new Set());
    set.add(fn);
    return () => set.delete(fn);
  },
};
