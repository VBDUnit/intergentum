// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Capture — режим «контрол приварен». Пока пользователь взаимодействует
// (фокус в редакторе, drag, выделение), внешние дельты по этому
// элементу должны копиться, а не применяться. При release накопленное
// вливается одной операцией на L6.
//
// В M0/M1 сам SnapshotClient ещё не подключён — Capture лишь предоставляет
// контракт. Слой L6 позже будет спрашивать isHeld() перед применением
// дельт и пользоваться queue() / drainRelease() для отложенного вливания.
//
// Захват — свойство ЭЛЕМЕНТА, не контрола: чужая строка ленты обновляется,
// пока наша в захвате. Отсюда WeakMap по DOM-узлам.

const held = new WeakMap();
const queues = new WeakMap();

export const Capture = {
  // Повторная регистрация того же основания идемпотентна. Старые
  // клиенты без ключа удерживают одно собственное основание.
  hold(el, reason = el) {
    let owners = held.get(el);
    if (!owners) held.set(el, owners = new Set());
    owners.add(reason);
  },
  release(el, reason = el) {
    const owners = held.get(el);
    if (!owners?.delete(reason) || owners.size) return [];
    held.delete(el);
    const q = queues.get(el);
    if (!q) return [];
    queues.delete(el);
    return q;
  },
  isHeld(el) { return held.has(el); },

  // Отложенное событие/дельта, привязанное к элементу
  queue(el, delta) {
    let q = queues.get(el);
    if (!q) { q = []; queues.set(el, q); }
    q.push(delta);
  },

  // Ручной drain без снятия захвата (пиковая ситуация — если L6 хочет
  // подсмотреть, что накопилось, но не заканчивать захват).
  peek(el) {
    const q = queues.get(el);
    return q ? q.slice() : [];
  },
};
