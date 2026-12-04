// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Slider — число в диапазоне. Drag через L3-поведение (pointer events),
// значение — релаксацией при внешней установке; во время drag значение
// ставится сразу (Relax.jump), без анимации. Захват (L1.7): пока идёт
// drag, Capture.hold(node) — L6-синхронизация не должна применять
// внешние дельты, влияющие на этот элемент.
//
// Opts: {min, max, step, value, disabled, label, onInput(v), onChange(v)}
//   onInput  — при каждом движении (частый)
//   onChange — при отпускании (редкий)

import {Pool}    from '../l1/pool.js';
import {Ticker}  from '../l1/ticker.js';
import {Relax}   from '../l1/relax.js';
import {Capture} from '../l1/capture.js';

const mounted = new Set();
Ticker.register('write', () => { for (const c of mounted) c._write(); });

function clamp01(x) { return x < 0 ? 0 : x > 1 ? 1 : x; }

function factory() {
  const node = document.createElement('div');
  node.className = 'ctrl-slider';
  node.tabIndex = 0;

  const track = document.createElement('div');
  track.className = 'ctrl-slider__groove ctrl-groove';
  const fill = document.createElement('div');
  fill.className = 'ctrl-slider__fill ctrl-groove__fill';
  const thumb = document.createElement('div');
  thumb.className = 'ctrl-slider__thumb ctrl-tile';
  track.appendChild(fill);
  track.appendChild(thumb);
  node.appendChild(track);

  const relaxIdx = Relax.alloc(0, 0.3, 0.001);
  let lastV = -1;
  let dragging = false;

  function clientToT(clientX) {
    const r = track.getBoundingClientRect();
    return clamp01((clientX - r.left) / r.width);
  }

  const ctrl = {
    node, track, fill, thumb, opts: null, _relax: relaxIdx,
    _handlers: {}, _dragging: false,

    _write() {
      const v = Relax.get(relaxIdx);
      if (v === lastV) return;
      lastV = v;
      node.style.setProperty('--t', v.toFixed(4));
    },

    _norm(v) {
      const o = this.opts;
      return clamp01((v - o.min) / (o.max - o.min));
    },
    _denorm(t) {
      const o = this.opts;
      let v = o.min + t * (o.max - o.min);
      if (o.step) v = Math.round(v / o.step) * o.step;
      return v;
    },
    _emitInput(t)  { const o = this.opts; if (o && o.onInput)  o.onInput(this._denorm(t)); },
    _emitChange(t) { const o = this.opts; if (o && o.onChange) o.onChange(this._denorm(t)); },

    mount(host, opts) {
      host.appendChild(node);
      mounted.add(this);

      const onDown = (e) => {
        const cur = this.opts;
        if (!cur || cur.disabled || this._dragging || e.isPrimary === false) return;
        this._pointerId = e.pointerId;
        this._dragging = true;
        // Признак для CSS: плитка держит плотность всё время перетаскивания,
        // как тумб скроллбара (:active гаснет, если курсор ушёл с узла).
        node.dataset.drag = '';
        Capture.hold(node);
        try { node.setPointerCapture(e.pointerId); } catch (_) {}
        const t = clientToT(e.clientX);
        Relax.jump(relaxIdx, t);
        Ticker.request();
        this._emitInput(t);
      };
      const onMove = (e) => {
        if (!this._dragging || this._pointerId !== e.pointerId) return;
        const t = clientToT(e.clientX);
        Relax.jump(relaxIdx, t);
        Ticker.request();
        this._emitInput(t);
      };
      const onUp = (e) => {
        if (!this._dragging || this._pointerId !== e.pointerId) return;
        this._dragging = false;
        node.removeAttribute('data-drag');
        Capture.release(node);
        try { node.releasePointerCapture(e.pointerId); } catch (_) {}
        if (e.type === 'pointerup') this._emitChange(Relax.get(relaxIdx));
      };
      const onKey = (e) => {
        const cur = this.opts;
        if (!cur || cur.disabled) return;
        const step = cur.step || (cur.max - cur.min) / 100;
        const t = Relax.target(relaxIdx);
        const val = this._denorm(t);
        let next = val;
        if (e.key === 'ArrowLeft'  || e.key === 'ArrowDown') next = val - step;
        else if (e.key === 'ArrowRight' || e.key === 'ArrowUp')   next = val + step;
        else if (e.key === 'Home') next = cur.min;
        else if (e.key === 'End')  next = cur.max;
        else return;
        e.preventDefault();
        next = Math.max(cur.min, Math.min(cur.max, next));
        Relax.set(relaxIdx, this._norm(next));
        // next — уже денормализованное значение (в шкале min..max), в колбеки
        // отдаём напрямую; _emitInput/_emitChange ожидают t в 0..1 и денормируют,
        // поэтому пропускать next через них нельзя — получится значение × 100.
        if (cur.onInput)  cur.onInput(next);
        if (cur.onChange) cur.onChange(next);
      };

      node.addEventListener('pointerdown',   onDown);
      node.addEventListener('pointermove',   onMove);
      node.addEventListener('pointerup',     onUp);
      node.addEventListener('pointercancel', onUp);
      node.addEventListener('lostpointercapture', onUp);
      node.addEventListener('keydown',       onKey);
      this._handlers = {onDown, onMove, onUp, onKey};

      this.update(opts);
    },

    update(opts) {
      const p = opts || {};
      const first = !this.opts;
      // Значение на экране в СТАРОЙ шкале — до слияния (нужно при смене диапазона).
      const shown = first ? null : this._denorm(Relax.target(relaxIdx));
      this.opts = Object.assign({min: 0, max: 100, step: 0, value: 0}, this.opts || {}, p);
      const o = this.opts;
      if (o.disabled) node.setAttribute('disabled', ''); else node.removeAttribute('disabled');
      // Внешняя установка value — анимируется. Во время drag не трогаем.
      // Без value в патче позиция не трогается: update ради другой опции не
      // откатывает то, что пользователь выставил, к старому value. Сменился
      // диапазон — то же значение переносится в новую шкалу.
      if (this._dragging) return;
      if (first || 'value' in p) Relax.set(relaxIdx, this._norm(o.value));
      else if ('min' in p || 'max' in p || 'step' in p) Relax.set(relaxIdx, this._norm(shown));
    },

    unmount() {
      mounted.delete(this);
      const h = this._handlers;
      if (h.onDown) {
        node.removeEventListener('pointerdown',   h.onDown);
        node.removeEventListener('pointermove',   h.onMove);
        node.removeEventListener('pointerup',     h.onUp);
        node.removeEventListener('pointercancel', h.onUp);
        node.removeEventListener('lostpointercapture', h.onUp);
        node.removeEventListener('keydown',       h.onKey);
      }
      this._handlers = {};
      if (this._dragging) Capture.release(node);
      this._dragging = false;
      node.removeAttribute('data-drag');
    },

    reset() {
      this.unmount();
      this.opts = null;
      Relax.jump(relaxIdx, 0);
      lastV = -1;
      node.style.setProperty('--t', '0');
      node.removeAttribute('disabled');
    },
  };
  return ctrl;
}

Pool.define('slider', factory);

export const Slider = {
  lease() { return Pool.lease('slider'); },
  release(c) { Pool.release('slider', c); },
};
