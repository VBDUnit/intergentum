// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// ColorPalette — выбор цвета из палитры (вид 1). Атом из пула.
//
// Opts: {value: '#RRGGBB[AA]', colors?: [{hex, name}], standard?: [{hex, name}] | false,
//        alpha, columns: 12, disabled, onChange(hex), lod}
//   colors   — основная сетка; по умолчанию именованные цвета CSS (l1/color.js).
//   standard — короткий ряд снизу; false — без него. С alpha в нём есть
//              «прозрачный» (шахматка).
// Клавиатура: стрелки по сетке, Home/End, Enter/пробел — выбрать.
// LOD: 2 — выбор; 1 — только показ (без наведения и щелчков); 0 — силуэт
// (одна плашка текущего цвета, сетки в DOM нет).

import {bindControl} from '../l1/input.js';
import {Pool}  from '../l1/pool.js';
import {Texts} from '../l1/texts.js';
import {parseHex, toHex, toCss, isLight, NAMED_COLORS, STANDARD_COLORS} from '../l1/color.js';

function factory() {
  const node = document.createElement('div');
  node.className = 'ctrl-cpal';
  node.dataset.lod = '2';
  const ttlA = document.createElement('div'); ttlA.className = 'ctrl-cpal__title';
  const gridA = document.createElement('div'); gridA.className = 'ctrl-cpal__grid'; gridA.setAttribute('role', 'listbox');
  const ttlS = document.createElement('div'); ttlS.className = 'ctrl-cpal__title';
  const gridS = document.createElement('div'); gridS.className = 'ctrl-cpal__grid'; gridS.setAttribute('role', 'listbox');
  const sil = document.createElement('div'); sil.className = 'ctrl-cpal__sil';
  node.append(ttlA, gridA, ttlS, gridS, sil);

  let built = '';             // ключ набора образцов — пересборка только при смене
  let cells = [];             // все образцы по порядку (обе сетки)

  const sw = (c) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'ctrl-cpal__sw';
    b.setAttribute('role', 'option');
    b.dataset.hex = c.hex;
    b.title = c.name ? c.name + ' · ' + c.hex : c.hex;
    b.setAttribute('aria-label', b.title);
    const col = parseHex(c.hex, true);
    if (col.a < 1) b.dataset.alpha = '';
    if (isLight(col)) b.dataset.light = '';
    b.style.setProperty('--sw', toCss(col));
    b.tabIndex = -1;
    return b;
  };

  const ctrl = {
    node, opts: null, lod: 2,

    mount(host, opts) {
      host.appendChild(node);
      let current, presses;
      const at = e => e.target?.closest('.ctrl-cpal__sw');
      const set = (key, b) => {
        const old = current?.get(key);
        current?.delete(key);
        if (old && ![...current.values()].includes(old)) old.removeAttribute('data-pointer-focus');
        if (b) {
          (current ??= new Map()).set(key, b);
          b.setAttribute('data-pointer-focus', '');
        }
      };
      this._surface = bindControl(this, node, {
        focusable: () => this.lod === 2 && !this.opts.disabled,
        focusWithin(key, target) {
          set(key, target && (current?.get(key) || cells.find(b => b.tabIndex === 0)));
        },
        pointerdown(e) {
          const b = at(e);
          if (!b || e.button !== 0 || this.lod < 2 || this.opts.disabled) return false;
          (presses ??= new Map()).set(e.pointerId, b);
          set(e.pointerId, b);
          return true;
        },
        pointercancel(e) { presses?.delete(e.pointerId); },
        pointerup: e => {
          const b = presses?.get(e.pointerId);
          presses?.delete(e.pointerId);
          if (b && b === at(e)) this._pick(b.dataset.hex);
        },
        key: e => {
          const b = current?.get(e.pointerId);
          if (e.type !== 'keydown' || !b) return false;
          this._onKey(e, b, next => set(e.pointerId, next));
          return e.defaultPrevented;
        },
      });
      this._click = (e) => {
        const b = e.target.closest('.ctrl-cpal__sw');
        if (!b || this.lod < 2 || (this.opts && this.opts.disabled)) return;
        this._pick(b.dataset.hex, b);
      };
      this._key = (e) => this._onKey(e);
      node.addEventListener('click', this._click);
      node.addEventListener('keydown', this._key);
      this.update(opts);
    },

    update(patch) {
      this.opts = Object.assign({columns: 12}, this.opts || {}, patch || {});
      const o = this.opts;
      if (o.lod != null && o.lod !== this.lod) this.onLODChanged(o.lod);
      node.style.setProperty('--cpal-cols', String(o.columns));
      node.toggleAttribute('disabled', !!o.disabled);
      const main = o.colors || NAMED_COLORS;
      let std = o.standard === false ? [] : (o.standard || STANDARD_COLORS);
      if (o.alpha && o.standard !== false && !std.some((c) => /^#[0-9A-F]{6}00$/i.test(c.hex))) std = [{hex: '#FFFFFF00', name: Texts.t('color.transparent')}].concat(std);
      const key = (o.alpha ? 'a' : '') + main.map((c) => c.hex).join() + '|' + std.map((c) => c.hex).join();
      if (key !== built || o.disabled) this._surface?.cancel('palette');
      if (key !== built && this.lod > 0) {
        built = key;
        gridA.textContent = ''; gridS.textContent = '';
        cells = [];
        for (const c of main) { const b = sw(c); gridA.appendChild(b); cells.push(b); }
        for (const c of std) { const b = sw(c); gridS.appendChild(b); cells.push(b); }
        ttlS.hidden = gridS.hidden = std.length === 0;
        node.style.setProperty('--cpal-rows', String(Math.max(1, Math.ceil(main.length / o.columns))));
      }
      this._relabel();
      this._mark();
    },

    // Отметить выбранный; фокус-обход — на нём (или на первом).
    _mark() {
      const o = this.opts, v = parseHex(o.value, o.alpha);
      const hex = v ? toHex(v, o.alpha) : '';
      let sel = null;
      for (const b of cells) {
        const on = toHex(parseHex(b.dataset.hex, o.alpha), o.alpha) === hex;
        b.setAttribute('aria-selected', on ? 'true' : 'false');
        if (on && !sel) sel = b;
      }
      for (const b of cells) b.tabIndex = -1;
      (sel || cells[0] || {}).tabIndex = 0;
      sil.style.setProperty('--sw', v ? toCss(v) : 'transparent');
    },

    _pick(hex, b) {
      const o = this.opts;
      const v = toHex(parseHex(hex, true), o.alpha);
      o.value = v;
      this._mark();
      if (b) b.focus({preventScroll: true});
      if (o.onChange) o.onChange(v);
    },

    _onKey(e, b = e.target.closest('.ctrl-cpal__sw'), move) {
      if (this.lod < 2) return;
      if (!b) return;
      const i = cells.indexOf(b), cols = this.opts.columns;
      let j = -1;
      if (e.key === 'ArrowRight') j = i + 1;
      else if (e.key === 'ArrowLeft') j = i - 1;
      else if (e.key === 'ArrowDown') j = i + cols;
      else if (e.key === 'ArrowUp') j = i - cols;
      else if (e.key === 'Home') j = 0;
      else if (e.key === 'End') j = cells.length - 1;
      else if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); if (!e.repeat && !this.opts.disabled) this._pick(b.dataset.hex, move ? null : b); return; }
      else return;
      e.preventDefault();
      j = Math.max(0, Math.min(cells.length - 1, j));
      if (move) return move(cells[j]);
      b.tabIndex = -1; cells[j].tabIndex = 0; cells[j].focus({preventScroll: true});
    },

    _relabel() {
      ttlA.textContent = Texts.t('color.available');
      ttlS.textContent = Texts.t('color.standard');
    },

    onLODChanged(lod) {
      const l = lod | 0;
      if (l === this.lod) return;
      if (l < 2) this._surface?.cancel('lod');
      this.lod = l;
      node.dataset.lod = String(l);
      if (l === 0) { gridA.textContent = ''; gridS.textContent = ''; cells = []; built = ''; }
      else if (!built && this.opts) this.update({});
    },

    unmount() {
      this._surface?.close();
      node.removeEventListener('click', this._click);
      node.removeEventListener('keydown', this._key);
      node.remove();
    },
    reset() {
      this.unmount();
      this.opts = null; this.lod = 2; node.dataset.lod = '2';
      gridA.textContent = ''; gridS.textContent = ''; cells = []; built = '';
    },
  };
  return ctrl;
}

Pool.define('color-palette', factory);
export const ColorPalette = {
  lease() { return Pool.lease('color-palette'); },
  release(c) { Pool.release('color-palette', c); },
};
