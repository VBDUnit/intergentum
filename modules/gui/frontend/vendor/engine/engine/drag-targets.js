// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · drag-targets.js — ЦЕЛИ ПЕРЕТАСКИВАНИЯ.

   Перетаскивание ведёт ХОЗЯИН: копия элемента едет в его слое поверх всего, указатель захвачен этим слоем, события мыши
   движок не видит. От движка — три вещи:
     · бледнение «не целей» тем же видом, что у протяжки связи (dom._dimK, второе правило рядом с правилом протяжки);
     · сессия курсора: автопан у края видимой части (общий помощник engine._edgeAutoPan), пан пробелом и средней кнопкой,
       зум колесом — слушателями window в фазе ЗАХВАТА на время сессии (захват указателя меняет цель события, но путь
       по-прежнему начинается с window);
     · нода под точкой — engine.nodeAt (в engine.js).
   Разрешение — лента у ЭТОГО модуля, не у тела: ok[i] = gen + 1. Переродившийся слот и новорождённая — не в списке. */
(function () {
  'use strict';
  const Graph = window.Intergentum.graph;
  const num = (v, d) => (typeof v === 'number' && isFinite(v) ? v : d);

  function DragTargets(engine) {
    this.e = engine;
    this.on = false;            // цели включены (setDropTargets не null)
    this.t = 0;                 // вход вида 0..1 — плавно, как у протяжки
    this._now = 0;
    this.ok = new Int32Array(0);
    this.ses = null;            // сессия курсора: { sx, sy, space, mid, subs }
  }
  const P = DragTargets.prototype;

  P._grow = function (n) { if (this.ok.length >= n) return; const a = new Int32Array(Math.max(n, 1024)); a.set(this.ok); this.ok = a; };
  P._add = function (list) {
    const e = this.e, u = e.universe; let n = 0;
    if (!Array.isArray(list)) return 0;
    this._grow(u.count);
    for (const r of list) { const i = e._resolve(r); if (i >= 0) { this.ok[i] = (u.gen[i] | 0) + 1; n++; } }
    return n;
  };

  // ── ЦЕЛИ ──
  // { allow: [ref…] } — заменить список (вид не перезапускается: мигания нет); null — снять (плавно)
  P.set = function (o) {
    const d = this.e.dom;
    if (o == null) { const was = this.on; this.on = false; this.e.wakeUpDude(); return was; }
    this._grow(this.e.universe.count);
    this.ok.fill(0);
    const n = this._add(o.allow);
    this.on = true; d._dimDrop = this; this.e.wakeUpDude();
    return n;
  };
  // дописать в список без очистки; целей нет — 0
  P.add = function (list) { if (!this.on) return 0; const n = this._add(list); this.e.wakeUpDude(); return n; };

  // множитель прозрачности (dom._dimK): цель и комната — 1; остальные — бледнее, те же настройки, что у протяжки
  P.dimK = function (i, shadow) {
    if (this.t <= 0) return 1;
    const u = this.e.universe;
    if (u.cls[i] === Graph.Universe.CLS.ROOM) return 1;
    if (i < this.ok.length && this.ok[i] === (u.gen[i] | 0) + 1) return 1;
    const C = this.e.cfg, m = shadow ? num(C.drawDimShadowK, 0.3) : num(C.drawDimOpacity, 0.35);
    return 1 - (1 - m) * this.t;
  };

  // ── СЕССИЯ КУРСОРА ──
  P.pointer = function (x, y) {
    if (x == null) { this._close(); return; }
    x = +x; y = +y;
    if (!(x === x && y === y)) return;
    let S = this.ses;
    if (!S) { S = this.ses = { sx: x, sy: y, space: false, mid: false, subs: [] }; this._open(S); }
    const dx = x - S.sx, dy = y - S.sy;
    S.sx = x; S.sy = y;
    if ((S.space || S.mid) && (dx || dy)) {   // пан — камера едет за курсором, автопан молчит (как у протяжки)
      const e = this.e; e.camera.pan(dx, dy);
      if (e.input) { e.input._cameraChanged(); e.input._userCam('pan', 'mouse'); }
    }
    this.e.wakeUpDude();
  };
  P._open = function (S) {
    const self = this, on = (t, type, fn, o) => { t.addEventListener(type, fn, o); S.subs.push([t, type, fn, o]); };
    on(window, 'keydown', (ev) => {
      if (ev.code !== 'Space') return;
      const I = self.e.input; if (I && I._typing(ev.target)) return;
      S.space = true; ev.preventDefault();
    }, true);
    on(window, 'keyup', (ev) => { if (ev.code === 'Space') S.space = false; }, true);
    const btn = (ev) => { if (ev.pointerType === 'mouse') S.mid = (ev.buttons & 4) !== 0; };
    on(window, 'pointerdown', btn, true);
    on(window, 'pointermove', btn, true);
    on(window, 'pointerup', btn, true);
    on(window, 'mousedown', (ev) => { if (ev.button === 1) ev.preventDefault(); }, true);   // браузерная автопрокрутка
    on(window, 'wheel', (ev) => {
      const I = self.e.input; if (!I) return;
      const r = self.e._hostRect || self.e.dom.host.getBoundingClientRect();
      const sx = ev.clientX - r.left, sy = ev.clientY - r.top;
      if (sx < 0 || sy < 0 || sx > r.width || sy > r.height) return;   // над панелью хозяина — не наше
      I._wheelCamera(ev, sx, sy);
    }, { capture: true, passive: false });
    on(window, 'blur', () => self._close(), true);
  };
  P._close = function () {
    const S = this.ses; if (!S) return;
    for (const [t, type, fn, o] of S.subs) t.removeEventListener(type, fn, o);
    this.ses = null; this.e.wakeUpDude();
  };

  // ── КАДР (из Engine.frame) ──
  P.tick = function (now) {
    const dt = Math.min(0.1, Math.max(0, (now - (this._now || now)) / 1000)); this._now = now;
    const want = this.on ? 1 : 0;
    if (this.t !== want) {
      const st = dt * 1000 / Math.max(1, num(this.e.cfg.drawFadeMs, 200));
      this.t = want > this.t ? Math.min(1, this.t + st) : Math.max(0, this.t - st);
      this.e.wakeUpDude();
      if (this.t === 0 && !this.on && this.e.dom._dimDrop === this) this.e.dom._dimDrop = null;
    }
    const S = this.ses;
    if (S && !S.space && !S.mid && this.e._edgeAutoPan(S.sx, S.sy, dt)) this.e.wakeUpDude();
  };
  // нужны ли кадры (Engine.idleState): плавный вход/выход вида или курсор в полосе автопана
  P.busy = function () {
    if (this.t !== (this.on ? 1 : 0)) return true;
    const S = this.ses; return !!(S && !S.space && !S.mid && this.e._edgeAutoPanSpeed(S.sx, S.sy));
  };

  Graph.DragTargets = DragTargets;
})();
