// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// DragSource — «взять элемент и тащить» для контролов либы (Л-35). Общий
// механизм: лента сейчас, дерево и прочие — тем же классом. Контрол даёт,
// ЧТО берётся (pick), механизм решает, КОГДА началось, делает копию в слое
// хозяина и отдаёт её. Дальше — хозяин: ведёт копию, ищет цель, гасит.
//
//   const ds = new DragSource({
//     root,                       // узел контрола: здесь слушаем нажатие
//     pick(e) → {item, el} | null // что под нажатием; null — не тащится
//     context() → {className, attrs, from}  // чем обернуть копию (см. snapshot)
//     onStart(info), onEnd?(info) // начало и endDrag конкретной копии
//     sticky, surface // можно взять щелчком, узел для маршрутизируемого ввода
//   });
//   ds.setLayer(el) / ds.setEnabled(on) / ds.end(node) / ds.active / ds.destroy()
//
// Начало:
//   мышь, перо — нажали и сдвинули больше 4 px (щелчок, двойной щелчок не
//                ломаются); Alt при нажатии — без перетаскивания (выделить
//                текст мышью в перетаскиваемом контроле);
//   тач        — долгое нажатие 400 мс без сдвига больше 8 px; сдвинули
//                раньше — это не перетаскивание.
// Пока нажато и после начала до отпускания: выделение текста, контекстное
// меню, родное перетаскивание картинок и ссылок, колесо над контролом —
// гасятся. Щелчок сразу после отпускания перетаскивания — гасится.
// Указатель не захватывается: события идут обычным путём, хозяин ищет цель
// своим способом (копия — pointer-events: none).

import { inputPort } from './input.js';
import { attachTouchScroll, TOUCH_SLOP, HOLD_MS } from './touch_scroll.js';

const MOUSE_SLOP = 4, CLICK_EAT_MS = 400;

// Копия элемента в слое: тот же размер, то же место экрана, тот же вид.
// Слой лежит вне контрола, поэтому всё, что приходило каскадом от контейнера
// (тема, форма, CSS-переменные, LOD, «узкий» режим), копия несёт с собой:
//   обёртка с className / attrs контейнера контрола (селекторы вида
//   .ctrl-feed[data-lod='1'] .ctrl-msg продолжают работать);
//   data-theme / data-shape ближайших предков;
//   все CSS-переменные и шрифт / цвет, вычисленные у родителя элемента;
//   фиксированные ширина и высота.
// Это снимок: iframe → плашка того же размера (живой кадр в копии
// перезагрузился бы), canvas — копия пикселей, анимации появления сняты.
export function snapshot(el, layer, ctx) {
  const c = ctx || {};
  const r = el.getBoundingClientRect();
  const from = c.from || el.parentElement || el;
  const cs = getComputedStyle(from);
  const wrap = document.createElement('div');
  wrap.className = ((c.className || '') + ' ctrl-drag-ghost').trim();
  for (const [k, v] of Object.entries(c.attrs || {})) if (v != null) wrap.setAttribute(k, v);
  const th = el.closest('[data-theme]'), sh = el.closest('[data-shape]');
  if (th) wrap.dataset.theme = th.dataset.theme;
  wrap.dataset.shape = sh ? sh.dataset.shape : 'warm';
  for (let i = 0; i < cs.length; i++) {
    const n = cs[i];
    if (n.charCodeAt(0) === 45 && n.charCodeAt(1) === 45) wrap.style.setProperty(n, cs.getPropertyValue(n));
  }
  for (const p of ['color', 'font-family', 'font-size', 'font-weight', 'line-height', 'letter-spacing', 'direction']) {
    wrap.style.setProperty(p, cs.getPropertyValue(p));
  }
  const s = wrap.style;
  s.position = 'fixed'; s.left = r.left + 'px'; s.top = r.top + 'px';
  s.width = r.width + 'px'; s.height = r.height + 'px';
  s.margin = '0'; s.pointerEvents = 'none'; s.boxSizing = 'border-box';

  wrap.inert = true;
  const clone = el.cloneNode(true);
  const cs0 = clone.style;
  cs0.position = 'relative'; cs0.left = '0'; cs0.top = '0'; cs0.transform = 'none';
  cs0.width = r.width + 'px'; cs0.height = r.height + 'px'; cs0.margin = '0';
  scrub(clone, el);
  wrap.appendChild(clone);
  layer.appendChild(wrap);
  return wrap;
}

