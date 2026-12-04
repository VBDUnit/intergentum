// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Splitter — разделитель панелей с drag. Управляет позицией снаружи:
// сам не двигает соседей. Только сообщает delta от начала drag'а —
// приложение решает, как расширить/сжать соседей. Захват (L1.7):
// пока идёт drag, Capture.hold(node), внешние дельты по нему копятся.
//
// Opts: {orient: 'vertical'|'horizontal', disabled, grip,
//        onDrag(dx, dy), onDragStart(), onDragEnd()}
//   grip — хват в покое (Л-22): 'always' виден | 'hover' только при наведении
//          и пока тащат | не задан — по токену темы --splitter-grip-rest (1).
//   vertical — вертикальная линия, drag по X
//   horizontal — горизонтальная линия, drag по Y

import {Pool}    from '../l1/pool.js';
import {Capture} from '../l1/capture.js';

function factory() {
  const node = document.createElement('div');
  node.className = 'ctrl-splitter';
  node.dataset.orient = 'vertical';
  const grip = document.createElement('div');
  grip.className = 'ctrl-splitter__grip';
  node.appendChild(grip);

  const ctrl = {
    node, grip, opts: null, _handlers: {},
    _dragging: false, _startX: 0, _startY: 0,

    mount(host, opts) {
      host.appendChild(node);

      const onDown = (e) => {
        const cur = this.opts;
        if (!cur || cur.disabled || this._dragging || e.isPrimary === false) return;
        this._pointerId = e.pointerId;
        this._dragging = true;
        this._startX = e.clientX;
        this._startY = e.clientY;
        node.dataset.dragging = '';
        Capture.hold(node);
        try { node.setPointerCapture(e.pointerId); } catch (_) {}
        if (cur.onDragStart) cur.onDragStart();
      };
      const onMove = (e) => {
        if (!this._dragging || this._pointerId !== e.pointerId) return;
        const cur = this.opts;
        if (cur && cur.onDrag) cur.onDrag(e.clientX - this._startX, e.clientY - this._startY);
      };
      const onUp = (e) => {
        if (!this._dragging || this._pointerId !== e.pointerId) return;
        this._dragging = false;
        node.removeAttribute('data-dragging');
        Capture.release(node);
        try { node.releasePointerCapture(e.pointerId); } catch (_) {}
        const cur = this.opts;
        if (cur && cur.onDragEnd) cur.onDragEnd();
      };

      node.addEventListener('pointerdown',   onDown);
      node.addEventListener('pointermove',   onMove);
      node.addEventListener('pointerup',     onUp);
      node.addEventListener('pointercancel', onUp);
      node.addEventListener('lostpointercapture', onUp);
      this._handlers = {onDown, onMove, onUp};

      this.update(opts);
    },

    update(opts) {
      this.opts = Object.assign({}, this.opts || {}, opts || {});
      const o = this.opts;
      node.dataset.orient = o.orient || 'vertical';
      if (o.disabled) node.setAttribute('disabled', ''); else node.removeAttribute('disabled');
      if (o.grip === 'hover' || o.grip === 'always') node.dataset.grip = o.grip; else delete node.dataset.grip;
    },

    unmount() {
      const h = this._handlers;
      if (h.onDown) {
        node.removeEventListener('pointerdown',   h.onDown);
        node.removeEventListener('pointermove',   h.onMove);
        node.removeEventListener('pointerup',     h.onUp);
        node.removeEventListener('pointercancel', h.onUp);
        node.removeEventListener('lostpointercapture', h.onUp);
      }
      this._handlers = {};
      if (this._dragging) Capture.release(node);
      this._dragging = false;
      node.removeAttribute('data-dragging');
    },

    reset() {
      this.unmount();
      this.opts = null;
      node.removeAttribute('data-orient');
      node.removeAttribute('disabled');
      delete node.dataset.grip;
    },
  };
  return ctrl;
}

Pool.define('splitter', factory);

export const Splitter = {
  lease() { return Pool.lease('splitter'); },
  release(c) { Pool.release('splitter', c); },
};
