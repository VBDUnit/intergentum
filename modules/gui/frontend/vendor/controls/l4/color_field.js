// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// ColorField — выбор цвета по HSV (вид 2): квадрат насыщенность × яркость,
// полоса тона, полоса альфы (opts.alpha), образец «было / стало» и поле HEX.
// Атом из пула.
//
// Opts: {value, alpha, disabled, onInput(hex) — во время перетаскивания,
//        onChange(hex) — по отпусканию, Enter в поле HEX, клавише; lod}
//
// HEX-поле — «умное» (l1/color.js parseHex): пробелы по краям, регистр,
// забытая решётка не мешают; '#f80' = '#FF8800'. Пока введено не цветом —
// поле помечено [data-bad], цвет не трогается; по уходу из поля текст
// возвращается к текущему цвету.
//
// Тон держит само поле: у серого и чёрного тона нет, и без этого квадрат
// прыгал бы в красный, стоит провести по серому.
// Чтение раскладки — только в обработчике pointerdown (прямоугольник
// области); в такте — ничего.
// LOD: 2 — правка; 1 — только показ; 0 — силуэт (одна плашка цвета).

import {Pool}  from '../l1/pool.js';
import {bindField} from '../l1/field_input.js';
import {bindAction} from '../l1/input.js';
import {bindDrag} from '../l1/drag.js';
import {Texts} from '../l1/texts.js';
import {parseHex, toHex, toCss, rgbToHsv, hsvToRgb} from '../l1/color.js';

const clamp = (x) => Math.max(0, Math.min(1, x));

function el(cls, tag) { const d = document.createElement(tag || 'div'); d.className = cls; return d; }

