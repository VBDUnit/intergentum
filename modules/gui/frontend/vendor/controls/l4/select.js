// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Select — выбор из списка. Кастомный триггер + панель-выпадашка
// поверх, позиционированная fixed относительно viewport. Клавиатура:
// Space/Enter/↓ раскрывает, ↑/↓ навигация, Enter выбирает, Esc/Tab
// закрывает без выбора. Клик снаружи закрывает.
//
// Opts: {options: [{value, label, icon, disabled}], value, disabled,
//        placeholder, onChange(value)}
//
// v1: без виртуализации выпадашки (нужна при >50 позиций — оставлено
// на потом, когда придёт virt.js).

import {Pool} from '../l1/pool.js';

let activeSelect = null;  // единственный открытый Select

function docClick(e) {
  if (activeSelect && !activeSelect.node.contains(e.target) &&
      !activeSelect.panel.contains(e.target)) {
    activeSelect._close();
  }
}
document.addEventListener('mousedown', docClick, true);

function factory() {
  const node = document.createElement('button');
  node.type = 'button';
  node.className = 'ctrl-select';

  const label = document.createElement('span');
  label.className = 'ctrl-select__label';
  const chev = document.createElement('span');
  chev.className = 'ctrl-select__chev';
  chev.textContent = '▾';
  node.appendChild(label);
  node.appendChild(chev);

  const panel = document.createElement('div');
  panel.className = 'ctrl-select__panel';
  panel.style.display = 'none';
  panel.style.position = 'fixed';
  panel.style.top = '0'; panel.style.left = '0';
  document.body.appendChild(panel);

  const ctrl = {
    node, panel, label, opts: null, _open: false, _hoverIdx: -1,
    _handlers: {},

    _renderOptions() {
      const o = this.opts;
      panel.innerHTML = '';
      const opts = (o && o.options) || [];
      for (let i = 0; i < opts.length; i++) {
        const it = opts[i];
        const row = document.createElement('div');
        row.className = 'ctrl-select__item';
        row.dataset.i = String(i);
        if (it.value === (o && o.value)) row.dataset.selected = '';
        if (it.disabled) row.dataset.disabled = '';
        if (it.icon) {
          const ic = document.createElement('span');
          ic.className = 'ctrl-select__item-icon';
          const u = 'url("' + it.icon + '")';
          ic.style.maskImage = u; ic.style.webkitMaskImage = u;
          row.appendChild(ic);
        }
        const lb = document.createElement('span');
        lb.textContent = it.label != null ? it.label : it.value;
        row.appendChild(lb);
        panel.appendChild(row);
      }
    },

    _position() {
      const r = node.getBoundingClientRect();
      const pr = panel.getBoundingClientRect();
      const h = window.innerHeight;
      let y = r.bottom + 4;
      if (y + pr.height > h - 4) y = Math.max(4, r.top - pr.height - 4);
      panel.style.transform = `translate(${r.left.toFixed(1)}px, ${y.toFixed(1)}px)`;
      panel.style.minWidth = r.width + 'px';
    },

    _open$() {
      if (this._open) return;
      if (activeSelect && activeSelect !== this) activeSelect._close();
      // Наследовать тему и hue от триггера — панель живёт в body и по
      // умолчанию видит только глобальные :root-значения.
      const themeEl = node.closest('[data-theme]');
      panel.dataset.theme = themeEl ? themeEl.dataset.theme : 'light';
      const shapeEl = node.closest('[data-shape]');
      panel.dataset.shape = shapeEl ? shapeEl.dataset.shape : 'warm';
      const hue = getComputedStyle(node).getPropertyValue('--own-hue').trim();
      if (hue) panel.style.setProperty('--own-hue', hue);
      this._renderOptions();
      panel.style.display = '';
      this._open = true;
      this._position();
      node.dataset.open = '';
      activeSelect = this;
      const cur = (this.opts.options || []).findIndex(x => x.value === this.opts.value);
      this._setHover(cur >= 0 ? cur : 0);
    },

    _close() {
      if (!this._open) return;
      panel.style.display = 'none';
      this._open = false;
      node.removeAttribute('data-open');
      this._hoverIdx = -1;
      if (activeSelect === this) activeSelect = null;
    },

    _setHover(i) {
      const rows = panel.children;
      if (this._hoverIdx >= 0 && rows[this._hoverIdx])
        rows[this._hoverIdx].removeAttribute('data-hover');
      this._hoverIdx = i;
      if (i >= 0 && rows[i]) rows[i].dataset.hover = '';
    },

    _selectIdx(i) {
      const opts = (this.opts && this.opts.options) || [];
      const it = opts[i];
      if (!it || it.disabled) return;
      this._close();
      const o = this.opts;
      if (o && o.onChange) o.onChange(it.value);
    },

    mount(host, opts) {
      host.appendChild(node);

      const onClick = () => {
        const cur = this.opts;
        if (!cur || cur.disabled) return;
        this._open ? this._close() : this._open$();
      };
      const onKey = (e) => {
        const cur = this.opts;
        if (!cur || cur.disabled) return;
        if (!this._open) {
          if (e.key === 'Enter' || e.key === ' ' || e.key === 'ArrowDown') {
            e.preventDefault(); this._open$();
          }
          return;
        }
        const n = (cur.options || []).length;
        if (e.key === 'ArrowDown') { e.preventDefault(); this._setHover(Math.min(n - 1, this._hoverIdx + 1)); }
        else if (e.key === 'ArrowUp') { e.preventDefault(); this._setHover(Math.max(0, this._hoverIdx - 1)); }
        else if (e.key === 'Enter')   { e.preventDefault(); this._selectIdx(this._hoverIdx); }
        else if (e.key === 'Escape')  { e.preventDefault(); this._close(); }
      };
      const onPanelClick = (e) => {
        const row = e.target.closest('.ctrl-select__item');
        if (!row) return;
        this._selectIdx(+row.dataset.i);
      };
      const onPanelMove = (e) => {
        const row = e.target.closest('.ctrl-select__item');
        if (!row) return;
        this._setHover(+row.dataset.i);
      };

      node.addEventListener('click', onClick);
      node.addEventListener('keydown', onKey);
      panel.addEventListener('click', onPanelClick);
      panel.addEventListener('mousemove', onPanelMove);
      this._handlers = {onClick, onKey, onPanelClick, onPanelMove};

      this.update(opts);
    },

    update(opts) {
      this.opts = Object.assign({}, this.opts || {}, opts || {});
      const o = this.opts;
      const found = (o.options || []).find(x => x.value === o.value);
      label.textContent = found ? (found.label || found.value) : (o.placeholder || '');
      label.dataset.placeholder = found ? '' : 'yes';
      if (o.disabled) node.setAttribute('disabled', ''); else node.removeAttribute('disabled');
      if (this._open) this._renderOptions();
    },

    unmount() {
      this._close();
      const h = this._handlers;
      if (h.onClick) {
        node.removeEventListener('click',   h.onClick);
        node.removeEventListener('keydown', h.onKey);
        panel.removeEventListener('click',     h.onPanelClick);
        panel.removeEventListener('mousemove', h.onPanelMove);
      }
      this._handlers = {};
    },

    reset() {
      this.unmount();
      this.opts = null;
      label.textContent = '';
      label.removeAttribute('data-placeholder');
      panel.innerHTML = '';
      node.removeAttribute('disabled');
    },
  };
  return ctrl;
}

Pool.define('select', factory);

export const Select = {
  lease() { return Pool.lease('select'); },
  release(c) { Pool.release('select', c); },
};
