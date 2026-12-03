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
//     onStart(info), onArm?(), onEnd?(info) // начало / нажатие взято / endDrag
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

import { attachTouchScroll } from './touch_scroll.js';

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
    this.pick = o.pick;
    this.context = o.context || (() => ({}));
    this.onStart = o.onStart;
    this.onEnd = o.onEnd || null;
    this.layer = o.layer || null;
    this.enabled = !!o.enabled;
    this.active = null;          // {node, item, el}
    this._press = null;
    this._eatUntil = 0;
    this._down = (e) => { this._eatUntil = 0; this._onDown(e); };
    this._moveW = (e) => this._onMove(e);
    this._upW = (e) => this._onUp(e);
    this._block = (e) => { if (this._press || this._held) { e.preventDefault(); } };
    this._wheel = (e) => { if (this._held) { e.preventDefault(); e.stopPropagation(); } };
    this._click = (e) => { if (performance.now() < this._eatUntil && (e.pointerId == null || e.pointerId === this._releasedId)) { e.preventDefault(); e.stopPropagation(); this._eatUntil = 0; } };
    this._native = (e) => { if (this.enabled && this.layer) e.preventDefault(); };
    this.root.addEventListener('pointerdown', this._down);
    this.root.addEventListener('dragstart', this._native);
    this.root.addEventListener('wheel', this._wheel, {capture: true, passive: false});
    document.addEventListener('click', this._click, true);
    if (!o.surfaceOwnsTouch) {
      this._touch = attachTouchScroll(this.root, {hold: e => this.touchHold(e)});
    }
    this._sync();
  }

  setLayer(el) { this.layer = el || null; this._sync(); }
  setEnabled(on) { this.enabled = !!on; if (!this.enabled) this._cancelPress(); this._sync(); }
  _sync() { this.root.toggleAttribute('data-draggable', !!(this.enabled && this.layer)); }

  // Конец перетаскивания (хозяин): убрать копию, вернуть исходному элементу вид.
  end(node) {
    const a = this.active;
    if (!a || (node && node !== a.node)) { if (node && node.parentNode) node.remove(); return false; }
    this.active = null;
    if (a.node.parentNode) a.node.remove();
    if (this.onEnd) this.onEnd(a);
    return true;
  }

  destroy() {
    this._touch?.destroy();
    this._cancelPress();
    this._held = 0;
    this._unlisten();
    if (this.active) this.end(this.active.node);
    this.root.removeEventListener('pointerdown', this._down);
    this.root.removeEventListener('dragstart', this._native);
    this.root.removeEventListener('wheel', this._wheel, {capture: true});
    document.removeEventListener('click', this._click, true);
    this.root.removeAttribute('data-draggable');
  }

  // The scrolling surface arbitrates touch hold versus pan before taking the item.
  touchHold(e) {
    if (!this.enabled || !this.layer || this.active || this._press) return null;
    const initial = this.pick(e);
    if (!initial) return null;
    return () => {
      const current = this.pick(e);
      if (!this.enabled || !this.layer || !current || current.item !== initial.item || !initial.el.isConnected) return false;
      this._arm(e, current);
      this._start(e);
      return true;
    };
  }

  _onDown(e) {
    if (e.pointerType === 'touch') return;
    if (!this.enabled || !this.layer || this._press || this.active) return;
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    if (e.altKey) return;
    const p = this.pick(e);
    if (!p) return;
    this._arm(e, p);
  }

  _arm(e, p) {
    this._press = {id: e.pointerId, type: e.pointerType, x: e.clientX, y: e.clientY, p};
    window.addEventListener('pointermove', this._moveW, true);
    window.addEventListener('pointerup', this._upW, true);
    window.addEventListener('pointercancel', this._upW, true);
    document.addEventListener('selectstart', this._block, true);
    document.addEventListener('contextmenu', this._block, true);
  }

  _onMove(e) {
    const pr = this._press;
    if (!pr || e.pointerId !== pr.id) return;
    const d = Math.hypot(e.clientX - pr.x, e.clientY - pr.y);

    if (d > MOUSE_SLOP) this._start(e);
  }

  _onUp(e) {
    const pr = this._press;
    if (pr && e.pointerId === pr.id) { this._cancelPress(); return; }
    if (this._held && e.pointerId === this._held) {
      this._releasedId = e.pointerId;
      this._held = 0;
      this._eatUntil = performance.now() + CLICK_EAT_MS;
      this._unlisten();
    }
  }

  _cancelPress() {
    const pr = this._press;
    if (!pr) return;
    this._press = null;
    if (!this._held) this._unlisten();
  }

  _unlisten() {
    window.removeEventListener('pointermove', this._moveW, true);
    window.removeEventListener('pointerup', this._upW, true);
    window.removeEventListener('pointercancel', this._upW, true);
    document.removeEventListener('selectstart', this._block, true);
    document.removeEventListener('contextmenu', this._block, true);
  }

  // Чтение раскладки — здесь, в обработчике события.
  _start(e) {
    const pr = this._press;
    this._press = null;
    const {item, el} = pr.p;
    if (!el.isConnected) { this._unlisten(); return; }
    const sel = window.getSelection && window.getSelection();
    if (sel && sel.rangeCount) sel.removeAllRanges();
    const r = el.getBoundingClientRect();
    const node = snapshot(el, this.layer, this.context());
    this._held = pr.id;
    this.active = {node, item, el};
    if (this.onStart) this.onStart({item, node, pointerId: pr.id, clientX: e.clientX, clientY: e.clientY,
                                    offsetX: pr.x - r.left, offsetY: pr.y - r.top});
  }
}
