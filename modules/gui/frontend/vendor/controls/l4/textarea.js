// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// TextArea — многострочный ввод. Автовысота: на ввод помечаем «грязное»,
// в фазе write тикера батчем реставим height:auto и читаем scrollHeight
// у всех грязных, потом ставим height. Один layout thrash на кадр
// (все грязные вместе), не по каждой клавише. Захват — как у TextField.
//
// Opts: {value, placeholder, disabled, invalid, minRows, maxRows,
//        maxLength, onInput, onChange}

import {Pool}    from '../l1/pool.js';
import {Ticker}  from '../l1/ticker.js';
import {bindField} from '../l1/field_input.js';
import {Capture} from '../l1/capture.js';

const dirty = new Set();

Ticker.register('write', () => {
  if (dirty.size === 0) return;
  for (const c of dirty) c._resize();
  dirty.clear();
});

function factory() {
  const node = document.createElement('div');
  node.className = 'ctrl-textarea';
  const ta = document.createElement('textarea');
  ta.className = 'ctrl-textarea__input';
  ta.rows = 1;
  node.appendChild(ta);

  const ctrl = {
    node, input: ta, opts: null, _handlers: {},

    _resize() {
      const o = this.opts || {};
      const minRows = o.minRows || 1;
      const maxRows = o.maxRows || 12;
      // Одноразовый ресет высоты, чтобы scrollHeight пересчитался.
      ta.style.height = 'auto';
      const lh = parseFloat(getComputedStyle(ta).lineHeight) || 20;
      const min = lh * minRows;
      const max = lh * maxRows;
      const wanted = Math.max(min, Math.min(max, ta.scrollHeight));
      ta.style.height = wanted + 'px';
      ta.style.overflowY = (ta.scrollHeight > max) ? 'auto' : 'hidden';
    },

    mount(host, opts) {
      this.unmount();
      host.appendChild(node);
      const onFocus = () => Capture.hold(node);
      const onBlur  = () => {
        Capture.release(node);
        const o = this.opts;
        if (o && o.onChange) o.onChange(ta.value);
      };
      const onInput = () => {
        dirty.add(this);
        Ticker.request();
        const o = this.opts;
        if (o && o.onInput) o.onInput(ta.value);
      };
      this._surface = bindField(this, node, ta, {
        input: onInput, commit: () => this.opts?.onChange?.(ta.value),
        command: e => {
          if (this.opts?.onKey?.(e) || e.defaultPrevented) return true;
          if (e.key !== 'Enter' || !this.opts?.onEnter) return false;
          if (!e.repeat) this.opts.onEnter(ta.value);
          return true;
        },
      });
      ta.addEventListener('focus', onFocus);
      ta.addEventListener('blur',  onBlur);
      ta.addEventListener('input', onInput);
      this._handlers = {onFocus, onBlur, onInput};

      this.update(opts);
      dirty.add(this); Ticker.request();
    },

    update(opts) {
      const p = opts || {};
      this.opts = Object.assign({}, this.opts || {}, p);
      const o = this.opts;
      // Как у TextField: текст — только присланный и не во время фокуса.
      if ('value' in p && !Capture.isHeld(node)) {
        const v = p.value == null ? '' : String(p.value);
        if (ta.value !== v) ta.value = v;
      }
      const ph = o.placeholder || '';
      if (ta.placeholder !== ph) ta.placeholder = ph;
      if (o.disabled && !ta.disabled) this._surface?.cancel('disabled');
      if (o.disabled) ta.setAttribute('disabled', ''); else ta.removeAttribute('disabled');
      if (o.maxLength != null) ta.maxLength = o.maxLength; else ta.removeAttribute('maxlength');
      if (o.invalid) node.dataset.invalid = ''; else node.removeAttribute('data-invalid');
      dirty.add(this); Ticker.request();
    },

    unmount() {
      dirty.delete(this);
      this._surface?.close();
      this._surface = null;
      Capture.release(node);
      const h = this._handlers;
      if (h.onFocus) {
        ta.removeEventListener('focus', h.onFocus);
        ta.removeEventListener('blur',  h.onBlur);
        ta.removeEventListener('input', h.onInput);
      }
      this._handlers = {};
    },

    reset() {
      this.unmount();
      this.opts = null;
      ta.value = '';
      ta.placeholder = '';
      ta.style.height = '';
      ta.style.overflowY = '';
      ta.removeAttribute('disabled');
      ta.removeAttribute('maxlength');
      node.removeAttribute('data-invalid');
    },
  };
  return ctrl;
}

Pool.define('textarea', factory);

export const TextArea = {
  lease() { return Pool.lease('textarea'); },
  release(c) { Pool.release('textarea', c); },
};
