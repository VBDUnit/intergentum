// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Button — атомарный контрол «действие». Плоский класс через фабрику Pool.
// Внутренняя разметка построена один раз в фабрике и переиспользуется
// пулом; update() меняет только атрибуты и текст, не структуру DOM.
//
// Opts: {label, variant, icon, disabled, busy, title, onClick}
//   variant: 'primary' | 'ghost' | 'icon' | 'danger'   (по умолчанию primary)
//   icon:    URL SVG-файла  (только статичная картинка через background-image)
//   busy:    true → пульсация лейбла (opacity keyframes, без layout/shadow)

import {Pool} from '../l1/pool.js';
import {bindAction} from '../l1/input.js';

function factory() {
  const node = document.createElement('button');
  node.className = 'ctrl-btn';
  node.type = 'button';

  const iconEl = document.createElement('span');
  iconEl.className = 'ctrl-btn__icon';
  iconEl.style.display = 'none';

  const labelEl = document.createElement('span');
  labelEl.className = 'ctrl-btn__label';

  node.appendChild(iconEl);
  node.appendChild(labelEl);

  const ctrl = {
    node, iconEl, labelEl, opts: null, _action: null,

    mount(host, opts) {
      this.unmount();
      host.appendChild(node);
      this.update(opts);
      const enabled = () => this.opts && !this.opts.disabled && !this.opts.busy && !!this.opts.onClick;
      this._action = bindAction(node, e => this.opts.onClick(e), enabled, this);
    },

    update(opts) {
      // СЛИВАЕМ, а не заменяем. Замена целиком значит, что обновление одного
      // поля (например label) МОЛЧА теряет onClick и variant — кнопка
      // остаётся на месте, но перестаёт работать. Остальные атомы либы
      // (композер, скроллбар, iframe-слот) сливают — Button был исключением.
      this.opts = Object.assign({}, this.opts || {}, opts || {});
      const o = this.opts;

      if (o.disabled || o.busy || !o.onClick) this._action?.cancel('disabled');
      node.dataset.variant = o.variant || 'primary';
      if (o.disabled) node.setAttribute('disabled', ''); else node.removeAttribute('disabled');
      if (o.busy) node.dataset.busy = ''; else node.removeAttribute('data-busy');

      labelEl.textContent = o.label || '';
      labelEl.style.display = o.label ? '' : 'none';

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

      if (o.title != null) node.title = o.title; else node.removeAttribute('title');
    },

    unmount() {
      this._action?.close();
      this._action = null;
    },

    reset() {
      this.unmount();
      this.opts = null;
      labelEl.textContent = '';
      labelEl.style.display = '';
      iconEl.style.display = 'none';
      iconEl.style.maskImage = '';
      iconEl.style.webkitMaskImage = '';
      node.removeAttribute('data-variant');
      node.removeAttribute('data-busy');
      node.removeAttribute('disabled');
      node.removeAttribute('title');
    },
  };
  return ctrl;
}

Pool.define('btn', factory);

export const Button = {
  lease() { return Pool.lease('btn'); },
  release(c) { Pool.release('btn', c); },
};
