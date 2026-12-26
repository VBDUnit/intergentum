// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · audio.js — ЗВУК В МИРЕ ГРАФА (Д-40, 02.11.2026).

   ЛЕНИВО И ВЫКЛЮЧЕНО ПО УМОЛЧАНИЮ (решение автора): пока enable(true) не звали — нет AudioContext, аудиоустройство
   не открывается, звуки не декодируются (load только запоминает источник), таймера нет, кадр движка звук не трогает.

   Голос: источник → громкость голоса → баланс (StereoPannerNode, равная мощность) → шина вида → общая → лимитер → выход.
   Логический голос живёт всегда; реальный (узлы Web Audio) — только пока слышен. Зацикленный неслышимый — ПАУЗА
   (источник стоп, позиция в цикле запомнена), снова слышен — продолжает с того же места.

   ГРОМКОСТЬ — физическая, в дБ (амплитуда только на выходе: 10^(дБ/20)):
     близость — закон обратного расстояния: экранный размер ∝ 1/расстояние → 20·lg(размер/audioRefPx), потолок 0 дБ;
     за краем видимой части — добавочное удаление 20·lg(1 + audioEdgeK·d), d — в долях диагонали; к краю звукового
       фрустума (audioFrustumScreens экранов) — плавное окно в тишину;
     итог = громкость звука + вида + общая + близость + край; ниже audioMinDb — неслышим.
   Позиция — по ФАКТУ (то, что нарисовано), только чтение аксессорами: координат не пишет, скоупы не нужны. */
