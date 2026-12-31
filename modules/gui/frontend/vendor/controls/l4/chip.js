// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Chip — компактная метка/токен: тег, автор, вложение {GUID}.{ext},
// статус. Опциональные иконка и крестик удаления. Основа для бейджей meta.
//
// Opts: {label, kind, icon, closable, title, onClick, onClose}
//   kind: 'default' | 'mono' | 'ghost' | 'strong'  (по умолчанию 'default')

import {bindAction} from '../l1/input.js';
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
    node, iconEl, labelEl, closeEl, opts: null,

    mount(host, opts) {
      this.unmount();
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

      // Метка и её крестик — разные цели. Обе сохраняют фокус поля.
      if (o.onClick && !this._main) {
        this._main = bindAction(node, e => this.opts.onClick(e), () => !!this.opts.onClick,
          null, {preserveFocus: true, accept: e => !closeEl.contains(e.target)});
      } else if (!o.onClick) { this._main?.close(); this._main = null; }
      if (o.closable && !this._close) {
        this._close = bindAction(closeEl, e => {
          e.stopPropagation?.();
          this.opts.onClose?.(e);
        }, () => !!this.opts.closable, null, {preserveFocus: true});
      } else if (!o.closable) { this._close?.close(); this._close = null; }
    },

    unmount() {
      this._main?.close(); this._main = null;
      this._close?.close(); this._close = null;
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
