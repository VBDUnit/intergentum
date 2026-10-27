// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Chip — компактная метка/токен: тег, автор, вложение {GUID}.{ext},
// статус. Опциональные иконка и крестик удаления. Основа для бейджей meta.
//
// Opts: {label, kind, icon, closable, title, onClick, onClose}
//   kind: 'default' | 'mono' | 'ghost' | 'strong'  (по умолчанию 'default')

import {Pool} from '../l1/pool.js';

function factory() {
  const node = document.createElement('span');
  node.className = 'ctrl-chip';

  const iconEl = document.createElement('span');
  iconEl.className = 'ctrl-chip__icon';
  iconEl.style.display = 'none';

  const labelEl = document.createElement('span');
  labelEl.className = 'ctrl-chip__label';

  const closeEl = document.createElement('span');
  closeEl.className = 'ctrl-chip__close';
  closeEl.textContent = '×';
  closeEl.style.display = 'none';

  node.appendChild(iconEl);
  node.appendChild(labelEl);
  node.appendChild(closeEl);

  const ctrl = {
    node, iconEl, labelEl, closeEl, opts: null, _handler: null,

    mount(host, opts) {
      host.appendChild(node);
      this.update(opts);
    },

    update(opts) {
      // Сливаем (договор раздела 3): update({label}) не теряет onClick и kind.
      this.opts = Object.assign({}, this.opts || {}, opts || {});
      const o = this.opts;

      node.dataset.kind = o.kind || 'default';
      labelEl.textContent = o.label || '';

      if (o.icon) {
        iconEl.style.display = '';
        const u = 'url("' + o.icon + '")';
        iconEl.style.maskImage = u;
        iconEl.style.webkitMaskImage = u;
      } else {
        iconEl.style.display = 'none';
        iconEl.style.maskImage = '';
        iconEl.style.webkitMaskImage = '';
      }

      closeEl.style.display = o.closable ? '' : 'none';
      if (o.title != null) node.title = o.title; else node.removeAttribute('title');
      if (o.onClick) node.dataset.clickable = ''; else node.removeAttribute('data-clickable');

      if (this._handler) node.removeEventListener('click', this._handler);
      this._handler = (e) => {
        const cur = this.opts;
        if (!cur) return;
        if (e.target === closeEl) {
          e.stopPropagation();
          if (cur.onClose) cur.onClose(e);
        } else if (cur.onClick) {
          cur.onClick(e);
        }
      };
      node.addEventListener('click', this._handler);
    },

    unmount() {
      if (this._handler) node.removeEventListener('click', this._handler);
      this._handler = null;
    },

    reset() {
      this.unmount();
      this.opts = null;
      labelEl.textContent = '';
      iconEl.style.display = 'none';
      iconEl.style.maskImage = '';
      iconEl.style.webkitMaskImage = '';
      closeEl.style.display = 'none';
      node.removeAttribute('data-kind');
      node.removeAttribute('data-clickable');
      node.removeAttribute('title');
    },
  };
  return ctrl;
}

Pool.define('chip', factory);

export const Chip = {
  lease() { return Pool.lease('chip'); },
  release(c) { Pool.release('chip', c); },
};
