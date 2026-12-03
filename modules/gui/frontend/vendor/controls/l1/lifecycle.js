// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Lifecycle — договор жизненного цикла для ЛЮБОГО компонента (п.1 плана).
//
// Компонент — что угодно: лента, дерево, песочница, их смесь. Контейнер
// (нода графа, вкладка, строка ленты, сообщение) говорит ему три вещи:
//
//   onShow(key, ctx)      — тебя показали под этим ключом; ctx.state — то,
//                           что ты отдал при прошлом скрытии (или undefined).
//   onHide(key) → state   — тебя убирают; верни, что сохранить. Можно Promise:
//                           нативный компонент отвечает сразу, песочница — позже.
//   onLODChanged(lod)     — сменился уровень детализации (2 полный … 0 силуэт).
//
// Все три необязательны: нет метода — компоненту нечего сохранять.
//
// КЛЮЧ даёт КОНТЕЙНЕР, а не компонент. Нода графа — id ноды, вкладка — id
// вкладки, ребёнок внутри — Lifecycle.key(ключРодителя, idРебёнка). Поэтому
// одна активность в ноде и во вкладке — два независимых состояния, а один
// экземпляр из пула может сегодня жить у ноды A, завтра у B.
//
// ГОНКИ. Нода может мигнуть 50 раз, пока грузится контрол. Правила:
//   1. Банк — единственная правда, экземпляр временный.
//   2. Каждый show/hide двигает номер поколения ключа. Асинхронная работа,
//      начатая при показе, перед применением сверяет ctx.alive(): ключ успели
//      скрыть или показать заново — результат выбрасывается.
//   3. Поздний ответ onHide записывается, только если после него не было
//      другого скрытия того же ключа: свежее состояние не затирается старым.
//   4. Контейнер НЕ ждёт onHide: узел можно вынимать сразу. Компонент,
//      которого могут убить без предупреждения (песочница), обязан сдавать
//      состояние заранее — Lifecycle.put(key, state).

import {StateBank} from './state_bank.js';

// Свой банк, не ChunkState: ключи здесь — пути контейнеров, а не id чанков.
export const ViewState = new StateBank();

const SLOT = 'view';   // запись состояния компонента
const GEN  = '_gen';   // поколение ключа: растёт на каждый show/hide
const HSEQ = '_hseq';  // номер последнего скрытия (правило 3)

function bump(key, owner) {
  const n = (ViewState.get(key, owner) | 0) + 1;
  ViewState.set(key, owner, n);
  return n;
}

const isThenable = (v) => v != null && typeof v.then === 'function';

export const Lifecycle = {
  // Ключ ребёнка внутри контейнера. Разделитель — '/', id внутри не экранируем:
  // id системы Graph разделителя не содержат.
  key(parentKey, childId) {
    return parentKey == null || parentKey === '' ? String(childId)
                                                 : parentKey + '/' + childId;
  },

  // Показать компонент под ключом. ctx — что контейнер хочет передать сверх
  // состояния (размер, lod, getScale, emit…). Возвращает поколение показа.
  show(comp, key, ctx) {
    key = String(key);
    const gen = bump(key, GEN);
    const c = ctx ? Object.assign({}, ctx) : {};
    c.state = ViewState.get(key, SLOT);
    c.gen = gen;
    c.alive = () => (ViewState.get(key, GEN) | 0) === gen;
    if (comp && typeof comp.onShow === 'function') comp.onShow(key, c);
    return gen;
  },

  // Скрыть. Ничего не ждёт: возвращает сразу, поздний ответ дописывается сам.
  hide(comp, key) {
    key = String(key);
    bump(key, GEN);
    const seq = bump(key, HSEQ);
    if (!comp || typeof comp.onHide !== 'function') return;
    let r;
    try { r = comp.onHide(key); }
    catch (e) { console.warn('[lifecycle] onHide упал:', key, e); return; }
    if (isThenable(r)) {
      r.then((s) => {
        if ((ViewState.get(key, HSEQ) | 0) !== seq) return;   // правило 3
        if (s !== undefined) ViewState.set(key, SLOT, s);
      }, (e) => console.warn('[lifecycle] onHide отклонён:', key, e));
    } else if (r !== undefined) {
      ViewState.set(key, SLOT, r);
    }
  },

  lod(comp, lod) {
    if (comp && typeof comp.onLODChanged === 'function') comp.onLODChanged(lod | 0);
  },

  // Сдать состояние заранее, не дожидаясь скрытия (песочница, которую могут
  // убить без предупреждения). Последний писатель побеждает.
  put(key, state) { ViewState.set(String(key), SLOT, state); },
  peek(key)       { return ViewState.get(String(key), SLOT); },

  // Забыть ключ насовсем (нода удалена, вкладка закрыта).
  forget(key) { ViewState.clear(String(key)); },

  // Номер поколения — для отладки и тестов.
  gen(key) { return ViewState.get(String(key), GEN) | 0; },
};

// ── Контейнер с детьми ────────────────────────────────────────────
// Помощник для того, кто сам компонент и держит компонентов внутри
// (лента → сообщения → чанки). Помнит, кто под каким ключом показан, и
// раздаёт им свои show/hide/lod. Своего состояния не хранит.
export class LifecycleChildren {
  constructor() { this._m = new Map(); this.parentKey = null; this.lod = 2; }

  // Ребёнок появился внутри уже показанного родителя.
  attach(id, comp, ctx) {
    const key = Lifecycle.key(this.parentKey, id);
    this._m.set(id, {comp, key});
    Lifecycle.show(comp, key, Object.assign({lod: this.lod}, ctx));
  }

  // Ребёнок ушёл (прокрутка, удаление).
  detach(id) {
    const rec = this._m.get(id);
    if (!rec) return;
    this._m.delete(id);
    Lifecycle.hide(rec.comp, rec.key);
  }

  // Родителя показали / скрыли / сменили LOD — пройти по детям.
  showAll(parentKey) { this.parentKey = parentKey; }
  hideAll() {
    for (const rec of this._m.values()) Lifecycle.hide(rec.comp, rec.key);
    this._m.clear();
  }
  setLod(lod) {
    this.lod = lod | 0;
    for (const rec of this._m.values()) Lifecycle.lod(rec.comp, this.lod);
  }
  get size() { return this._m.size; }
}
