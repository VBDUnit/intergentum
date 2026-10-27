// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Toggle — булев переключатель. Анимация ползунка — через Relax (L1.2),
// не CSS-transition (правило движка). Один общий write-колбэк на все
// смонтированные тогглы, чтобы не плодить rAF-подписок.
//
// Opts: {checked, disabled, label, onToggle(nextChecked)}

import {Pool}   from '../l1/pool.js';
import {Ticker} from '../l1/ticker.js';
import {Relax}  from '../l1/relax.js';

const mounted = new Set();

Ticker.register('write', () => {
  for (const c of mounted) c._write();
});

function factory() {
  const node = document.createElement('button');
  node.type = 'button';
  node.className = 'ctrl-toggle';
  node.dataset.checked = 'off';

  const track = document.createElement('span');
  track.className = 'ctrl-toggle__groove ctrl-groove';

  const fill = document.createElement('span');
  fill.className = 'ctrl-toggle__fill ctrl-groove__fill';

  const thumb = document.createElement('span');
  thumb.className = 'ctrl-toggle__thumb ctrl-tile';

  track.appendChild(fill);
  track.appendChild(thumb);

  const label = document.createElement('span');
  label.className = 'ctrl-toggle__label';

  node.appendChild(track);
  node.appendChild(label);

  const relaxIdx = Relax.alloc(0, 0.35, 0.005);
  let lastV = -1;

  const ctrl = {
    node, track, thumb, label, opts: null, _handler: null, _relax: relaxIdx,

    _write() {
      const v = Relax.get(relaxIdx);
      if (v === lastV) return;
      lastV = v;
      // Ползунок движется 0..1 → --t CSS-переменная, CSS сам делает transform.
      node.style.setProperty('--t', v.toFixed(3));
    },

    mount(host, opts) {
      host.appendChild(node);
      mounted.add(this);
      this.update(opts);
    },

    update(opts) {
      this.opts = Object.assign({}, this.opts || {}, opts || {});
      const o = this.opts;

      label.textContent = o.label || '';
      label.style.display = o.label ? '' : 'none';

      const on = !!o.checked;
      node.dataset.checked = on ? 'on' : 'off';
      if (o.disabled) node.setAttribute('disabled', ''); else node.removeAttribute('disabled');

      Relax.set(relaxIdx, on ? 1 : 0);

      if (this._handler) node.removeEventListener('click', this._handler);
      this._handler = (e) => {
        const cur = this.opts;
        if (!cur || cur.disabled) return;
        if (cur.onToggle) cur.onToggle(!cur.checked, e);
      };
      node.addEventListener('click', this._handler);
    },

    unmount() {
      mounted.delete(this);
      if (this._handler) node.removeEventListener('click', this._handler);
      this._handler = null;
    },

    reset() {
      this.unmount();
      this.opts = null;
      label.textContent = '';
      label.style.display = '';
      node.removeAttribute('data-checked');
      node.removeAttribute('disabled');
      Relax.jump(relaxIdx, 0);
      node.style.setProperty('--t', '0');
      lastV = -1;
    },
  };
  return ctrl;
}

Pool.define('toggle', factory);

export const Toggle = {
  lease() { return Pool.lease('toggle'); },
  release(c) { Pool.release('toggle', c); },
};
