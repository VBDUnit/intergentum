// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Scrollbar — вертикальная полоса прокрутки. Порода «жёлоб и плитка»:
// трек — жёлоб, тумб — вытянутая плитка. Сосед Slider/Toggle/Progress.
//
// Нативный скролл в либе не используется (см. l1/virt.js): контейнеры
// стоят на overflow:hidden, контент двигает transform. Этот контрол —
// единственная видимая рукоятка к той механике.
//
// Opts: {total, viewport, value, page, disabled, onInput(y)}
//   total    — полная высота контента (px)
//   viewport — высота видимой области (px)
//   value    — текущая позиция (px), клампуется в [0, total − viewport]
//   page     — шаг при клике в жёлоб; по умолчанию viewport
//   onInput  — новая позиция при обычном драге/клике; писать value обязан клиент
//   onDragDelta(delta, edge) — опциональный относительный драг (edge: −1, 0, 1).
//   onDragEnd(cancelled) — конец относительного драга.
//
// Фазы: высоту трека в кэш кладёт ResizeObserver (после раскладки — чтение
// ничего не принуждает, Л-18), write красит из кэша. Ни одного layout-чтения
// в кадре тикера. Без наблюдателя — прежний путь через measure.
//
// Где тумб (Л-21) — для хозяина, который решает «эта точка моя?» (кромка
// ресайза ноды графа под тумбом):
//   sb.rect()               → {track, thumb} в экранных px | null (скрыт)
//   sb.hit(x, y, slop = 0)  → 'thumb' | 'track' | null
// Звать из обработчиков указателя, НЕ из такта. Одно чтение — прямоугольник
// трека; тумб считается из opts на ТЕКУЩИЙ момент (не из последней записи в
// DOM — та отстаёт на кадр при прокрутке и стриме) и масштабируется по
// экранной высоте трека (зум графа).

import {Pool}    from '../l1/pool.js';
import {Ticker}  from '../l1/ticker.js';
import {Capture} from '../l1/capture.js';

const mounted = new Set();
const byTrack = new WeakMap();
const ro = (typeof ResizeObserver === 'function')
  ? new ResizeObserver((entries) => {
      for (const e of entries) { const c = byTrack.get(e.target); if (c) { c._roSeen = true; c._measure(true); } }
    })
  : null;
// Запасной путь: без наблюдателя или пока он не ответил этому скроллбару
// (первый кадр; скрытое окно, где наблюдатель молчит).
Ticker.register('measure', () => { for (const c of mounted) if (!c._roSeen) c._measure(); });
Ticker.register('write',   () => { for (const c of mounted) c._write(); });

