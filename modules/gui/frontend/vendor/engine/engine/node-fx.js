// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · node-fx.js — ЭФФЕКТЫ ТЕЛ (10.10.2026, решения автора). Привлечение внимания и прочее «поверх вида» тела.

   Что это: на тело (нода-карточка, узелок, комната) накладывается ноль или несколько эффектов одновременно. Эффект не
   координаты: Вселенная, скоупы и укладка его не видят. Мир читается дверями, пишется только вид (фон элемента).

   ХРАНЕНИЕ — разрежённое: slot[i] — null | запись { i, gen, list: [эффекты], el }; плюс плотный список записей
   с эффектами. Покадровый обход — только по нему: 10k тел без эффектов — ноль работы. Тело умерло (поколение) —
   запись снимается, вид восстанавливается.

   ТИПЫ — реестр NodeFx.defineType(name, impl):
     views: ['card' | 'bead' | 'room', …] — к какому ВИДУ тела применим (решение автора: эффект знает, к кому
            применим; что кому вызывать — забота вызывающего). Вид сейчас не из списка — эффект «не видно».
     opts(cfg, o) → нормализованные настройки        start(fx)
     step(fx, ctx) → false — эффект закончился; ctx = { dt (с; 0 — часы стоят), seen, prio }; пишет fx.ch.<канал>
   КАНАЛЫ — эффект не пишет DOM сам, он кладёт значение в канал; несколько эффектов складываются правилом канала,
   аппликатор пишет DOM только при изменении. Сейчас: bgGain (усиление светлоты фона, нейтраль 1, сложение — max:
   две вспышки разом не дают ×9) и shadowOp (множитель тени карточки, min; только тёмная тема — противофаза вспышке).

   ВИДИМОСТЬ: элемент вида есть, показан и пересекает экран. Эффекту с visibleOnly часы идут только пока видно.
   ТИК — свой, частотой экрана, мимо дросселя движка (engine.js, рядом с overlay.animTick): движок спит — эффекты идут.

   ЦВЕТ (bgGain): относительный цвет CSS от базового фона элемента, в OKLCH — оттенок и хрома не трогаются:
     тёмная тема — L' = min(cap, L·g) (cfg.nodeFlashLCap);  светлая — темнота × g: L' = 1 − (1 − L)·g.
   Базовый фон каждого вспыхиваемого элемента пишет dom-backend через _bgSet (запоминает базу) — смена LOD, пул и
   тема не затирают вспышку. */
