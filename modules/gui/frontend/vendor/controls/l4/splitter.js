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
import {bindDrag} from '../l1/drag.js';

function factory() {
  const node = document.createElement('div');
  node.className = 'ctrl-splitter';
  node.dataset.orient = 'vertical';
  const grip = document.createElement('div');
  grip.className = 'ctrl-splitter__grip';
  node.appendChild(grip);

  const ctrl = {
    node, grip, opts: null,
    get dragging() { return !!this._drag?.active; },
    mount(host, opts) {
      if (this._drag) this.unmount();
      host.appendChild(node);
      let x, y;
      this._drag = bindDrag(this, node, {
        enabled: () => !this.opts.disabled,
        claim: e => this.opts.claimPointer?.(e, this),
        start: e => {
          x = e.clientX; y = e.clientY;
          node.dataset.dragging = '';
          this.opts.onDragStart?.();
        },
        move: e => this.opts.onDrag?.(e.clientX - x, e.clientY - y),
        end: cancelled => {
          node.removeAttribute('data-dragging');
          this.opts.onDragEnd?.(cancelled);
        },
      });
      this.update(opts);
    },

    update(opts) {
      this.opts = Object.assign({}, this.opts || {}, opts || {});
      const o = this.opts;
      node.dataset.orient = o.orient || 'vertical';
      if (o.disabled) this.cancelDrag();
      if (o.disabled) node.setAttribute('disabled', ''); else node.removeAttribute('disabled');
      if (o.grip === 'hover' || o.grip === 'always') node.dataset.grip = o.grip; else delete node.dataset.grip;
    },

    cancelDrag() { this._drag?.cancel(); },

    unmount() {
      this._drag?.close();
      this._drag = null;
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
