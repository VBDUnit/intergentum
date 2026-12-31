// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// TextField — однострочный ввод. Захват (L1.7) на время фокуса: пока
// пользователь в редакторе, внешние update() не перебивают его текст.
//
// Opts: {value, placeholder, disabled, invalid, maxLength, onInput, onChange, onEnter}
//   onInput  — на каждый ввод
//   onChange — на blur
//   onEnter  — на Enter

import {Pool}    from '../l1/pool.js';
import {bindField} from '../l1/field_input.js';
import {Capture} from '../l1/capture.js';

function factory() {
  const node = document.createElement('div');
  node.className = 'ctrl-textfield';
  const input = document.createElement('input');
  input.type = 'text';
  input.className = 'ctrl-textfield__input';
  node.appendChild(input);

  const ctrl = {
    node, input, opts: null, _handlers: {},

    mount(host, opts) {
      this.unmount();
      host.appendChild(node);
      const onFocus = () => Capture.hold(node);
      const onBlur = () => {
        Capture.release(node);
        const o = this.opts;
        if (o && o.onChange) o.onChange(input.value);
      };
      const onInput = () => {
        const o = this.opts;
        if (o && o.onInput) o.onInput(input.value);
      };
      const onKey = (e) => {
        const o = this.opts;
        if (e.key === 'Enter' && !e.repeat && !e.isComposing && e.keyCode !== 229 && o && o.onEnter) o.onEnter(input.value);
      };
      this._surface = bindField(this, node, input, {
        input: onInput, commit: () => this.opts?.onChange?.(input.value),
        command: e => {
          if (this.opts?.onKey?.(e) || e.defaultPrevented) return true;
          if (e.key !== 'Enter' || !this.opts?.onEnter) return false;
          if (!e.repeat) this.opts.onEnter(input.value);
          return true;
        },
      });
      input.addEventListener('focus',   onFocus);
      input.addEventListener('blur',    onBlur);
      input.addEventListener('input',   onInput);
      input.addEventListener('keydown', onKey);
      this._handlers = {onFocus, onBlur, onInput, onKey};

      this.update(opts);
    },

    update(opts) {
      const p = opts || {};
      this.opts = Object.assign({}, this.opts || {}, p);
      const o = this.opts;
      // Текст пишется, только когда его ПРИСЛАЛИ: смена placeholder или
      // подписи на лету (Л-5) не должна откатывать набранное к старому value.
      // И не пока в фокусе (захват).
      if ('value' in p && !Capture.isHeld(node)) {
        const v = p.value == null ? '' : String(p.value);
        if (input.value !== v) input.value = v;
      }
      const ph = o.placeholder || '';
      if (input.placeholder !== ph) input.placeholder = ph;
      if (o.disabled && !input.disabled) this._surface?.cancel('disabled');
      if (o.disabled) input.setAttribute('disabled', ''); else input.removeAttribute('disabled');
      if (o.maxLength != null) input.maxLength = o.maxLength; else input.removeAttribute('maxlength');
      if (o.invalid) node.dataset.invalid = ''; else node.removeAttribute('data-invalid');
    },

    unmount() {
      this._surface?.close();
      this._surface = null;
      Capture.release(node);
      const h = this._handlers;
      if (h.onFocus) {
        input.removeEventListener('focus',   h.onFocus);
        input.removeEventListener('blur',    h.onBlur);
        input.removeEventListener('input',   h.onInput);
        input.removeEventListener('keydown', h.onKey);
      }
      this._handlers = {};
    },

    reset() {
      this.unmount();
      this.opts = null;
      input.value = '';
      input.placeholder = '';
      input.removeAttribute('disabled');
      input.removeAttribute('maxlength');
      node.removeAttribute('data-invalid');
    },
  };
  return ctrl;
}

Pool.define('textfield', factory);

export const TextField = {
  lease() { return Pool.lease('textfield'); },
  release(c) { Pool.release('textfield', c); },
};