function factory() {
  const node = document.createElement('div');
  node.className = 'ctrl-scrollbar';
  const track = document.createElement('div');
  track.className = 'ctrl-scrollbar__groove ctrl-groove';
  const thumb = document.createElement('div');
  thumb.className = 'ctrl-scrollbar__thumb ctrl-tile';
  track.appendChild(thumb);
  node.appendChild(track);

  // Кэш геометрии трека — заполняется в measure, читается в write.
  let trackH = 0, thumbMin = 0;
  // Последнее записанное в DOM — чтобы не трогать стиль без нужды.
  let lastH = -1, lastY = -1, lastVis = null;
  let dragging = false, dragStartClientY = 0, dragStartFrac = 0, dragScale = 1;
  // Клиент относительного драга владеет моделью позиции. Контрол держит
  // геометрию захвата до конца жеста, даже если изменилась высота контента.
  let relative = null, dragPointer = null;

  const ctrl = {
    node, track, thumb, opts: null, _handlers: {},

    get _max() {
      const o = this.opts;
      if (!o) return 0;
      return Math.max(0, o.total - o.viewport);
    },

    // fromRO — колбэк наблюдателя: раскладка свежая, тумб красим сразу,
    // иначе этот кадр нарисовал бы его по старой высоте трека.
    _measure(fromRO) {
      const h = track.clientHeight;
      if (thumbMin === 0 && h > 0) {
        thumbMin = parseFloat(getComputedStyle(thumb).minHeight) || 0;
      }
      if (h !== trackH) {
        if (relative) this.cancelDrag();  // трек физически изменился
        trackH = h;
        // Трек только что получил реальную высоту (был display:none или
        // первый кадр) — без кадра тумб остался бы неразмеченным.
        if (fromRO) this._write(); else Ticker.request();
      }
    },

    // Геометрия тумба в локальных px трека — одна формула для записи и для rect().
    _geom() {
      if (relative) return { h: relative.h, y: Math.round(relative.y) };
      const o = this.opts;
      if (!o || !(o.viewport > 0 && o.total > o.viewport) || trackH <= 0) return null;
      let h = Math.floor(trackH * o.viewport / o.total);
      if (h < thumbMin) h = thumbMin;
      if (h > trackH)   h = trackH;
      const max = this._max;
      const frac = max > 0 ? Math.min(1, Math.max(0, o.value / max)) : 0;
      return {h, y: Math.round((trackH - h) * frac)};
    },

    _write() {
      const o = this.opts;
      if (!o) return;
      const g = this._geom();
      const vis = !!relative || (o.viewport > 0 && o.total > o.viewport);
      if (vis !== lastVis) {
        lastVis = vis;
        node.dataset.visible = vis ? 'true' : 'false';
      }
      if (!g) return;
      if (g.h !== lastH) { lastH = g.h; thumb.style.height = g.h + 'px'; }
      if (g.y !== lastY) { lastY = g.y; thumb.style.transform = 'translateY(' + g.y + 'px)'; }
    },

    rect() {
      if (!this.opts || !node.isConnected) return null;
      const g = this._geom();
      if (!g) return null;
      const r = track.getBoundingClientRect();
      if (!(r.width > 0 && r.height > 0)) return null;     // display:none у предков
      const k = r.height / trackH;                          // экранный масштаб (зум графа)
      return {
        track: {left: r.left, top: r.top, width: r.width, height: r.height},
        thumb: {left: r.left, top: r.top + g.y * k, width: r.width, height: g.h * k},
      };
    },

    hit(x, y, slop) {
      const s = Math.max(0, +slop || 0);
      const R = this.rect();
      if (!R) return null;
      const inside = (b) => x >= b.left - s && x <= b.left + b.width + s && y >= b.top - s && y <= b.top + b.height + s;
      if (inside(R.thumb)) return 'thumb';
      // Трек — без допуска по вертикали за его концами: там уже чужое.
      const t = R.track;
      if (x >= t.left - s && x <= t.left + t.width + s && y >= t.top && y <= t.top + t.height) return 'track';
      return null;
    },

    _emit(v) {
      const o = this.opts;
      if (!o || !o.onInput) return;
      const max = this._max;
      o.onInput(v < 0 ? 0 : (v > max ? max : v));
    },

    mount(host, opts) {
      host.appendChild(node);
      mounted.add(this);
      if (ro) { byTrack.set(track, this); ro.observe(track); }

      const onThumbDown = (e) => {
        const o = this.opts;
        if (!o || o.disabled || dragging) return;
        // Политика ввода общая с лентой (§23): в графе лент много, и пока
        // идёт панорамирование или масштаб мелок, тумб обязан пропускать жест
        // выше, а не брать его себе. Иначе тык по узкой полоске в мелкой ноде
        // начинает таскать ленту вместо графа.
        if (o.claimPointer && o.claimPointer(e, this) === false) return;
        e.preventDefault();
        e.stopPropagation();
        dragging = true;
        dragStartClientY = e.clientY;
        dragPointer = e.pointerId;
        // Л-39. Драг ведётся в ДОЛЯХ, не в value: value меряется в единицах,
        // зависящих от viewport, и если высота тумба поменялась на ходу,
        // старт в старых единицах уводил тумб из-под курсора.
        const m0 = this._max;
        dragStartFrac = m0 > 0 ? Math.min(1, Math.max(0, o.value / m0)) : 0;
        // Экранный масштаб (зум графа): clientY — экранные px, трек — px
        // вёрстки. Чтение раскладки — один раз на жест.
        const tr = track.getBoundingClientRect();
        dragScale = (trackH > 0 && tr.height > 0) ? tr.height / trackH : 1;
        if (o.onDragDelta) {
          const g = this._geom(), travel = g ? trackH - g.h : 0;
          if (travel > 0) relative = { h: g.h, y: g.y, travel, clientY: e.clientY, range: m0 };
        }
        thumb.dataset.drag = '';
        Capture.hold(node);
        try { thumb.setPointerCapture(e.pointerId); } catch (_) {}
      };
      const onMove = (e) => {
        if (!dragging || e.pointerId !== dragPointer) return;
        const o = this.opts;
        if (!o) return;
        if (relative) {
          const d = (e.clientY - relative.clientY) / dragScale;
          relative.clientY = e.clientY;
          if (!d) return;
          const y = Math.max(0, Math.min(relative.travel, relative.y + d));
          const applied = y - relative.y;
          relative.y = y;
          o.onDragDelta(applied * relative.range / relative.travel, y === 0 ? -1 : y === relative.travel ? 1 : 0);
          Ticker.request();
          return;
        }
        // Сдвиг курсора в px трека → доля хода тумба → value текущих единиц.
        const g = this._geom();
        const usable = Math.max(1, trackH - (g ? g.h : thumb.clientHeight));
        const f = dragStartFrac + (e.clientY - dragStartClientY) / dragScale / usable;
        this._emit((f < 0 ? 0 : (f > 1 ? 1 : f)) * this._max);
      };
      const endDrag = (cancelled = true) => {
        if (!dragging) return;
        const pointer = dragPointer;
        const wasRelative = !!relative;
        dragging = false; dragPointer = null; relative = null;
        thumb.removeAttribute('data-drag');
        Capture.release(node);
        if (thumb.hasPointerCapture(pointer)) thumb.releasePointerCapture(pointer);
        if (wasRelative) this.opts?.onDragEnd?.(cancelled);
        Ticker.request();
      };
      const onUp = (e) => { if (e.pointerId === dragPointer) endDrag(e.type !== 'pointerup'); };
      // Клик в жёлоб — страница в сторону клика.
      const onTrackDown = (e) => {
        const o = this.opts;
        if (!o || o.disabled || dragging) return;
        if (o.claimPointer && o.claimPointer(e, this) === false) return;
        e.preventDefault();
        const r = thumb.getBoundingClientRect();
        const page = o.page || o.viewport;
        this._emit(o.value + (e.clientY < r.top ? -page : page));
      };

      thumb.addEventListener('pointerdown',   onThumbDown);
      thumb.addEventListener('pointermove',   onMove);
      thumb.addEventListener('pointerup',     onUp);
      thumb.addEventListener('pointercancel', onUp);
      thumb.addEventListener('lostpointercapture', onUp);
      track.addEventListener('pointerdown',   onTrackDown);
      this._handlers = {onThumbDown, onMove, onUp, onTrackDown, endDrag};

      this.update(opts);
    },

    update(opts) {
      const prev = this.opts;
      this.opts = Object.assign(
        {total: 0, viewport: 0, value: 0, page: 0, disabled: false, claimPointer: null},
        prev || {}, opts || {});
      const o = this.opts;
      if (o.disabled) node.setAttribute('disabled', ''); else node.removeAttribute('disabled');
      // Геометрия тумба пишется только в write, так что смена состояния обязана
      // просить кадр сама. НО только при реальном изменении: клиент вправе
      // звать update() каждый кадр (так делает TreeView), и безусловный request
      // превратил бы это в самоподдерживающуюся петлю — тикер не заснёт никогда.
      if (!prev ||
          prev.total    !== o.total    ||
          prev.viewport !== o.viewport ||
          prev.value    !== o.value    ||
          prev.disabled !== o.disabled) {
        Ticker.request();
      }
    },

    cancelDrag() { this._handlers.endDrag?.(); },

    unmount() {
      this.cancelDrag();
      mounted.delete(this);
      if (ro) ro.unobserve(track);
      this._roSeen = false;
      const h = this._handlers;
      if (h.onThumbDown) {
        thumb.removeEventListener('pointerdown',   h.onThumbDown);
        thumb.removeEventListener('pointermove',   h.onMove);
        thumb.removeEventListener('pointerup',     h.onUp);
        thumb.removeEventListener('pointercancel', h.onUp);
        thumb.removeEventListener('lostpointercapture', h.onUp);
        track.removeEventListener('pointerdown',   h.onTrackDown);
      }
      this._handlers = {};
      dragging = false;
      if (node.parentNode) node.parentNode.removeChild(node);
    },

    reset() {
      this.unmount();
      this.opts = null;
      trackH = 0; lastH = -1; lastY = -1; lastVis = null;
      thumb.removeAttribute('style');
      thumb.removeAttribute('data-drag');
      node.removeAttribute('disabled');
      delete node.dataset.visible;
    },
  };
  return ctrl;
}

Pool.define('scrollbar', factory);

export const Scrollbar = {
  lease() { return Pool.lease('scrollbar'); },
  release(c) { Pool.release('scrollbar', c); },
};