function scrub(clone, src) {
  const all = [clone, ...clone.querySelectorAll('*')];
  const orig = [src, ...src.querySelectorAll('*')];
  for (let i = 0; i < all.length; i++) {
    const n = all[i], o = orig[i];
    n.removeAttribute('id');
    n.removeAttribute('tabindex');
    n.removeAttribute('contenteditable');
    n.removeAttribute('data-fresh');
    if (n.style) n.style.animation = 'none';
    if (n.tagName === 'IFRAME') {
      const r = o.getBoundingClientRect();
      const ph = document.createElement('div');
      ph.className = 'ctrl-drag-ghost__frame';
      ph.style.width = r.width + 'px'; ph.style.height = r.height + 'px';
      n.replaceWith(ph);
    } else if (n.tagName === 'CANVAS' && o.width && o.height) {
      try { n.getContext('2d').drawImage(o, 0, 0); } catch (_) {}
    }
  }
}

export class DragSource {
  constructor(o) {
    this.root = o.root;
    this.surfaceNode = o.surface || o.root;
    this.pick = o.pick;
    this.context = o.context || (() => ({}));
    this.onStart = o.onStart;
    this.onEnd = o.onEnd;
    this.layer = o.layer || null;
    this.enabled = !!o.enabled;
    this.sticky = !!o.sticky;
    this.presses = new Map();
    this.copies = new Map();       // копия может гаснуть уже во время следующего жеста
    this.carrying = new Map();
    this.clicks = new Map();
    this.events = new AbortController();
    const listen = (node, type, fn, capture = false) =>
      node.addEventListener(type, fn, {capture, signal: this.events.signal});
    listen(this.root, 'pointerdown', e => this._down(e));
    listen(this.root, 'dragstart', e => { if (this.enabled && this.layer) e.preventDefault(); });
    listen(this.root, 'click', e => this._click(e), true);
    if (!o.surfaceOwnsTouch) this._touch = attachTouchScroll(this.root, {hold: e => this.touchHold(e)});
    this._sync();
  }

  get active() { return this.copies.values().next().value || null; }
  has(id) {
    for (const a of this.copies.values()) if (a.item?.id === id && !a.sticky) return true;
    return false;
  }
  setLayer(el) { this.layer = el || null; this._sync(); }
  setEnabled(on) { this.enabled = !!on; this._sync(); }
  _sync() {
    const enabled = !!(this.enabled && this.layer);
    this.root.toggleAttribute('data-draggable', enabled);
    if (!enabled) {
      this.surface?.close();
      this.surface = null;
      this.cancel();
    } else if (!this.surface) {
      const relay = e => this.carrying.get(e.pointerId)?.control?.input(e) ?? false;
      this.surface = inputPort(this.root.ownerDocument)?.register(this.surfaceNode, {
        intercept: e => e.type === 'pointerdown' && e.button === 0 && !e.altKey &&
          !!this.pick(e),
        pointerdown: e => {
          if (!this.carrying.get(e.pointerId)?.following) return this._down(e);
          relay(e);
          return {bindTarget: false};
        },
        cursor: id => this.carrying.has(id) ? 'grabbing' : null,
        pointermove: e => this._move(e),
        pointerup: e => this._up(e),
        pointercancel: e => this._cancel(e.pointerId),
        cancelFollow: id => this._cancel(id),
        heldWheel: relay,
        key: e => e.code === 'Escape' && this.presses.has(e.pointerId) ? false : relay(e),
        cancelKey: e => { if (e.code === 'Space') relay({...e, type: 'keyup'}); },
        reset: () => this.cancel(),
      });
    }
  }

  end(node = this.active?.node) {
    const a = this.copies.get(node);
    if (!a) return false;
    this._release(a);
    this.copies.delete(node);
    node.remove();
    this.onEnd?.(a);
    return true;
  }
  _release(a) {
    a.following?.();
    a.following = null;
    if (this.carrying.get(a.id) === a) this.carrying.delete(a.id);
  }
  _cancel(id) {
    clearTimeout(this.presses.get(id)?.timer);
    this.presses.delete(id);
    this.clicks.delete(id);
    const a = this.carrying.get(id);
    if (a) {
      a.control?.cancel();
      this._release(a);
    }
    this._unlisten();
  }
  cancel() {
    for (const pr of this.presses.values()) clearTimeout(pr.timer);
    this.presses.clear();
    this.clicks.clear();
    for (const a of this.copies.values()) a.control?.cancel();
    this._unlisten();
  }
  destroy() {
    this._touch?.destroy();
    this.surface?.close();
    this.cancel();
    this.events.abort();
    for (const node of this.copies.keys()) this.end(node);
    this.root.removeAttribute('data-draggable');
  }

