// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// ColorPicker — комбобокс цвета (вид 3): кнопка «образец + HEX + ▾»,
// по щелчку — всплывающая панель с двумя вкладками: «Палитра»
// (ColorPalette) и «Спектр» (ColorField). Атом из пула.
//
// Opts: {value, alpha, disabled, label?, colors?, standard?, tab: 'palette'|'field',
//        onInput(hex), onChange(hex), onOpen(), onClose(), lod}
//   onOpen / onClose — панель показана / убрана (по любой причине); ровно
//          парой, в том числе когда закрыла панель другого ColorPicker (Л-32).
//   label — подпись на кнопке вместо HEX (как «Дальний» на образце).
//   tab   — вкладка при открытии; потом помнится последняя выбранная.
//
// Панель — в body (вне обрезки хозяина), тема берётся у ближайшего
// [data-theme] над кнопкой. Позиция — под кнопкой, не выходит за окно
// (чтение прямоугольников — в обработчике открытия, не в такте).
// Закрывается: щелчок мимо, Escape (вернув цвет, с которым открыли), выбор
// в палитре, смена языка, LOD < 2, скрытие. Enter в HEX — применить и закрыть.
// LOD: 2 — работает; 1 — только образец, без открытия; 0 — силуэт.

import {Pool}  from '../l1/pool.js';
import {Texts} from '../l1/texts.js';
import {parseHex, toHex, toCss} from '../l1/color.js';
import {Tabs}  from './tabs.js';
import {ColorPalette} from './color_palette.js';
import {ColorField}   from './color_field.js';

let openCtrl = null;   // открыта одна панель на приложение
Texts.onChange(() => { if (openCtrl) openCtrl.close(); });

