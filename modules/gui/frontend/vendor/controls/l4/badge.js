// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Badge — числовой индикатор. При превышении max рендерит «max+».
// Opts: {count, max, kind, hideZero, title}
//   kind: 'default' | 'accent' | 'danger' | 'ghost'

import {Pool} from '../l1/pool.js';

function factory() {
  const node = document.createElement('span');
  node.className = 'ctrl-badge';
  const ctrl = {
    node, opts: null,
    mount(host, opts) { host.appendChild(node); this.update(opts); },
    update(opts) {
      this.opts = Object.assign({}, this.opts || {}, opts || {});
      const o = this.opts;
      const max = o.max || 99;
      const n = Math.max(0, o.count | 0);
      node.textContent = n > max ? `${max}+` : String(n);
      node.dataset.kind = o.kind || 'default';
      node.style.display = (n === 0 && o.hideZero) ? 'none' : '';
      if (o.title != null) node.title = o.title; else node.removeAttribute('title');
    },
    unmount() {},
    reset() {
      this.opts = null;
      node.textContent = '';
      node.style.display = '';
      node.removeAttribute('data-kind');
      node.removeAttribute('title');
    },
  };
  return ctrl;
}

Pool.define('badge', factory);

export const Badge = {
  lease() { return Pool.lease('badge'); },
  release(c) { Pool.release('badge', c); },
};
