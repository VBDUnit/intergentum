// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Д-34. Каждый перенос задаёт своё множество разрешений и свою точку.
// Общая маска учитывает число разрешений именно для этого поколения тела.
(function () {
  'use strict';
  const Graph = window.Intergentum.graph;
  const num = (v, d) => (typeof v === 'number' && isFinite(v) ? v : d);

  function DragTargets(engine) {
    this.e = engine;
    this.t = this._now = 0;
    this.targets = new Map();
    this.allowed = new Map();
    this.pointers = new Map();
  }
  const P = DragTargets.prototype;

  P.set = function (o, owner = this) {
    const prev = this.targets.get(owner);
    if (prev) {
      this.targets.delete(owner);
      // Последняя маска остаётся до конца затухания.
      if (this.targets.size) for (const [i, entry] of prev) {
        if (this.allowed.get(i) === entry && !--entry.count) this.allowed.delete(i);
      }
    }
    this.e.wakeUpDude();
    if (o == null) return !!prev;
    if (!this.targets.size) this.allowed.clear();
    this.targets.set(owner, new Map());
    this.e.dom._dimDrop = this;
    return this.add(o.allow, owner);
  };

  P.add = function (list, owner = this) {
    const set = this.targets.get(owner);
    if (!set || !Array.isArray(list)) return 0;
    let n = 0;
    for (const r of list) {
      const i = this.e._resolve(r);
      if (i < 0) continue;
      const gen = this.e.universe.gen[i];
      let entry = this.allowed.get(i);
      if (!entry || entry.gen !== gen) this.allowed.set(i, entry = {gen, count: 0});
      if (set.get(i) !== entry) { set.set(i, entry); entry.count++; }
      n++;
    }
    this.e.wakeUpDude();
    return n;
  };

  P.dimK = function (i, shadow) {
    if (this.t <= 0) return 1;
    const u = this.e.universe;
    if (u.cls[i] === Graph.Universe.CLS.ROOM || this.allowed.get(i)?.gen === u.gen[i]) return 1;
    const C = this.e.cfg, m = shadow ? num(C.drawDimShadowK, 0.3) : num(C.drawDimOpacity, 0.35);
    return 1 - (1 - m) * this.t;
  };

  P.pointer = function (x, y, owner = this, ev) {
    if (x == null) { this._close(owner); return; }
    if (!Number.isFinite(+x) || !Number.isFinite(+y)) return;
    let s = this.pointers.get(owner);
    if (!s) {
      s = {sx: +x, sy: +y, type: ev?.pointerType || 'mouse', space: false, mid: false};
      this.pointers.set(owner, s);
      if (owner === this) this._listen(s);
    }
    if (ev?.pointerType === 'mouse') this._button(s, ev);
    const dx = x - s.sx, dy = y - s.sy;
    s.sx = +x; s.sy = +y;
    if (s.space || s.mid) this.e.input?._pan(s, dx, dy);
    this.e.wakeUpDude();
  };

  P._button = function (s, ev) {
    const mid = !!(ev.buttons & 4);
    if (s.mid && !mid && !s.space) this.e.input?._releaseCamera(s);
    s.mid = mid;
  };

  P.control = function (owner, ev) {
    const s = this.pointers.get(owner), I = this.e.input;
    if (!s || !I) return false;
    if (ev.type === 'wheel') {
      const r = this.e._hostRect || this.e.dom.host.getBoundingClientRect();
      const x = ev.clientX - r.left, y = ev.clientY - r.top;
      if (x < 0 || y < 0 || x > r.width || y > r.height) return false;
      this.e.onGraphInput?.(ev);
      if (I._takeCamera(s, true)) I._wheelCamera(ev, x, y);
      return true;
    }
    if (ev.code !== 'Space' || (ev.type !== 'keydown' && ev.type !== 'keyup')) return false;
    if (ev.type === 'keydown' && I._typing(ev.target)) return false;
    s.space = ev.type === 'keydown';
    if (!s.space && !s.mid) I._releaseCamera(s);
    return true;
  };

  // Автономный вызов dragPointer(x,y) без владельца получает обычные
  // события окна. Для именованных жестов их маршрутизирует хозяин.
  P._listen = function (s) {
    s.events = new AbortController();
    const opts = {capture: true, passive: false, signal: s.events.signal};
    const command = ev => {
      if (this.control(this, ev)) { ev.preventDefault(); ev.stopPropagation(); }
    };
    for (const type of ['keydown', 'keyup', 'wheel']) window.addEventListener(type, command, opts);
    for (const type of ['pointerdown', 'pointermove', 'pointerup']) window.addEventListener(type, ev => {
      if (ev.pointerType === 'mouse') this._button(s, ev);
    }, opts);
    window.addEventListener('blur', () => this._close(this), {...opts, capture: false});
  };

  P._close = function (owner) {
    const s = this.pointers.get(owner);
    if (!s) return;
    this.pointers.delete(owner);
    s.events?.abort();
    this.e.input?._releaseCamera(s);
    this.e.wakeUpDude();
  };
  P.clear = function () {
    for (const owner of this.pointers.keys()) this._close(owner);
    this.targets.clear();
    this.allowed.clear();
    this.t = 0;
    this.e.dom._dimDrop = null;
  };

  // Одна камера — один автопан за такт. Прямое управление приоритетнее.
  P._edge = function () {
    for (const s of this.pointers.values()) {
      if (!s.space && !s.mid && this.e._edgeAutoPanSpeed(s.sx, s.sy)) return s;
    }
  };
  P.tick = function (now, panned) {
    const dt = Math.min(0.1, Math.max(0, (now - (this._now || now)) / 1000)); this._now = now;
    const want = this.targets.size ? 1 : 0;
    if (this.t !== want) {
      const st = dt * 1000 / Math.max(1, num(this.e.cfg.drawFadeMs, 200));
      this.t = want > this.t ? Math.min(1, this.t + st) : Math.max(0, this.t - st);
      this.e.wakeUpDude();
    }
    if (!want && !this.t && this.e.dom._dimDrop === this) {
      this.e.dom._dimDrop = null;
      this.allowed.clear();
    }
    const s = !panned && this._edge();
    if (s && this.e._edgeAutoPan(s.sx, s.sy, dt)) this.e.wakeUpDude();
  };
  P.busy = function () { return this.t !== (this.targets.size ? 1 : 0) || !!this._edge(); };

  Graph.DragTargets = DragTargets;
})();