(function () {
  const Graph = window.Intergentum.graph;
  const TYPES = Object.create(null), TYPE_LIST = [];
  const CHANNELS = {
    bgGain: { neutral: 1, combine: (a, b) => (b > a ? b : a) },     // усиление светлоты фона — max
    shadowOp: { neutral: 1, combine: (a, b) => (b < a ? b : a) },   // множитель прозрачности тени карточки — min (только тёмная тема)
    rotDeg: { neutral: 0, combine: (a, b) => a + b },                // Д-41: поворот карточки, градусы — сумма
    outlineOp: { neutral: 0, combine: Math.max },
  };
  const num = (v, d) => (typeof v === 'number' && v === v ? v : d);

  function NodeFx(engine) {
    this.e = engine;
    this.slot = [];
    this.live = [];
    this.byH = new Map();
    this.nextH = 1;
    this._t = 0;
    this._r = new Float64Array(4);
    this._ch = { bgGain: 1, shadowOp: 1, rotDeg: 0 };
    this.stats = { эффектов: 0, тел: 0, видно: 0, записей: 0 };
    this.ok = typeof CSS !== 'undefined' && CSS.supports && CSS.supports('color', 'oklch(from red calc(l * 2) c h)');
    if (!this.ok) console.warn('[Intergentum] эффекты тел: браузер не умеет относительный цвет (oklch from …) — вспышки выключены');
  }
  NodeFx.defineType = function (name, impl) {
    impl.name = name;
    const prev = TYPES[name]; if (prev) TYPE_LIST.splice(TYPE_LIST.indexOf(prev), 1);
    TYPES[name] = impl; TYPE_LIST.push(impl);
    return impl;
  };
  NodeFx.TYPES = TYPES;
  NodeFx.CHANNELS = CHANNELS;
  const P = NodeFx.prototype;

  // ссылка на тело: индекс (текущее поколение) или id ноды «i.gen»
  P._ref = function (ref) {
    const u = this.e.universe;
    let i = -1, g = -1;
    if (typeof ref === 'number') { i = ref | 0; g = i >= 0 && i < u.count ? u.gen[i] | 0 : -1; }
    else if (typeof ref === 'string') { const m = /^(\d+)\.(\d+)$/.exec(ref); if (m) { i = +m[1]; g = +m[2]; } }
    if (!(i >= 0) || i >= u.count || !(u.flags[i] & 1) || (u.gen[i] | 0) !== g) return null;
    return [i, g];
  };
  // вид тела сейчас: элемент, чей фон вспыхивает, и род вида; null — вида нет (отсечено, скрыто)
  P._view = function (i) {
    const u = this.e.universe, dom = this.e.dom, R = Graph.Universe.CLS.ROOM;
    if (u.cls[i] === R) {
      const el = dom.roomEls.get(i);
      if (!el || el.style.display === 'none') return null;
      if (el._mode === 'simple') return this._v(el, 'room');
      const ov = dom.roomOverlays && dom.roomOverlays.get(i);
      return ov && ov.style.display !== 'none' ? this._v(ov, 'room') : null;
    }
    const c = dom.cards.get(i);
    if (c && c.style.display !== 'none') return this._v(c, 'card');
    const b = dom.beads.get(i);
    if (b && b.style.display !== 'none') return this._v(b.lastChild, 'bead');
    return null;
  };
  const VV = { el: null, kind: '' };
  P._v = function (el, kind) { VV.el = el; VV.kind = kind; return VV; };
  P._onScreen = function (i) {
    const e = this.e, cam = e.camera, r = this._r;
    if (!e.dom.bodyWorldRect(e.universe, i, r)) return false;
    const k = cam.scale, x0 = (r[0] - cam.x) * k, y0 = (r[1] - cam.y) * k, x1 = (r[2] - cam.x) * k, y1 = (r[3] - cam.y) * k;
    return x1 > 0 && y1 > 0 && x0 < cam.vw && y0 < cam.vh;
  };

  // ── РУЧКИ ──
  // add(ref, type, opts) → хэндл (> 0) | −1 (нет тела, нет типа, тип не применим к роду тела)
  P.add = function (ref, type, opts) {
    const T = TYPES[type];
    if (!T) { console.warn('[Intergentum] эффекты тел: нет типа', type); return -1; }
    const r = this._ref(ref); if (!r) return -1;
    const u = this.e.universe, i = r[0], room = u.cls[i] === Graph.Universe.CLS.ROOM;
    if (room ? T.views.indexOf('room') < 0 : (T.views.indexOf('card') < 0 && T.views.indexOf('bead') < 0)) {
      console.warn('[Intergentum] эффекты тел: тип ' + type + ' не применим к ' + (room ? 'комнате' : 'ноде')); return -1;
    }
    let rec = this.slot[i];
    if (rec && rec.gen !== r[1]) { this._drop(rec); rec = null; }
    if (!rec) { rec = this.slot[i] = { i, gen: r[1], list: [], el: null }; this.live.push(rec); }
    const fx = { h: this.nextH++, type: T, rec, o: T.opts(this.e.cfg, opts || {}), stop: false, ch: {} };
    T.start(fx);
    rec.list.push(fx); this.byH.set(fx.h, fx);
    this.stats.эффектов = this.byH.size; this.stats.тел = this.live.length;
    return fx.h;
  };
  // снять: эффект доигрывает (вспышка — текущий спад); now — сразу, вид восстанавливается в этом же тике
  P.remove = function (h, now) {
    const fx = this.byH.get(h); if (!fx) return false;
    fx.stop = true; if (now) fx.kill = true;
    return true;
  };
  P.removeAll = function (ref, type, now) {
    const r = this._ref(ref); if (!r) return 0;
    const rec = this.slot[r[0]]; if (!rec || rec.gen !== r[1]) return 0;
    let n = 0;
    for (const fx of rec.list) if (!type || fx.type.name === type) { fx.stop = true; if (now) fx.kill = true; n++; }
    return n;
  };
  P.has = function (ref, type) {
    const r = this._ref(ref); if (!r) return false;
    const rec = this.slot[r[0]]; if (!rec || rec.gen !== r[1]) return false;
    for (const fx of rec.list) if (!fx.stop && (!type || fx.type.name === type)) return true;
    return false;
  };
  P.isLive = function (h) { return this.byH.has(h); };
  // хочет ли модуль кадров экрана (внешний таймер не должен засыпать): есть хоть один эффект
  P.busy = function () { return this.live.some(rec => rec.list.some(fx => !fx.type.moves || fx.type.moves(fx))); };
  P.clear = function () { for (let n = this.live.length - 1; n >= 0; n--) this._drop(this.live[n], n); };

  P._restore = function (rec) {
    const el = rec.el; rec.el = null;
    if (el && el._fxOwner === rec) { this.e.dom._fxApply(el, 1, null); this.e.dom._fxShadow(el, 1); }
    if (el && el._rotOwner === rec) this.e.dom._fxRot(el, 0, null);
    if (rec.outline) { rec.outline.remove(); rec.outline = null; }
  };
  P._drop = function (rec, n) {
    this._restore(rec);
    for (const fx of rec.list) this.byH.delete(fx.h);
    rec.list.length = 0;
    if (this.slot[rec.i] === rec) this.slot[rec.i] = null;
    const L = this.live, k = n != null ? n : L.indexOf(rec);
    if (k >= 0) { L[k] = L[L.length - 1]; L.pop(); }
    this.stats.эффектов = this.byH.size; this.stats.тел = L.length;
  };

  // ── ТИК (каждый кадр экрана) ──
  const CTX = { dt: 0, seen: false, prio: false };
  P.tick = function (nowMs) {
    const L = this.live;
    const dt = this._t ? Math.max(0, Math.min(0.1, (nowMs - this._t) / 1000)) : 0;
    this._t = nowMs;
    if (!L.length || !this.ok) return;
    const e = this.e, u = e.universe, dom = e.dom, prio = u.get_priority_body(), ch = this._ch;
    let vis = 0, wr = 0;
    for (let n = L.length - 1; n >= 0; n--) {
      const rec = L[n], i = rec.i;
      if (!(u.flags[i] & 1) || (u.gen[i] | 0) !== rec.gen) { this._drop(rec, n); continue; }
      const v = this._view(i), el = v ? v.el : null, kind = v ? v.kind : '';
      if (rec.el && rec.el !== el) this._restore(rec);
      const seen = !!el && this._onScreen(i);
      for (const c in CHANNELS) ch[c] = CHANNELS[c].neutral;
      for (let k = rec.list.length - 1; k >= 0; k--) {
        const fx = rec.list[k], ok = seen && fx.type.views.indexOf(kind) >= 0;
        CTX.dt = ok || !fx.o.visibleOnly ? dt : 0; CTX.seen = ok; CTX.prio = prio === i;
        if (fx.kill || fx.type.step(fx, CTX) === false) { rec.list.splice(k, 1); this.byH.delete(fx.h); continue; }
        if (ok) for (const c in fx.ch) ch[c] = CHANNELS[c].combine(ch[c], fx.ch[c]);
      }
      if (seen) { vis++; wr += dom._fxApply(el, ch.bgGain, rec); if (kind === 'card') { wr += dom._fxShadow(el, ch.shadowOp); wr += dom._fxRot(el, ch.rotDeg, rec); } rec.el = el; }
      if (rec.outline || (seen && ch.outlineOp > 0)) {
        wr += dom._fxOutline(rec, el, seen ? ch.outlineOp : 0, this._r, e.camera);
      }
      if (!rec.list.length) this._drop(rec, n);
    }
    this.stats.эффектов = this.byH.size; this.stats.тел = L.length; this.stats.видно = vis; this.stats.записей = wr;
  };

  // ── ТИП 'flash' — ВСПЫШКИ ФОНА (решения автора 10.10.2026) ──
  // Резкая вспышка (мгновенно до gain), спад decayMs по (1 − t)^pow, пауза pauseMs, снова. Вспышка засчитывается,
  // когда её спад досмотрен до конца. count > 0 — столько вспышек; 0 — пока тело не станет приоритетным; −1 — пока
  // не снимут. Снятие и «стала приоритетной» — текущий спад доигрывает, в паузе — конец сразу.
  NodeFx.defineType('flash', {
    views: ['card', 'bead', 'room'],
    opts: (C, o) => ({
      gain: Math.max(1, num(o.gain, num(C.nodeFlashGain, 3))),
      decay: Math.max(0.016, num(o.decayMs, num(C.nodeFlashDecayMs, 1000)) / 1000),
      pause: Math.max(0, num(o.pauseMs, num(C.nodeFlashPauseMs, 300)) / 1000),
      count: num(o.count, num(C.nodeFlashCount, 3)) | 0,
      pow: Math.max(0.1, num(o.pow, num(C.nodeFlashPow, 2.5))),
      visibleOnly: o.visibleOnly !== false
    }),
    start: (fx) => { fx.ph = 0; fx.tp = 0; fx.done = 0; fx.ch.bgGain = fx.o.gain; fx.ch.shadowOp = 0; },
    step: (fx, ctx) => {
      const o = fx.o;
      if (o.count === 0 && ctx.prio) fx.stop = true;
      fx.tp += ctx.dt;
      if (fx.ph === 0 && fx.tp >= o.decay) {
        fx.done++; fx.tp -= o.decay; fx.ph = 1;
        if (fx.stop || (o.count > 0 && fx.done >= o.count)) return false;
      }
      if (fx.ph === 1) {
        if (fx.stop) return false;
        if (fx.tp >= o.pause) { fx.tp = Math.min(fx.tp - o.pause, o.decay * 0.5); fx.ph = 0; }
      }
      // фаза вспышки e ∈ [0, 1]: фон — 1 + (gain − 1)·e; тень — 1 − e (противофаза: пик — тени нет, спад — проявляется)
      const ev = fx.ph === 0 ? Math.pow(1 - Math.min(1, fx.tp / o.decay), o.pow) : 0;
      fx.ch.bgGain = 1 + (o.gain - 1) * ev; fx.ch.shadowOp = 1 - ev;
      return true;
    }
  });

  // ── ТИП 'highlight' — ПОДСВЕТКА ИЗВНЕ (10.10.2026; engine.setHighlight): ровное усиление фона, вход и выход за fadeMs.
  // Без счёта видимости: время идёт всегда (подсветка — отклик на мышь над деревом, а не «досмотри»). Снятие — плавный выход.
  NodeFx.defineType('highlight', {
    views: ['card', 'bead', 'room'],
    opts: (C, o) => ({
      gain: Math.max(1, num(o.gain, num(C.nodeHighlightGain, 1.6))),
      fade: Math.max(0.016, num(o.fadeMs, num(C.nodeHighlightFadeMs, 150)) / 1000),
      visibleOnly: false
    }),
    start: (fx) => { fx.lv = 0; fx.ch.bgGain = 1; },
    step: (fx, ctx) => {
      const o = fx.o, d = ctx.dt / o.fade;
      fx.lv = fx.stop ? fx.lv - d : Math.min(1, fx.lv + d);
      if (fx.lv <= 0 && fx.stop) return false;
      const t = fx.lv < 0 ? 0 : fx.lv, e = t * t * (3 - 2 * t);
      fx.ch.bgGain = 1 + (o.gain - 1) * e;
      return true;
    }
  });

  NodeFx.defineType('outline', {
    views: ['card'],
    opts: (C, o) => ({ fade: Math.max(0.016, num(o.fadeMs, num(C.nodeHighlightFadeMs, 150)) / 1000) }),
    moves: fx => fx.stop || fx.lv < 1,
    start: fx => { fx.lv = 0; fx.ch.outlineOp = 0; },
    step: (fx, ctx) => {
      const step = ctx.dt / fx.o.fade;
      fx.lv = fx.stop ? Math.max(0, fx.lv - step) : Math.min(1, fx.lv + step);
      fx.ch.outlineOp = fx.lv;
      return !fx.stop || fx.lv > 0;
    }
  });

  // ── ТИП 'sway' — ПОКАЧИВАНИЕ (Д-41, 02.11.2026): привлечь внимание движением. Только карточка (узелок/комната — не качаются;
  // у узелка эффект ждёт, пока он станет карточкой). Один качок = период: от 0 вверх до +A, через 0 до −A и обратно в 0 —
  // маятник: между крайними положениями кривая cubic in-out (у крайних скорость 0, у нуля наибольшая); на входе и выходе
  // качка амплитуда нарастает/спадает за 15 % периода (без рывка с места). Между качками — pauseMs.
  // count > 0 — столько качков; 0 — пока тело не станет приоритетным; −1 — пока не снимут. Снятие — текущий качок
  // доигрывает до нуля (в паузе — конец сразу); now — сразу 0.
  const cubicIO = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
  const swayWave = (u, cubic) => {   // u ∈ [0, 1): 0 → +1 → 0 → −1 → 0
    const p = (u + 0.25) % 1;        // фаза маятника: 0 — у −1, 0.5 — у +1
    if (!cubic) return -Math.cos(2 * Math.PI * p);
    return p < 0.5 ? -1 + 2 * cubicIO(p * 2) : 1 - 2 * cubicIO((p - 0.5) * 2);
  };
  NodeFx.defineType('sway', {
    views: ['card'],
    opts: (C, o) => ({
      angle: num(o.angleDeg, num(C.nodeSwayAngleDeg, 10)),
      period: Math.max(0.05, num(o.periodMs, num(C.nodeSwayPeriodMs, 900)) / 1000),
      pause: Math.max(0, num(o.pauseMs, num(C.nodeSwayPauseMs, 400)) / 1000),
      count: num(o.count, num(C.nodeSwayCount, 3)) | 0,
      cubic: (o.ease == null ? (C.nodeSwayEase || 'cubic') : o.ease) !== 'sine',
      visibleOnly: o.visibleOnly !== false
    }),
    start: (fx) => { fx.ph = 0; fx.tp = 0; fx.done = 0; fx.ch.rotDeg = 0; },
    step: (fx, ctx) => {
      const o = fx.o;
      if (o.count === 0 && ctx.prio) fx.stop = true;
      fx.tp += ctx.dt;
      if (fx.ph === 0 && fx.tp >= o.period) {
        fx.done++; fx.tp -= o.period; fx.ph = 1;
        if (fx.stop || (o.count > 0 && fx.done >= o.count)) { fx.ch.rotDeg = 0; return false; }
      }
      if (fx.ph === 1) {
        if (fx.stop) { fx.ch.rotDeg = 0; return false; }
        if (fx.tp >= o.pause) { fx.tp = Math.min(fx.tp - o.pause, o.period * 0.25); fx.ph = 0; }
      }
      if (fx.ph === 1) { fx.ch.rotDeg = 0; return true; }
      const u = fx.tp / o.period, E = 0.15;
      const env = u < E ? cubicIO(u / E) : (u > 1 - E ? cubicIO((1 - u) / E) : 1);
      fx.ch.rotDeg = o.angle * env * swayWave(u, o.cubic);
      return true;
    }
  });

  Graph.NodeFx = NodeFx;
})(window.Intergentum.graph);