(function (Graph) {
  'use strict';
  if (Graph.__loaded_audio) return;
  Graph.__loaded_audio = 1;
  const num = (v, d) => (typeof v === 'number' && v === v ? v : d);
  const dbToAmp = (db) => (db <= -150 ? 0 : Math.pow(10, db / 20));
  const FREE = 0, PLAY = 1, VIRT = 2, FADE = 3;

  function Audio(engine) {
    this.e = engine;
    this.on = false;
    this.ctx = null;
    this._src = new Map();      // key → { src: ArrayBuffer | url, buf: AudioBuffer | null, p: Promise, res, rej, state }
    this._kindDb = new Map();   // kind → дБ
    this._bus = new Map();      // kind → GainNode (только при живом контексте)
    this._masterDb = 0;
    this._onEnded = null;
    this._cap = 0;              // голоса выделяются при первом enable(true)
    this._byCh = new Map();     // канал → слот
    this._retrig = new Map();   // звук|тело → время последнего старта, мс
    this._auto = 0;
    this._timer = 0;
    this._lastCam = null;
    this._wp = [0, 0]; this._r4 = [0, 0, 0, 0];
    this.stats = { голосов: 0, реальных: 0, виртуальных: 0, отброшено: 0, украдено: 0, тиков: 0, декодировано: 0 };
  }
  const P = Audio.prototype;

  // ── ВКЛ / ВЫКЛ ──
  P.enable = function (on) {
    if (on === undefined) return this.on;
    on = !!on;
    if (on === this.on) return on;
    if (on) {
      if (!this.ctx) {
        const AC = window.AudioContext || window.webkitAudioContext;
        if (!AC) { console.warn('[Intergentum] звук: браузер без Web Audio'); return false; }
        this.ctx = new AC();
        this._build();
      }
      this.on = true;
      try { this.ctx.resume(); } catch (_) {}
      this._grow();
      for (const [k, r] of this._src) if (r.state === 'wait') this._decode(k, r);
      this._vis = () => { if (!this.on || !this.ctx) return; if (document.hidden && this.e.cfg.audioMuteHidden !== false) this.ctx.suspend(); else this.ctx.resume(); };
      document.addEventListener('visibilitychange', this._vis);
    } else {
      this.on = false;
      for (let s = 0; s < this._cap; s++) if (this.st[s] !== FREE) this._end(s, 30);
      if (this._timer) { clearTimeout(this._timer); this._timer = 0; }
      if (this._vis) { document.removeEventListener('visibilitychange', this._vis); this._vis = null; }
      const c = this.ctx; if (c) setTimeout(() => { if (!this.on && c.state === 'running') c.suspend(); }, 60);
    }
    return this.on;
  };
  P._build = function () {
    const c = this.ctx, C = this.e.cfg;
    this._master = c.createGain(); this._master.gain.value = dbToAmp(this._masterDb);
    if (C.audioLimiter !== false) {
      const L = c.createDynamicsCompressor();
      L.threshold.value = -3; L.knee.value = 0; L.ratio.value = 20; L.attack.value = 0.003; L.release.value = 0.12;
      this._master.connect(L); L.connect(c.destination); this._lim = L;
    } else this._master.connect(c.destination);
  };
  P._busOf = function (kind) {
    let b = this._bus.get(kind);
    if (!b) { b = this.ctx.createGain(); b.gain.value = dbToAmp(this._kindDb.get(kind) || 0); b.connect(this._master); this._bus.set(kind, b); }
    return b;
  };
  P._grow = function () {
    const n = Math.max(1, num(this.e.cfg.audioVoicesMax, 256) | 0);
    if (this._cap >= n) return;
    const old = this._cap, A = (T, o) => { const a = new T(n); if (o) a.set(o.subarray(0, old)); return a; };
    this.st = A(Int8Array, this.st); this.vol = A(Float32Array, this.vol); this.rate = A(Float32Array, this.rate);
    this.loop = A(Int8Array, this.loop); this.pk = A(Int8Array, this.pk);      // место: 0 pan · 1 тело · 2 мир
    this.bi = A(Int32Array, this.bi); this.bg = A(Int32Array, this.bg);
    this.px = A(Float64Array, this.px); this.py = A(Float64Array, this.py);    // тело: dx, dy · мир: x, y · pan: px
    this.tot = A(Float32Array, this.tot); this.pan = A(Float32Array, this.pan); this.amp = A(Float32Array, this.amp);
    this.t0 = A(Float64Array, this.t0); this.off = A(Float64Array, this.off);   // старт в контексте, смещение в звуке на старте
    const keep = (a) => { const r = new Array(n).fill(null); if (a) for (let i = 0; i < old; i++) r[i] = a[i]; return r; };
    this.ch = keep(this.ch); this.snd = keep(this.snd); this.kind = keep(this.kind); this.node = keep(this.node);
    this._cap = n;
  };

  // ── ЗВУКИ ── (выключено — только запомнить; декод — на enable(true))
  P.load = function (key, src) {
    let r = this._src.get(key);
    if (r) return r.p;
    r = { src, buf: null, state: 'wait', p: null, res: null, rej: null };
    r.p = new Promise((res, rej) => { r.res = res; r.rej = rej; });
    r.p.catch(() => {});
    this._src.set(key, r);
    if (this.on) this._decode(key, r);
    return r.p;
  };
  P._decode = function (key, r) {
    r.state = 'decoding';
    const get = typeof r.src === 'string' ? fetch(r.src).then((x) => { if (!x.ok) throw new Error('HTTP ' + x.status); return x.arrayBuffer(); }) : Promise.resolve(r.src.slice ? r.src.slice(0) : r.src);
    get.then((ab) => this.ctx.decodeAudioData(ab)).then((buf) => {
      if (this._src.get(key) !== r) return;
      r.buf = buf; r.state = 'ready'; r.src = null; this.stats.декодировано++; r.res(key);
    }).catch((err) => {
      console.error('[Intergentum] звук: не декодирован', key, err);
      if (this._src.get(key) === r) this._src.delete(key);
      r.rej(err);
    });
  };
  P.unload = function (key) {
    if (!this._src.delete(key)) return false;
    for (let s = 0; s < this._cap; s++) if (this.st[s] !== FREE && this.snd[s] === key) this._end(s, 30);
    return true;
  };

  // ── ГРОМКОСТИ ──
  P.setMasterVolume = function (db) {
    this._masterDb = Math.max(-150, Math.min(24, num(+db, 0)));
    if (this._master) this._master.gain.setTargetAtTime(dbToAmp(this._masterDb), this.ctx.currentTime, 0.02);
  };
  P.setKindVolume = function (kind, db) {
    const v = Math.max(-150, Math.min(24, num(+db, 0)));
    this._kindDb.set(String(kind), v);
    const b = this._bus.get(String(kind)); if (b) b.gain.setTargetAtTime(dbToAmp(v), this.ctx.currentTime, 0.02);
  };
  P.onEnded = function (fn) { this._onEnded = typeof fn === 'function' ? fn : null; };

  // ── ПРОСТРАНСТВО ── → дБ пространства (−Infinity — вне звукового фрустума), баланс в this._panOut
  P._spatial = function (s) { return this._spatialP(this.pk[s], this.bi[s], this.bg[s], this.px[s], this.py[s]); };
  P._spatialP = function (k, bi, bg, px, py) {
    const e = this.e, C = e.cfg;
    this._pend = 0;
    if (k === 0) { this._panOut = Math.max(-1, Math.min(1, px)); return 0; }
    const cam = e.camera, z = cam.scale, V = e._view();
    let wx, wy, S;
    if (k === 1) {
      const u = e.universe, i = bi;
      if (!(i >= 0 && i < u.count) || !(u.flags[i] & 1) || (u.gen[i] | 0) !== bg) return NaN;   // тело умерло
      // ЕЩЁ НЕ ПОЯВИЛОСЬ (решение автора 02.11.2026): тело заведено в этой же команде, скоуп целей его ещё не ставил —
      // ни места, ни размера (цель и факт 0×0). Звук не отбрасываем: ждёт виртуальным, пока тело не появится.
      if (u.get_target_size_w(i) === 0 && u.get_target_size_h(i) === 0 && u.get_fact_size_w(i) === 0 && u.get_fact_size_h(i) === 0) { this._pend = 1; return -Infinity; }
      const r = this._r4;
      if (!e.dom || !e.dom.bodyWorldRect(u, i, r)) return -Infinity;
      wx = (r[0] + r[2]) / 2 + px; wy = (r[1] + r[3]) / 2 + py;
      S = Math.max(r[2] - r[0], r[3] - r[1]) * z;
      // РАЗМЕР НАМЕРЕНИЯ (решение автора): больше 1 — громкость по нему, если он больше нарисованного (новорождённый —
      // узелок, а намерение — будущая карточка; рождение звучит как полная нода)
      const iw = u.intentW[i], ih = u.intentH[i];
      if (iw > 1 || ih > 1) { const ts = this._ts || (this._ts = [0, 0]); Graph.math.localToWorldSize(u, i, iw, ih, ts); const St = Math.max(ts[0], ts[1]) * z; if (St > S) S = St; }
    } else { wx = px; wy = py; S = num(C.audioRefWorld, 160) * z; }
    const sx = (wx - cam.x) * z, sy = (wy - cam.y) * z;
    const hw = V.w / 2, hh = V.h / 2, vx = V.x + hw, vy = V.y + hh;
    const ox = Math.max(0, Math.abs(sx - vx) - hw), oy = Math.max(0, Math.abs(sy - vy) - hh);
    const n = Math.max(1, num(C.audioFrustumScreens, 3)), mx = (n - 1) / 2 * V.w, my = (n - 1) / 2 * V.h;
    const q = Math.max(mx > 0 ? ox / mx : (ox > 0 ? 1 : 0), my > 0 ? oy / my : (oy > 0 ? 1 : 0));   // глубина за краем: 0 — экран, 1 — край фрустума
    if (q >= 1) return -Infinity;
    let db = S > 0 ? Math.min(0, 20 * Math.log10(S / num(C.audioRefPx, 160))) : -Infinity;
    const d = Math.hypot(ox, oy) / Math.max(1, Math.hypot(V.w, V.h));
    db -= 20 * Math.log10(1 + num(C.audioEdgeK, 2) * d);
    const F = num(C.audioEdgeFade, 0.25);
    if (F > 0 && q > 1 - F) { const t = (1 - q) / F, w = t * t * (3 - 2 * t); db += w > 0 ? 20 * Math.log10(w) : -Infinity; }
    this._panOut = Math.max(-1, Math.min(1, (sx - vx) / hw)) * num(C.audioPanWidth, 0.85);
    return db;
  };
  P._total = function (s, sp) { return this.vol[s] + (this._kindDb.get(this.kind[s]) || 0) + this._masterDb + sp; };

  // ── ГОЛОСА ──
  P.play = function (o) {
    o = o || {};
    const st = this.stats, C = this.e.cfg;
    if (!this.on) return null;
    const r = this._src.get(o.sound);
    if (!r || !r.buf) { st.отброшено++; return null; }
    const pl = o.place || { pan: 0 };
    let pk = 0, bi = -1, bg = 0, px = 0, py = 0;
    if (pl.body != null) {
      const ix = this.e._resolve ? this.e._resolve(pl.body) : -1, u = this.e.universe;
      if (!(ix >= 0 && ix < u.count) || !(u.flags[ix] & 1)) { st.отброшено++; return null; }
      pk = 1; bi = ix; bg = u.gen[ix] | 0; px = num(pl.dx, 0); py = num(pl.dy, 0);
    } else if (pl.world) { pk = 2; px = num(+pl.world.x, 0); py = num(+pl.world.y, 0); }
    else px = num(+pl.pan, 0);
    const loop = !!o.loop, vol = Math.max(-150, Math.min(24, num(+o.volumeDb, 0))), kind = o.kind == null ? '' : String(o.kind);
    const now = performance.now();
    if (pk === 1) {   // окно повтора: один звук у одного тела — не чаще audioRetriggerMs
      const rk = o.sound + '|' + bi + '.' + bg, last = this._retrig.get(rk);
      if (last != null && now - last < num(C.audioRetriggerMs, 40)) { st.отброшено++; return null; }
      this._retrig.set(rk, now);
      if (this._retrig.size > 4096) this._retrig.clear();
    }
    // пространство и итог — до выделения слота: прямой расчёт по одному телу (В-1 (а): новорождённое тоже слышно)
    const sp = this._spatialP(pk, bi, bg, px, py), pan0 = this._panOut;
    if (!(sp === sp)) { st.отброшено++; return null; }
    const tot = vol + (this._kindDb.get(kind) || 0) + this._masterDb + sp, MIN = num(C.audioMinDb, -60);
    if (tot < MIN && !loop && !this._pend) { st.отброшено++; return null; }
    // ожидающий появления тела (решение автора 02.11.2026): при краже места — как слышимый, пространство 0
    const totK = this._pend ? vol + (this._kindDb.get(kind) || 0) + this._masterDb : tot;   // одиночный неслышимый — не запускается; зацикленный и «тело ещё не появилось» — стартуют на паузе
    // лимит экземпляров одного звука
    const mps = Math.max(1, num(C.audioMaxPerSound, 8) | 0);
    let same = 0, qs = -1, qv = Infinity;
    for (let s = 0; s < this._cap; s++) if (this.st[s] !== FREE && this.st[s] !== FADE && this.snd[s] === o.sound) { same++; const v = this.st[s] === VIRT ? -Infinity : this.tot[s]; if (v < qv) { qv = v; qs = s; } }
    if (same >= mps) { if (totK > qv && qs >= 0) { this._end(qs, 30); st.украдено++; } else { st.отброшено++; return null; } }
    // канал
    let ch = o.channel;
    if (ch == null || ch === 0 || ch === '0' || ch === '') ch = 'a' + (++this._auto);
    const prev = this._byCh.get(ch);
    if (prev != null) this._end(prev, 30, true);
    // слот: свободный, иначе крадём самый тихий (виртуальные — первыми)
    let slot = -1;
    for (let s = 0; s < this._cap; s++) if (this.st[s] === FREE) { slot = s; break; }
    if (slot < 0) {
      let ws = -1, wv = Infinity;
      for (let s = 0; s < this._cap; s++) { if (this.st[s] === FADE) continue; const v = this.st[s] === VIRT ? -Infinity : this.tot[s]; if (v < wv) { wv = v; ws = s; } }
      if (ws < 0 || !(totK > wv)) { st.отброшено++; return null; }
      this._end(ws, 20, true); this._free(ws, true); st.украдено++; slot = ws;
    }
    const s = slot;
    this.ch[s] = ch; this.snd[s] = o.sound; this.kind[s] = kind; this.loop[s] = loop ? 1 : 0; this.vol[s] = vol;
    const rate = Number.isFinite(o.pitch?.rate) && o.pitch.rate > 0 ? o.pitch.rate : 1;
    const j = o.pitch && o.pitch.jitter > 0 ? +o.pitch.jitter : 0;
    this.rate[s] = j ? rate * (1 + (Math.random() * 2 - 1) * j) : rate;
    this.pk[s] = pk; this.bi[s] = bi; this.bg[s] = bg; this.px[s] = px; this.py[s] = py;
    this.tot[s] = tot; this.pan[s] = pan0; this.amp[s] = dbToAmp(vol + sp); this.off[s] = 0;
    this._byCh.set(ch, s);
    if (tot >= MIN) this._real(s, 0, 0.004); else { this.st[s] = VIRT; this.t0[s] = 0; }
    this._count(); this._arm();
    return ch;
  };
  P._real = function (s, offset, rampSec) {
    const c = this.ctx, r = this._src.get(this.snd[s]);
    if (!r || !r.buf) { this._free(s); return; }
    const src = c.createBufferSource(); src.buffer = r.buf; src.loop = !!this.loop[s]; src.playbackRate.value = this.rate[s];
    const g = c.createGain(), p = c.createStereoPanner(), t = c.currentTime;
    g.gain.value = 0; g.gain.setTargetAtTime(this.amp[s], t, Math.max(0.001, rampSec || 0.004));
    p.pan.value = this.pan[s];
    src.connect(g); g.connect(p); p.connect(this._busOf(this.kind[s]));
    const dur = r.buf.duration, off = this.loop[s] ? ((offset % dur) + dur) % dur : Math.min(offset, dur);
    src.start(t, off);
    const node = { src, g, p };
    src.onended = () => {
      if (this.node[s] !== node) return;   // голос уже заменён / в паузе
      this._free(s);
    };
    this.node[s] = node; this.st[s] = PLAY; this.t0[s] = t; this.off[s] = off;
  };
  // позиция в звуке сейчас (сек) — для паузы зацикленного
  P._pos = function (s) {
    const r = this._src.get(this.snd[s]); if (!r || !r.buf) return 0;
    const p = this.off[s] + (this.ctx.currentTime - this.t0[s]) * this.rate[s], d = r.buf.duration;
    return this.loop[s] ? p % d : Math.min(p, d);
  };
  P._detach = function (s, fadeSec) {
    const nd = this.node[s]; if (!nd) return;
    this.node[s] = null;
    const t = this.ctx.currentTime, f = Math.max(0.005, fadeSec);
    try { nd.g.gain.cancelScheduledValues(t); nd.g.gain.setValueAtTime(nd.g.gain.value, t); nd.g.gain.linearRampToValueAtTime(0, t + f); nd.src.stop(t + f + 0.005); } catch (_) {}
    nd.src.onended = () => { try { nd.src.disconnect(); nd.g.disconnect(); nd.p.disconnect(); } catch (_) {} };
  };
  // конец голоса: затухание fadeMs; quiet — без onEnded (замена в канале, кража)
  P._end = function (s, fadeMs, quiet) {
    if (this.st[s] === FREE) return;
    if (this.node[s]) this._detach(s, (fadeMs == null ? 80 : fadeMs) / 1000);
    this._free(s, quiet);
  };
  P._free = function (s, quiet) {
    if (this.st[s] === FREE) return;
    const ch = this.ch[s];
    if (this.node[s]) this._detach(s, 0.01);
    this.st[s] = FREE; this.snd[s] = null; this.kind[s] = null; this.ch[s] = null;
    if (this._byCh.get(ch) === s) this._byCh.delete(ch);
    this._count();
    if (!quiet && this._onEnded) { try { this._onEnded(ch); } catch (err) { console.error('[Intergentum] звук: onEnded', err); } }
  };
  P.stop = function (channel, o) {
    const s = this._byCh.get(channel); if (s == null) return false;
    this._end(s, o && o.fadeMs != null ? Math.max(0, +o.fadeMs) : 80);
    return true;
  };
  P.set = function (channel, o) {
    const s = this._byCh.get(channel); if (s == null || !o) return false;
    if (o.volumeDb != null) this.vol[s] = Math.max(-150, Math.min(24, num(+o.volumeDb, this.vol[s])));
    if (o.loop != null) { this.loop[s] = o.loop ? 1 : 0; const nd = this.node[s]; if (nd) nd.src.loop = !!o.loop; }
    if (o.place) {
      const pl = o.place;
      if (pl.body != null) { const ix = this.e._resolve(pl.body), u = this.e.universe; if (ix >= 0 && ix < u.count && (u.flags[ix] & 1)) { this.pk[s] = 1; this.bi[s] = ix; this.bg[s] = u.gen[ix] | 0; this.px[s] = num(pl.dx, 0); this.py[s] = num(pl.dy, 0); } }
      else if (pl.world) { this.pk[s] = 2; this.px[s] = num(+pl.world.x, 0); this.py[s] = num(+pl.world.y, 0); }
      else if (pl.pan != null) { this.pk[s] = 0; this.px[s] = num(+pl.pan, 0); }
    }
    this._voice(s, this.ctx.currentTime);
    return true;
  };

  // ── ТИК ГОЛОСОВ (audioUpdateHz; только пока есть голоса) ──
  P._arm = function () {
    if (this._timer || !this.on || !this.stats.голосов) return;
    const ms = 1000 / Math.max(1, num(this.e.cfg.audioUpdateHz, 10));
    this._timer = setTimeout(() => { this._timer = 0; this.tick(); this._arm(); }, ms);
  };
  P.tick = function () {
    if (!this.on || !this.ctx) return;
    const t = this.ctx.currentTime;
    for (let s = 0; s < this._cap; s++) if (this.st[s] === PLAY || this.st[s] === VIRT) this._voice(s, t);
    const cam = this.e.camera, L = this._lastCam || (this._lastCam = { x: 0, y: 0, k: 0 });
    L.x = cam.x; L.y = cam.y; L.k = cam.scale;
    this.stats.тиков++;
  };
  P._voice = function (s, t) {
    const sp = this._spatial(s);
    if (!(sp === sp)) { this._end(s, 120); return; }   // тело умерло — затихает и стоп
    const tot = this._total(s, sp), MIN = num(this.e.cfg.audioMinDb, -60);
    this.tot[s] = tot; this.pan[s] = this._panOut;
    const amp = tot >= MIN ? dbToAmp(this.vol[s] + sp) : 0; this.amp[s] = amp;
    const tau = Math.max(0.001, num(this.e.cfg.audioSmoothMs, 25) / 1000);
    if (this.st[s] === PLAY) {
      if (this.loop[s] && tot < MIN) {   // зацикленный неслышим — пауза с запоминанием места
        this.off[s] = this._pos(s); this._detach(s, 0.04); this.st[s] = VIRT; this._count(); return;
      }
      const nd = this.node[s];
      if (nd) { nd.g.gain.setTargetAtTime(amp, t, tau); nd.p.pan.setTargetAtTime(this.pan[s], t, tau); }
    } else if (this.st[s] === VIRT && tot >= MIN) {
      this._real(s, this.off[s], 0.015); this._count();
    } else if (this.st[s] === VIRT && !this.loop[s] && !this._pend) {
      this._end(s, 0);   // одиночный ждал появления тела — появилось, но неслышим: не запускается (как в play)
    }
  };
  // зовёт движок каждый кадр, только при включённом звуке: камера прыгнула — тик досрочно
  P.onFrame = function () {
    if (!this.stats.голосов) return;
    const cam = this.e.camera, L = this._lastCam;
    if (!L) return;
    const f = num(this.e.cfg.audioCamJumpFrac, 0.25), j = cam.vw * f;
    if (Math.abs((cam.x - L.x) * cam.scale) > j || Math.abs((cam.y - L.y) * cam.scale) > j || Math.abs(Math.log(cam.scale / L.k)) > 0.2) this.tick();
  };
  P._count = function () {
    let a = 0, r = 0, v = 0;
    for (let s = 0; s < this._cap; s++) { const x = this.st[s]; if (x === FREE) continue; a++; if (x === PLAY) r++; else if (x === VIRT) v++; }
    const st = this.stats; st.голосов = a; st.реальных = r; st.виртуальных = v;
  };
  P.destroy = function () {
    this.enable(false);
    if (this.ctx) { try { this.ctx.close(); } catch (_) {} this.ctx = null; }
    this._bus.clear(); this._src.clear(); this._byCh.clear();
  };

  Graph.Audio = Audio;
})(window.Intergentum.graph);