function factory() {
  const node = el('ctrl-cfield');
  node.dataset.lod = '2';
  const sv = el('ctrl-cfield__sv'); sv.tabIndex = 0; sv.setAttribute('role', 'slider');
  const svThumb = el('ctrl-cfield__svthumb'); sv.appendChild(svThumb);
  const hue = el('ctrl-cfield__hue'); hue.tabIndex = 0; hue.setAttribute('role', 'slider'); hue.setAttribute('aria-valuemin', '0'); hue.setAttribute('aria-valuemax', '360');
  const hueThumb = el('ctrl-cfield__thumb'); hue.appendChild(hueThumb);
  const al = el('ctrl-cfield__alpha'); al.tabIndex = 0; al.setAttribute('role', 'slider'); al.setAttribute('aria-valuemin', '0'); al.setAttribute('aria-valuemax', '100');
  const alThumb = el('ctrl-cfield__thumb'); al.appendChild(alThumb);
  const top = el('ctrl-cfield__top'); top.append(sv, hue, al);
  const prev = el('ctrl-cfield__prev'); const pOld = el('ctrl-cfield__old'); const pNew = el('ctrl-cfield__new'); prev.append(pOld, pNew);
  const hex = el('ctrl-cfield__hex', 'input'); hex.type = 'text'; hex.spellcheck = false; hex.autocomplete = 'off';
  const row = el('ctrl-cfield__row'); row.append(prev, hex);
  const sil = el('ctrl-cfield__sil');
  node.append(top, row, sil);

  let hsv = {h: 0, s: 0, v: 0}, a = 1, orig = null, drag = null;

  const color = () => Object.assign(hsvToRgb(hsv), {a});

  const ctrl = {
    node, opts: null, lod: 2,

    mount(host, opts) {
      if (this._axes) this.unmount();
      host.appendChild(node);
      this._axes = new Map();
      const editor = this._editor = {};
      const on = (t, ev, fn) => { t.addEventListener(ev, fn); (this._ls = this._ls || []).push([t, ev, fn]); };
      for (const [t, kind] of [[sv, 'sv'], [hue, 'hue'], [al, 'alpha']]) {
        // Все оси меняют один цвет и подтверждают одно значение hex.
        this._axes.set(kind, bindDrag(kind === 'sv' ? this : {}, t, {
          enabled: () => this.lod === 2 && !this.opts.disabled && (kind !== 'alpha' || this.opts.alpha),
          claim: e => !drag && (!editor.hasAnyFocus() || editor.hasFocus(typeof e.pointerId === 'number' ? null : e.pointerId)),
          start: e => {
            e.preventDefault?.();
            if (typeof e.pointerId === 'number') t.focus({preventScroll: true});
            drag = {kind, r: t.getBoundingClientRect()};
            this._at(e);
          },
          move: e => this._at(e),
          end: cancelled => {
            drag = null;
            if (!cancelled) this._emit(true);
          },
          key: e => this._key(e, kind),
        }));
      }
      const input = () => this._hexInput();
      const command = e => {
        if (e.key === 'Enter') { e.preventDefault(); if (!e.repeat) this._hexInput(true); }
        else if (e.key === 'Escape' && orig) { e.preventDefault(); restore(); }
        else return false;
        this._field.reset();
        return true;
      };
      const restore = () => { delete hex.dataset.bad; hex.value = toHex(color(), this.opts.alpha); };
      this._field = bindField(editor, node, hex, {input, command, commit: restore, enabled: () => !drag});
      on(hex, 'input', input);
      on(hex, 'keydown', command);
      on(hex, 'blur', restore);
      this._old = bindAction(pOld, () => { this._set(orig, true); this._emit(true); },
        () => !!orig && this.lod >= 2 && !drag && !this.opts.disabled, null, {preserveFocus: true});
      this.update(opts);
    },

    update(patch) {
      const p = patch || {};
      this.opts = Object.assign({}, this.opts || {}, p);
      const o = this.opts;
      if (o.lod != null && o.lod !== this.lod) this.onLODChanged(o.lod);
      if (o.disabled) { this.cancelDrag(); this._field.cancel('disabled'); }
      if (!o.alpha) this._axes?.get('alpha').reset('alpha');
      node.toggleAttribute('disabled', !!o.disabled);
      node.toggleAttribute('data-alpha', !!o.alpha);
      hex.readOnly = !!o.disabled || this.lod < 2;
      hex.maxLength = o.alpha ? 12 : 10;
      // Цвет — только если его прислали и не тащат (захват, как у полей).
      if ('value' in p && !drag && !this._editor.hasAnyFocus()) {
        const c = parseHex(o.value, o.alpha) || {r: 0, g: 0, b: 0, a: 1};
        orig = c;
        this._set(c, true);
      }
      this._relabel();
    },

    // Поставить цвет. keepHue: у серого — оставить прежний тон.
    _set(c, fromOutside) {
      const n = rgbToHsv(c);
      if (n.s === 0 || n.v === 0) n.h = hsv.h;
      if (n.v === 0) n.s = hsv.s;
      hsv = n; a = this.opts.alpha ? c.a : 1;
      this._paint(fromOutside);
    },

    _paint(writeHex) {
      const c = color();
      node.style.setProperty('--cf-hue', 'hsl(' + hsv.h.toFixed(1) + ' 100% 50%)');
      node.style.setProperty('--cf-rgb', c.r + ',' + c.g + ',' + c.b);
      node.style.setProperty('--cf-col', toCss(c));
      svThumb.style.left = (hsv.s * 100).toFixed(2) + '%';
      svThumb.style.top = ((1 - hsv.v) * 100).toFixed(2) + '%';
      hueThumb.style.top = (hsv.h / 360 * 100).toFixed(2) + '%';
      alThumb.style.top = ((1 - a) * 100).toFixed(2) + '%';
      pOld.style.setProperty('--sw', orig ? toCss(orig) : 'transparent');
      pNew.style.setProperty('--sw', toCss(c));
      sv.setAttribute('aria-valuetext', Math.round(hsv.s * 100) + '%, ' + Math.round(hsv.v * 100) + '%');
      hue.setAttribute('aria-valuenow', String(Math.round(hsv.h)));
      al.setAttribute('aria-valuenow', String(Math.round(a * 100)));
      if (writeHex && !this._editor.hasAnyFocus()) { hex.value = toHex(c, this.opts.alpha); delete hex.dataset.bad; }
    },

    _emit(final) {
      const o = this.opts, v = toHex(color(), o.alpha);
      o.value = v;
      if (!this._editor.hasAnyFocus()) hex.value = v;
      if (final) { if (o.onChange) o.onChange(v); }
      else if (o.onInput) o.onInput(v);
    },

    _at(e) {
      const r = drag.r;
      const x = clamp((e.clientX - r.left) / r.width), y = clamp((e.clientY - r.top) / r.height);
      if (drag.kind === 'sv') { hsv = {h: hsv.h, s: x, v: 1 - y}; }
      else if (drag.kind === 'hue') hsv = {h: Math.min(359.9, y * 360), s: hsv.s, v: hsv.v};
      else a = Math.round((1 - y) * 100) / 100;
      this._paint(true);
      this._emit(false);
    },
    cancelDrag() {
      for (const axis of this._axes?.values() || []) axis.reset('color');
    },

    // Клавиатура: стрелки — шаг 1% (тон — 1°), с Shift — 10.
    _key(e, kind) {
      if (drag || this._editor.hasAnyFocus() || this.lod < 2 || this.opts.disabled || (kind === 'alpha' && !this.opts.alpha)) return false;
      const key = e.key || e.code;
      const k = e.shiftKey ? 10 : 1;
      const dx = key === 'ArrowRight' ? 1 : key === 'ArrowLeft' ? -1 : 0;
      const dy = key === 'ArrowDown' ? 1 : key === 'ArrowUp' ? -1 : 0;
      if (!dx && !dy) return false;
      if (kind === 'sv') hsv = {h: hsv.h, s: clamp(hsv.s + dx * k / 100), v: clamp(hsv.v - dy * k / 100)};
      else if (kind === 'hue') hsv = {h: (hsv.h + (dy || dx) * k + 360) % 360, s: hsv.s, v: hsv.v};
      else a = clamp(Math.round((a - (dy || -dx) * k / 100) * 100) / 100);
      this._paint(true);
      this._emit(true);
      return true;
    },

    _hexInput(commit) {
      if (drag || this.lod < 2 || this.opts.disabled) return;
      const c = parseHex(hex.value, this.opts.alpha);
      if (!c) { hex.dataset.bad = ''; return; }
      delete hex.dataset.bad;
      this._set(c, false);
      if (commit) { hex.value = toHex(color(), this.opts.alpha); this._emit(true); }
      else this._emit(false);
    },

    _relabel() {
      hex.setAttribute('aria-label', Texts.t('color.hex'));
      sv.setAttribute('aria-label', Texts.t('color.sv'));
      hue.setAttribute('aria-label', Texts.t('color.hue'));
      al.setAttribute('aria-label', Texts.t('color.alpha'));
      pOld.title = Texts.t('color.old');
      pNew.title = Texts.t('color.new');
    },

    onLODChanged(lod) {
      const l = lod | 0;
      if (l === this.lod) return;
      this.lod = l;
      node.dataset.lod = String(l);
      if (l < 2) { this._field?.cancel('lod'); this.cancelDrag(); if (document.activeElement && node.contains(document.activeElement)) document.activeElement.blur(); }
      hex.readOnly = !!(this.opts && this.opts.disabled) || l < 2;
    },

    unmount() {
      this._field?.close();
      this._old?.close();
      for (const [t, ev, fn] of this._ls || []) t.removeEventListener(ev, fn);
      this._ls = [];
      for (const axis of this._axes?.values() || []) axis.close();
      this._axes = null;
      node.remove();
    },
    reset() {
      this.unmount();
      this.opts = null; this.lod = 2; node.dataset.lod = '2';
      hsv = {h: 0, s: 0, v: 0}; a = 1; orig = null;
      hex.value = ''; delete hex.dataset.bad;
    },
  };
  return ctrl;
}

Pool.define('color-field', factory);
export const ColorField = {
  lease() { return Pool.lease('color-field'); },
  release(c) { Pool.release('color-field', c); },
};