function factory() {
  const node = document.createElement('button');
  node.type = 'button';
  node.className = 'ctrl-cpick';
  node.dataset.lod = '2';
  node.setAttribute('aria-haspopup', 'dialog');
  node.setAttribute('aria-expanded', 'false');
  const sw = document.createElement('span'); sw.className = 'ctrl-cpick__sw';
  const txt = document.createElement('span'); txt.className = 'ctrl-cpick__txt';
  const chev = document.createElement('span'); chev.className = 'ctrl-cpick__chev'; chev.textContent = '▾'; chev.setAttribute('aria-hidden', 'true');
  node.append(sw, txt, chev);

  const pop = document.createElement('div');
  pop.className = 'ctrl-cpick__pop';
  pop.setAttribute('role', 'dialog');

  let tabs = null, pal = null, fld = null, start = null, tab = null;

  const ctrl = {
    node, opts: null, lod: 2,
    get isOpen() { return openCtrl === this; },

    mount(host, opts) {
      host.appendChild(node);
      this._click = () => { if (this.isOpen) this.close(); else this.open(); };
      this._keyBtn = (e) => { if ((e.key === 'ArrowDown' || e.key === 'F4') && !this.isOpen) { e.preventDefault(); this.open(); } };
      node.addEventListener('click', this._click);
      node.addEventListener('keydown', this._keyBtn);
      this.update(opts);
    },

    update(patch) {
      const p = patch || {};
      this.opts = Object.assign({tab: 'palette'}, this.opts || {}, p);
      const o = this.opts;
      if (o.lod != null && o.lod !== this.lod) this.onLODChanged(o.lod);
      node.disabled = !!o.disabled || this.lod < 2;
      // «Выключен» хозяином — отдельно от LOD (на LOD < 2 кнопка тоже неактивна,
      // но это не выключение): по нему — полупрозрачный текст.
      node.toggleAttribute('data-disabled', !!o.disabled);
      if (o.disabled && this.isOpen) this.close();
      this._paint();
      if (this.isOpen && 'value' in p) { pal.update({value: o.value}); fld.update({value: o.value}); }
    },

    _paint() {
      const o = this.opts, c = parseHex(o.value, o.alpha);
      sw.style.setProperty('--sw', c ? toCss(c) : 'transparent');
      txt.textContent = o.label != null && o.label !== '' ? String(o.label) : (c ? toHex(c, o.alpha) : '');
      node.title = c ? toHex(c, o.alpha) : '';
      node.setAttribute('aria-label', (o.label ? o.label + ' · ' : '') + Texts.t('color.pick') + (c ? ' ' + toHex(c, o.alpha) : ''));
    },

    _set(hex, final) {
      const o = this.opts;
      o.value = hex;
      this._paint();
      if (final) { if (o.onChange) o.onChange(hex); }
      else if (o.onInput) o.onInput(hex);
    },

    open() {
      const o = this.opts;
      if (this.isOpen || o.disabled || this.lod < 2) return;
      if (openCtrl) openCtrl.close();
      openCtrl = this;
      start = o.value;
      tab = tab || (o.tab === 'field' ? 'field' : 'palette');
      const th = node.closest('[data-theme]');
      if (th) pop.dataset.theme = th.dataset.theme; else delete pop.dataset.theme;
      // Форма и тон — тоже у среды, как у Select (Л-33): data-shape предка
      // (нет — warm) и --own-hue кнопки (чтение стиля — в обработчике открытия).
      const sh = node.closest('[data-shape]');
      pop.dataset.shape = sh ? sh.dataset.shape : 'warm';
      const hue = getComputedStyle(node).getPropertyValue('--own-hue').trim();
      if (hue) pop.style.setProperty('--own-hue', hue); else pop.style.removeProperty('--own-hue');
      document.body.appendChild(pop);
      tabs = Tabs.lease();
      tabs.mount(pop, {
        tabs: [{id: 'palette', label: Texts.t('color.tabPalette')}, {id: 'field', label: Texts.t('color.tabField')}],
        active: tab,
        onSelect: (id) => { if (id !== 'field') fld?.cancelDrag(); tab = id; },
        renderPanel: (id, el) => {
          if (id === 'palette') {
            pal = ColorPalette.lease();
            pal.mount(el, {value: o.value, alpha: o.alpha, colors: o.colors, standard: o.standard,
              onChange: (hex) => { this._set(hex, true); if (fld) fld.update({value: hex}); this.close(); node.focus(); }});
          } else {
            fld = ColorField.lease();
            fld.mount(el, {value: o.value, alpha: o.alpha,
              onInput: (hex) => this._set(hex, false),
              onChange: (hex) => { this._set(hex, true); if (pal) pal.update({value: hex}); }});
          }
        },
      });
      node.setAttribute('aria-expanded', 'true');
      node.dataset.open = '';
      this._place();
      this._doc = (e) => { if (!pop.contains(e.target) && !node.contains(e.target)) this.close(); };
      this._esc = (e) => {
        if (e.key === 'Escape') { e.preventDefault(); if (o.value !== start) this._set(start, true); this.close(); node.focus(); }
        else if (e.key === 'Enter' && e.target.classList && e.target.classList.contains('ctrl-cfield__hex')) { setTimeout(() => { if (this.isOpen) { this.close(); node.focus(); } }, 0); }
      };
      document.addEventListener('pointerdown', this._doc, true);
      pop.addEventListener('keydown', this._esc);
      this._onWin = () => this._place();
      window.addEventListener('resize', this._onWin);
      window.addEventListener('scroll', this._onWin, true);
      const first = pop.querySelector(tab === 'palette' ? '.ctrl-cpal__sw[tabindex="0"]' : '.ctrl-cfield__sv');
      if (first) first.focus({preventScroll: true});
      // Л-32. Парой с onClose: close() — единственный путь закрытия.
      this._opened = true;
      if (o.onOpen) o.onOpen();
    },

    // Под кнопкой; не влезает снизу — сверху; не уходит за правый край.
    _place() {
      const r = node.getBoundingClientRect(), pr = pop.getBoundingClientRect();
      const W = window.innerWidth, H = window.innerHeight;
      let x = Math.min(r.left, W - pr.width - 4), y = r.bottom + 2;
      if (y + pr.height > H - 4 && r.top - pr.height - 2 >= 4) y = r.top - pr.height - 2;
      pop.style.transform = 'translate(' + Math.max(4, x).toFixed(0) + 'px,' + Math.max(4, y).toFixed(0) + 'px)';
    },

    close() {
      if (!this.isOpen) return;
      openCtrl = null;
      document.removeEventListener('pointerdown', this._doc, true);
      pop.removeEventListener('keydown', this._esc);
      window.removeEventListener('resize', this._onWin);
      window.removeEventListener('scroll', this._onWin, true);
      if (pal) { ColorPalette.release(pal); pal = null; }
      if (fld) { ColorField.release(fld); fld = null; }
      if (tabs) { Tabs.release(tabs); tabs = null; }
      pop.textContent = '';
      pop.remove();
      node.setAttribute('aria-expanded', 'false');
      delete node.dataset.open;
      // Л-32. Любая причина (выбор, щелчок мимо, Escape, смена языка, LOD < 2,
      // другой ColorPicker открылся, release / скрытие) — здесь; зовётся
      // ровно в пару к onOpen. Хозяйский колбэк — последним, когда панель уже убрана.
      if (this._opened) {
        this._opened = false;
        const fn = this.opts && this.opts.onClose;
        if (fn) fn();
      }
    },

    onLODChanged(lod) {
      const l = lod | 0;
      if (l === this.lod) return;
      this.lod = l;
      node.dataset.lod = String(l);
      if (l < 2) this.close();
      node.disabled = !!(this.opts && this.opts.disabled) || l < 2;
    },
    onHide() { this.close(); return null; },

    unmount() {
      this.close();
      node.removeEventListener('click', this._click);
      node.removeEventListener('keydown', this._keyBtn);
      node.remove();
    },
    reset() {
      this.unmount();
      this.opts = null; this.lod = 2; node.dataset.lod = '2'; node.disabled = false; tab = null;
    },
  };
  return ctrl;
}

Pool.define('color-picker', factory);
export const ColorPicker = {
  lease() { return Pool.lease('color-picker'); },
  release(c) { Pool.release('color-picker', c); },
};