  // Тач до удержания принадлежит прокрутке.
  touchHold(e) {
    if (!this.enabled || !this.layer) return null;
    const initial = this.pick(e);
    if (!initial) return null;
    return () => {
      if (!this._valid(initial, e)) return false;
      this._arm(e, initial);
      return this._start(e, this.presses.get(e.pointerId), false);
    };
  }
  _valid(p, e) {
    return this.enabled && this.layer && p.el.isConnected && this.pick(e)?.item === p.item;
  }
  _down(e) {
    this.clicks.delete(e.pointerId);
    if (!this.enabled || !this.layer || e.button !== 0 || e.altKey) return false;
    if (e.pointerType === 'touch' && typeof e.pointerId !== 'object') return false;
    const p = this.pick(e);
    if (!p) return false;
    this._arm(e, p);
    if (e.pointerType === 'touch') {
      const pr = this.presses.get(e.pointerId);
      pr.timer = setTimeout(() => this._start(e, pr, false), HOLD_MS);
    }
    // После снятия копии строка может уйти из окна виртуализации.
    return {bindTarget: false};
  }
  _arm(e, p) {
    this.presses.set(e.pointerId, {e, p, held: false});
    if (typeof e.pointerId === 'object' || this.session) return;
    this.session = new AbortController();
    const opts = {capture: true, signal: this.session.signal};
    window.addEventListener('pointermove', ev => this._move(ev), opts);
    window.addEventListener('pointerup', ev => this._up(ev), opts);
    window.addEventListener('pointercancel', ev => this._cancel(ev.pointerId), opts);
    window.addEventListener('dragenter', ev => {
      if (!Array.from(ev.dataTransfer?.types || []).includes('Files')) return;
      for (const [id, pr] of this.presses) if (typeof id === 'number' && pr.e.pointerType === 'mouse') this._cancel(id);
    }, opts);
    window.addEventListener('blur', () => this.cancel(), {signal: this.session.signal});
    document.addEventListener('selectstart', ev => { if (this.root.contains(ev.target)) ev.preventDefault(); }, opts);
    document.addEventListener('contextmenu', ev => { if (this.presses.has(ev.pointerId)) ev.preventDefault(); }, opts);
  }
  _unlisten() {
    if (!this.session) return;
    for (const id of this.presses.keys()) if (typeof id !== 'object') return;
    this.session.abort();
    this.session = null;
  }
  _move(e) {
    const pr = this.presses.get(e.pointerId);
    if (pr && !pr.held) {
      if (!e.buttons) { this._cancel(e.pointerId); return; }
      const distance = Math.hypot(e.clientX - pr.e.clientX, e.clientY - pr.e.clientY);
      if (pr.e.pointerType === 'touch') {
        if (distance > TOUCH_SLOP) this._cancel(e.pointerId);
      } else if (distance > MOUSE_SLOP) this._start(e, pr, false);
    } else if (typeof e.pointerId === 'object') this.carrying.get(e.pointerId)?.control?.input(e);
  }
  _up(e) {
    const id = e.pointerId, pr = this.presses.get(id);
    if (!pr) return;
    clearTimeout(pr.timer);
    this.presses.delete(id);
    this._unlisten();
    if (typeof id === 'object') {
      if (pr.held) this.carrying.get(id)?.control?.input(e);
      else if (this.sticky && !id.temporary && e.button === 0 && this._valid(pr.p, e)) this._start(e, pr, true);
    } else if (pr.held || this.sticky) {
      const rec = {pr};
      this.clicks.set(id, rec);
      setTimeout(() => { if (this.clicks.get(id) === rec) this.clicks.delete(id); }, CLICK_EAT_MS);
    }
  }
  _click(e) {
    const id = e.pointerId ?? 1, rec = this.clicks.get(id);
    this.clicks.delete(id);
    if (rec?.pr.held) { e.preventDefault(); e.stopPropagation(); return; }
    if (!this.sticky || e.button !== 0 || !this.enabled || !this.layer) return;
    const pr = rec?.pr || (e.pointerType === 'touch' ? {e, p: this.pick(e)} : null);
    if (pr?.p && this._valid(pr.p, e)) this._start(e, pr, true);
  }
  _start(e, pr, sticky) {
    const id = pr.e.pointerId;
    if (!this._valid(pr.p, pr.e)) { this._cancel(id); return false; }
    const {item, el} = pr.p, r = el.getBoundingClientRect();
    const sel = window.getSelection?.();
    if (typeof id === 'number' && !sticky && sel?.rangeCount && this.root.contains(sel.anchorNode)) sel.removeAllRanges();
    const node = snapshot(el, this.layer, this.context());
    const a = {node, item, el, id, sticky};
    if (sticky && typeof id === 'object') a.following = this.surface.follow(id);
    pr.held = true;
    this.copies.set(node, a);
    this.carrying.set(id, a);
    a.control = this.onStart?.({item, node, sticky, pointerId: id, pointerType: e.pointerType,
      clientX: e.clientX, clientY: e.clientY, buttons: e.buttons,
      offsetX: pr.e.clientX - r.left, offsetY: pr.e.clientY - r.top,
      connected: () => typeof id !== 'object' || id.temporary || !!this.surface?.connected(id),
      unfollow: () => { a.following?.(); a.following = null; },
      release: () => this._release(a)});
    return true;
  }
}
