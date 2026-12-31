// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Select — выбор из списка. Кастомный триггер + панель-выпадашка
// поверх, позиционированная fixed относительно viewport. Клавиатура:
// Space/Enter/↓ раскрывает, ↑/↓ навигация, Enter выбирает, Esc/Tab
// закрывает без выбора. Клик снаружи закрывает.
//
// Opts: {options: [{value, label, icon, disabled}], value, disabled,
//        placeholder, onChange(value, pointer)}
//
// v1: без виртуализации выпадашки (нужна при >50 позиций — оставлено
// на потом, когда придёт virt.js).

import {bindAction, inputPort, pointerKey, popupOwner, wheelUnit} from '../l1/input.js';
import {Pool} from '../l1/pool.js';

let activeSelect = null;  // открытый браузером список, дополнительные ведёт порт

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
    _owner: null,

    _renderOptions() {
      const o = this.opts;
      this._panelAction?.cancel('options');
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

    _open$(owner) {
      if (this._open) return;
      if (owner) {
        this._release = inputPort(node.ownerDocument)?.popup(owner, {
          followTaps: true,
          contains: target => node.contains(target) || panel.contains(target),
          close: () => this._close(),
          key: e => e.type === 'keydown' && this._key(e),
        });
        if (!this._release) return;
      } else {
        activeSelect?._close();
        activeSelect = this;
      }
      this._owner = owner;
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
      const cur = (this.opts.options || []).findIndex(x => x.value === this.opts.value);
      this._setHover(cur >= 0 ? cur : 0);
    },

    _close() {
      if (!this._open) return;
      panel.style.display = 'none';
      this._open = false;
      this._release?.();
      this._release = this._owner = null;
      this._panelAction.cancel('close');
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
      const owner = this._owner;
      this._close();
      const o = this.opts;
      if (o && o.onChange) o.onChange(it.value, owner);
    },

    _key(e) {
      if (this.opts.disabled || (this._open && !popupOwner(this._owner, e))) return false;
      const key = e.key || e.code;
      if (!this._open) {
        if (!['Enter',' ','Space','ArrowDown'].includes(key)) return false;
        if (!e.repeat) this._open$(pointerKey(e));
        return true;
      }
      const n = (this.opts.options || []).length;
      if (key === 'ArrowDown') this._setHover(Math.min(n - 1, this._hoverIdx + 1));
      else if (key === 'ArrowUp') this._setHover(Math.max(0, this._hoverIdx - 1));
      else if (key === 'Enter' || key === ' ' || key === 'Space') {
        if (!e.repeat) this._selectIdx(this._hoverIdx);
      } else if (key === 'Escape') this._close();
      else if (key === 'Tab') { this._close(); return false; }
      else return false;
      return true;
    },

    mount(host, opts) {
      if (this._action) this.unmount();
      host.appendChild(node);
      const enabled = () => !this.opts.disabled;
      const key = e => this._key(e);
      this._action = bindAction(node, e => {
        if (this._open) this._close();
        else this._open$(pointerKey(e));
      }, enabled, this, {
        accept: e => !this._open || popupOwner(this._owner, e),
        key, reset: () => this._close(),
      });
      const row = e => e.target?.closest?.('.ctrl-select__item');
      const accept = e => popupOwner(this._owner, e);
      const move = e => {
        const item = row(e);
        if (item && panel.contains(item) && accept(e)) this._setHover(+item.dataset.i);
      };
      this._panelAction = bindAction(panel, e => {
        const item = row(e);
        if (item) this._selectIdx(+item.dataset.i);
      }, () => this._open && enabled(), null, {
        preserveFocus: true, accept, target: row, move,
        wheel: e => {
          if (!accept(e)) return false;
          panel.scrollTop += e.deltaY * wheelUnit(e, panel.firstChild?.offsetHeight || 16, panel.clientHeight);
          return true;
        },
      });
      this._onKey = e => { if (key(e)) e.preventDefault(); };
      this._move = move;
      node.addEventListener('keydown', this._onKey);
      panel.addEventListener('mousemove', move);
      this.update(opts);
    },

    update(opts) {
      this.opts = Object.assign({}, this.opts || {}, opts || {});
      const o = this.opts;
      const found = (o.options || []).find(x => x.value === o.value);
      label.textContent = found ? (found.label || found.value) : (o.placeholder || '');
      label.dataset.placeholder = found ? '' : 'yes';
      if (o.disabled) node.setAttribute('disabled', ''); else node.removeAttribute('disabled');
      if (o.disabled) {
        this._close();
        this._action?.cancel('disabled');
      } else if (this._open) {
        this._renderOptions();
        this._setHover(Math.min(this._hoverIdx, panel.children.length - 1));
      }
    },

    unmount() {
      this._close();
      this._action?.close();
      this._panelAction?.close();
      this._action = this._panelAction = null;
      node.removeEventListener('keydown', this._onKey);
      panel.removeEventListener('mousemove', this._move);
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
