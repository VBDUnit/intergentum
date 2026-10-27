// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Progress — прогресс определённый / неопределённый.
// value ∈ [0..1] → полоса растёт (через Relax → CSS-переменную --t → scaleX).
// value === null → режим «pulse»: дыхание по opacity (keyframes на opacity
// разрешены; box-shadow/filter — запрещены).
//
// Opts: {value, label}
//   value=null → неопределённый режим

import {Pool}   from '../l1/pool.js';
import {Ticker} from '../l1/ticker.js';
import {Relax}  from '../l1/relax.js';

const mounted = new Set();
Ticker.register('write', () => { for (const c of mounted) c._write(); });

function factory() {
  const node = document.createElement('div');
  node.className = 'ctrl-progress';
  node.dataset.mode = 'bar';

  const track = document.createElement('div');
  track.className = 'ctrl-progress__groove ctrl-groove';
  const fill = document.createElement('div');
  fill.className = 'ctrl-progress__fill ctrl-groove__fill';
  track.appendChild(fill);
  node.appendChild(track);

  const relaxIdx = Relax.alloc(0, 0.2, 0.002);
  let lastV = -1;

  const ctrl = {
    node, track, fill, opts: null, _relax: relaxIdx,

    _write() {
      const v = Relax.get(relaxIdx);
      if (v === lastV) return;
      lastV = v;
      node.style.setProperty('--t', v.toFixed(4));
    },

    mount(host, opts) {
      host.appendChild(node);
      mounted.add(this);
      this.update(opts);
    },

    update(opts) {
      this.opts = Object.assign({}, this.opts || {}, opts || {});
      const o = this.opts;
      if (o.value == null) {
        node.dataset.mode = 'pulse';
      } else {
        node.dataset.mode = 'bar';
        const t = Math.max(0, Math.min(1, +o.value));
        Relax.set(relaxIdx, t);
      }
    },

    unmount() { mounted.delete(this); },

    reset() {
      this.unmount();
      this.opts = null;
      node.dataset.mode = 'bar';
      Relax.jump(relaxIdx, 0);
      node.style.setProperty('--t', '0');
      lastV = -1;
    },
  };
  return ctrl;
}

Pool.define('progress', factory);

export const Progress = {
  lease() { return Pool.lease('progress'); },
  release(c) { Pool.release('progress', c); },
};
