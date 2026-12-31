// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · ЗАПИСЬ ТРАЕКТОРИЙ (отладка, по умолчанию выкл).
   Покадрово: мировые факт/цель/размер/морф/пин/флаги всех объектов сцены (кап cfg.recMaxObjects, по умолчанию 256 —
   при переполнении: тело сессии, приоритетное, корневые комнаты, затем видимые), камера, сессия жеста директора,
   ввод (указатель, колесо, клавиши), действия (упорядочить, ориентация, перелёт, рождения/смерти, churn и т.п.).
   Пишется только изменившееся (осевшая сцена — пустые кадры не пишутся). Выкл — ноль работы: обёртки ставятся
   на старте записи поверх экземпляра и снимаются на стопе, движок не знает о записи.
   Только чтение мира — аксессорами get_* и Graph.math; ни одной записи в ленты. */
(function () {
  if (!(window.Intergentum.graph && window.Intergentum.graph.debugTools)) return;   // набор отладки выключен (debug-flag.js)
  const Graph = window.Intergentum.graph;
  const COLS = ['k', 'wx', 'wy', 'ws', 'fw', 'fh', 'tx', 'ty', 'm', 'pin', 'fl', 'flx', 'fly'];
  const NC = COLS.length;
  const r1 = (v) => Math.round(v * 10) / 10, r3 = (v) => Math.round(v * 1000) / 1000;

  function Recorder(engine) {
    this.e = engine; this.on = false; this.last = null; this._w = []; this._tick = 0;
  }
  Recorder.prototype.isOn = function () { return this.on; };
  Recorder.prototype.start = function (opts) {
    if (this.on) return false;
    const e = this.e, u = e.universe, d = e.demiurge, CFG = e.cfg, self = this;
    opts = opts || {};
    this.cap = opts.maxObjects || CFG.recMaxObjects || 256;
    this.maxFrames = opts.maxFrames || CFG.recMaxFrames || 7200;
    this.full = false;
    this.t0 = performance.now(); this.fn = 0;
    this.objs = []; this._key = new Map(); this._prev = new Map();
    this.frames = []; this._ev = []; this._cam = null; this._sess = ''; this._st = '';
    // СВОДКА ЛАГОВ — по КАЖДОМУ вызову frame (и по тем, что в frames не попали): счётчики и пять самых долгих.
    this._lag = { prev: -1, frames: 0, dtOver25: 0, dtOver33: 0, dtOver50: 0, wOver8: 0, wOver16: 0, wMax: 0, dtTop: [], wTop: [] };
    this._wp = [0, 0]; this._tp = [0, 0];
    // ── обёртки (экземпляр, снимаются на стопе) ──
    const wrap = (obj, name, tag) => {
      const orig = obj[name]; if (typeof orig !== 'function') return;
      const had = Object.prototype.hasOwnProperty.call(obj, name);
      obj[name] = function () {
        const r = orig.apply(this, arguments);
        if (self.on) self._ev.push(['a', tag + '.' + name, self._args(arguments), self._val(r)]);
        return r;
      };
      self._w.push(() => { if (had) obj[name] = orig; else delete obj[name]; });
    };
    ['arrange', 'setLayoutOrientation', 'flyTo', 'setDetached', 'setNodeSize', 'setPriority', 'setScrubbing', 'setViewInsets', 'cancelFly', 'setTheme'].forEach((n) => wrap(e, n, 'e'));
    ['spawn', 'spawnRoom', 'kill', 'dissolve', 'clear', 'addEdge', 'removeEdge'].forEach((n) => wrap(d, n, 'd'));
    if (e.dom && typeof e.dom.onStress === 'function') wrap(e.dom, 'onStress', 'hud');
    // КТО ПИСАЛ ЦЕЛЬ: двери целей/пина/ручного места — только для записываемых тел и только при изменении;
    // в кадр уходит [объект, дверь, x, y, шаг такта] (шаг — u._phaseName, его ставит такт). Двери зовутся как были —
    // проверки скоупов остаются в оригинале, обёртка только смотрит.
    this._sel0 = new Set(); this._tw = []; this._s2buf = [];
    // ВТОРАЯ СТАБИЛИЗАЦИЯ — что она сделала с записываемыми ведомыми (только чтение её буфера W ПОСЛЕ такта; файл
    // stabilizer2.js не тронут, обёртка — на свойство Graph.PhysStab2.tick, демиург зовёт его по имени).
    if (Graph.PhysStab2 && typeof Graph.PhysStab2.tick === 'function') {
      const P2 = Graph.PhysStab2, orig2 = P2.tick;
      P2.tick = function (uu) {
        const r = orig2.apply(this, arguments);
        if (self.on && uu === u) { try { self._s2(u); } catch (err) { console.error('[Intergentum] rec s2', err); } }
        return r;
      };
      this._w.push(() => { P2.tick = orig2; });
    }
    const DOORS = { set_target_slot: 'слот', set_target_anchor: 'якорь', set_pin_weight: 'пин', set_relax_request: 'стравл', instant_set_node_place: 'ручн', instant_reset_node_place: 'ручн-снят' };
    for (const name in DOORS) {
      const orig = u[name]; if (typeof orig !== 'function') continue;
      const had = Object.prototype.hasOwnProperty.call(u, name), tag = DOORS[name];
      const getOld = name === 'set_target_slot' ? (i) => [u.get_target_slot_x(i), u.get_target_slot_y(i)]
        : name === 'set_target_anchor' ? (i) => [u.get_target_anchor_x(i), u.get_target_anchor_y(i)]
        : name === 'set_pin_weight' ? (i) => [u.get_pin_weight(i), 0]
        : name === 'set_relax_request' ? (i) => [u.get_relax_request(i), 0] : null;
      u[name] = function (i, a, b) {
        if (!self.on || !self._sel0.has(i)) return orig.apply(this, arguments);
        const o = getOld ? getOld(i) : null;
        const r = orig.apply(this, arguments);
        const x = +a, y = b === undefined ? 0 : +b;
        if (!o || Math.abs(o[0] - x) > 0.05 || Math.abs(o[1] - y) > 0.05) {
          const st = (new Error().stack || '').split('\n').slice(2, 6).map((s) => { const m = s.match(/at (?:new )?([\w$.]+)/); return m ? m[1].replace(/^(Universe|Demiurge|Engine|Director|PhysStab2|Relax|Aligner|Stabilizer)\.prototype\./, '$1.') : '?'; }).filter((s) => s !== 'u.<computed>' && s !== '?').slice(0, 3).join('<');
          self._tw.push([self._obj(i), tag, r1(x), r1(y), String(u._phaseName || '-').slice(0, 24), st]);
        }
        return r;
      };
      this._w.push(() => { if (had) u[name] = orig; else delete u[name]; });
    }
    { const orig = e.frame, had = Object.prototype.hasOwnProperty.call(e, 'frame');
      // w — время работы engine.frame (мс): два performance.now() вокруг вызова, только пока идёт запись
      e.frame = function (now) { const t0 = performance.now(); const r = orig.call(this, now); if (self.on) self._frame(now, r, performance.now() - t0); return r; };
      this._w.push(() => { if (had) e.frame = orig; else delete e.frame; }); }
    // ── ввод: слушатели хоста, захват, пассивные ──
    const host = e.dom && e.dom.host;
    if (host) {
      const hr = () => host.getBoundingClientRect();
      const P = (ev) => { const b = hr(); self._ev.push(['p', ev.type.slice(7), r1(ev.clientX - b.left), r1(ev.clientY - b.top), ev.buttons | 0, ev.pointerId | 0]); };
      const W = (ev) => { const b = hr(); self._ev.push(['w', r1(ev.deltaX), r1(ev.deltaY), r1(ev.clientX - b.left), r1(ev.clientY - b.top), ev.ctrlKey ? 1 : 0]); };
      const K = (ev) => { self._ev.push(['k', ev.type, ev.key]); };
      const LT = ['pointerdown', 'pointerup', 'pointercancel'];
      const MV = (ev) => { if (ev.buttons) P(ev); else self._hover = [r1(ev.clientX - hr().left), r1(ev.clientY - hr().top)]; };
      LT.forEach((t) => host.addEventListener(t, P, true));
      host.addEventListener('pointermove', MV, { capture: true, passive: true });
      host.addEventListener('wheel', W, { capture: true, passive: true });
      window.addEventListener('keydown', K, true); window.addEventListener('keyup', K, true);
      this._w.push(() => {
        LT.forEach((t) => host.removeEventListener(t, P, true));
        host.removeEventListener('pointermove', MV, { capture: true });
        host.removeEventListener('wheel', W, { capture: true });
        window.removeEventListener('keydown', K, true); window.removeEventListener('keyup', K, true);
      });
      // ── индикатор REC ──
      const ind = document.createElement('div');
      ind.style.cssText = 'position:absolute;top:8px;right:10px;z-index:2147483000;pointer-events:none;font:600 12px ui-monospace,monospace;color:#ff4b3e;background:rgba(0,0,0,.6);padding:3px 8px;border-radius:4px;letter-spacing:.04em';
      host.appendChild(ind); this._ind = ind;
      const upd = () => { ind.textContent = '● REC ' + ((performance.now() - self.t0) / 1000).toFixed(1) + ' с · ' + self.frames.length + ' кадров · ' + self.objs.length + ' объектов' + (self.full ? ' · ПОЛНО' : ''); };
      upd(); this._indT = setInterval(upd, 250);
      this._w.push(() => { clearInterval(self._indT); if (ind.parentNode) ind.parentNode.removeChild(ind); self._ind = null; });
    }
    this.on = true;
    this._ev.push(['a', 'rec.start', [u.count, this.cap], null]);
    if (e.dom && e.dom._syncRecBtn) e.dom._syncRecBtn();
    e.wakeUpDude();
    return true;
  };
  Recorder.prototype.stop = function () {
    if (!this.on) return null;
    this.on = false;
    for (let k = this._w.length - 1; k >= 0; k--) { try { this._w[k](); } catch (err) { console.error('[Intergentum] rec unwrap', err); } }
    this._w = [];
    const e = this.e, CFG = e.cfg;
    this.last = {
      format: 'intergentum-rec-1',
      date: new Date().toISOString(),
      page: location.pathname.split('/').pop(),
      durSec: r3((performance.now() - this.t0) / 1000),
      cols: COLS,
      colsHelp: 'k — номер объекта в objs; wx,wy — центр факта в мире; ws — мировой масштаб; fw,fh — факт-размер (тело: логический, × ws = мировой; комната: факт-рамка, мировая); tx,ty — центр цели в мире; m — морф факта; pin — вес пина; fl — флаги (1 жив, 128 парит, 64 растворение); flx,fly — у комнаты смещение факт-рамки от тела',
      lag: this._lagReport(),
      lagHelp: 'по КАЖДОМУ вызову frame: dt — интервал от предыдущего (мс, по метке кадра), w — работа engine.frame (мс); dtTop / wTop — пять самых долгих [n, t, dt, w, ran, дроссель с, бодрых]. Большой dt при дросселе > 0 и ran 0 — мир спал, не лаг. Большой dt при малом w — время ушло вне движка (сборка мусора, отрисовка браузера, другой код страницы)',
      evHelp: "p — указатель [вид, x, y (px от хоста), кнопки, id]; w — колесо [dx, dy, x, y, ctrl]; k — клавиша; a — действие [имя, аргументы, ответ]; кадр: n — номер вызова frame, t — мс от старта, w — мс работы engine.frame, ran — тик мира исполнен, cam — [x, y, k] при смене, s — сессия директора при смене, st — [пинов, стравливается, бодрых, дроссель с], hov — курсор без кнопок; tw — записи в двери цели [объект, дверь (слот — локальный слот, якорь — якорь корневой, пин, стравл, ручн — ручное место жеста), x, y, шаг такта, кто записал]; s2 — вторая стабилизация по записываемым ведомым [объект, роль 0/1/2/3, влип, старт x,y, факт x,y, итог x,y, мешают[[объект, роль, комната, пересечение w, h]]] и s2st [тактов, пинов, мера до, мера после]",
      cfg: { layoutOrientation: CFG.layoutOrientation, maxObjects: this.cap, maxFrames: this.maxFrames, full: this.full },
      objs: this.objs,
      frames: this.frames
    };
    if (e.dom && e.dom._syncRecBtn) e.dom._syncRecBtn();
    return this.last;
  };
  Recorder.prototype.toggle = function () { if (this.on) { this.stop(); return false; } this.start(); return true; };
  Recorder.prototype.download = function () {
    const L = this.last; if (!L) return false;
    const s = JSON.stringify(L), b = new Blob([s], { type: 'application/json' });
    const a = document.createElement('a'); a.href = URL.createObjectURL(b);
    a.download = 'intergentum_rec_' + L.date.replace(/[:.]/g, '-').slice(0, 19) + '.json';
    document.body.appendChild(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
    return s.length;
  };
  Recorder.prototype._val = function (v) { return v == null || typeof v === 'number' || typeof v === 'string' || typeof v === 'boolean' ? v : (Array.isArray(v) ? v.slice(0, 16).map((x) => this._val(x)) : typeof v); };
  Recorder.prototype._args = function (a) {
    const o = [];
    for (let k = 0; k < a.length; k++) {
      const v = a[k];
      if (v == null || typeof v !== 'object' || Array.isArray(v)) { o.push(this._val(v)); continue; }
      const q = {}; let n = 0;
      for (const key in v) { if (n++ > 16) break; const x = v[key]; if (typeof x !== 'function') q[key] = this._val(x); }
      o.push(q);
    }
    return o;
  };
  Recorder.prototype._obj = function (i) {
    const u = this.e.universe, d = this.e.demiurge, g = u.gen[i] | 0, key = i * 65536 + (g & 65535);
    let k = this._key.get(key);
    if (k === undefined) {
      const m = (d.meta && d.meta[i]) || {};
      k = this.objs.length;
      this.objs.push({ i, gen: g, id: m.activityId != null ? m.activityId : null, label: m.label != null ? String(m.label).slice(0, 40) : null, preset: m.preset || null,
        room: u.cls[i] === Graph.Universe.CLS.ROOM, parent: u.parentIdx[i], roomIdx: u.roomIdx[i], since: this.fn });
      this._key.set(key, k);
    }
    return k;
  };
  Recorder.prototype._pick = function () {
    const e = this.e, u = this.e.universe, CLSR = Graph.Universe.CLS.ROOM, cap = this.cap, out = this._sel || (this._sel = []);
    out.length = 0;
    let live = 0; for (let i = 0; i < u.count; i++) if (u.flags[i] & 1) live++;
    if (live <= cap) { for (let i = 0; i < u.count; i++) if (u.flags[i] & 1) out.push(i); return out; }
    const seen = this._seen || (this._seen = new Set()); seen.clear();
    const add = (i) => { if (i >= 0 && (u.flags[i] & 1) && !seen.has(i) && out.length < cap) { seen.add(i); out.push(i); } };
    for (const g of e.director?.probe() || []) add(g.i);
    add(u.get_priority_body ? u.get_priority_body() : -1);
    for (let i = 0; i < u.count && out.length < cap; i++) if ((u.flags[i] & 1) && u.cls[i] === CLSR && u.roomIdx[i] < 0) add(i);
    for (let i = 0; i < u.count && out.length < cap; i++) if ((u.flags[i] & 1) && e.isVisible(i)) add(i);
    return out;
  };
  // s2 = [объект, роль (0 толкаемый, 1 ведомый-пин, 2 мусор, 3 упёртый), влип, старт x,y (цель укладки), факт x,y (куда
  // тянули), итог x,y, мешают[[объект, роль, комната?, пересечение w×h]]]; мешают — тела буфера, чьи коробки (комната —
  // с отступами рамки) пересекают коридор от итога до факта шириной коробки ведомого. Свои предки не считаются.
  Recorder.prototype._s2 = function (u) {
    const W = u._stabWorld; if (!W || !W.n) return;
    // реформа по уровням: роль и влип — из буфера уровня (W.lrole, W.lstuck); тело вне решённых уровней — роль сборки
    const RL = (q) => (W.lrole && W.lrole[q] >= 0) ? W.lrole[q] : W.role[q];
    const st = u.stats.stab2 || {};
    for (let k = 0; k < W.n; k++) {
      const i = W.idx[k]; if (!this._sel0.has(i)) continue;
      const moved = Math.abs(W.cx[k] - W.origX[k]) > 0.05 || Math.abs(W.cy[k] - W.origY[k]) > 0.05;
      if (RL(k) !== 1 && !moved) continue;
      const anc = new Set(); for (let p = u.parentIdx[i]; p >= 0; p = u.parentIdx[p]) anc.add(p);
      for (let r = u.roomIdx[i]; r >= 0; r = u.roomIdx[r]) anc.add(r);
      const fact = Graph.math.getWorldPos(u, i, this._s2point || (this._s2point = [0, 0]));
      const x0 = Math.min(W.cx[k], fact[0]) - W.ex[k], x1 = Math.max(W.cx[k], fact[0]) + W.ex[k];
      const y0 = Math.min(W.cy[k], fact[1]) - W.ey[k], y1 = Math.max(W.cy[k], fact[1]) + W.ey[k];
      const blk = [];
      for (let q = 0; q < W.n && blk.length < 8; q++) {
        if (q === k || RL(q) === 2) continue;
        const j = W.idx[q]; if (anc.has(j)) continue;
        const hx = W.ex[q], hy = W.ey[q], x = W.cx[q] + W.ox[q], y = W.cy[q] + W.oy[q];
        const ix = Math.min(x1, x + hx) - Math.max(x0, x - hx), iy = Math.min(y1, y + hy) - Math.max(y0, y - hy);
        if (ix > 0.5 && iy > 0.5) blk.push([this._obj(j), RL(q), W.isRoom[q], r1(ix), r1(iy)]);
      }
      this._s2buf.push([this._obj(i), RL(k), W.lstuck ? W.lstuck[k] | 0 : (W.stuck ? W.stuck[k] | 0 : 0), r1(W.origX[k]), r1(W.origY[k]), r1(fact[0]), r1(fact[1]), r1(W.cx[k]), r1(W.cy[k]), blk]);
    }
    this._s2st = [st.такты | 0, st.пинов | 0, +(st.мераДо || 0).toFixed(1), +(st.мераПосле || 0).toFixed(1)];
  };
  // пятёрка самых долгих: массив из 5, вставка с вытеснением минимума (аллокация только на попадание в топ)
  function top5(arr, key, rec) {
    if (arr.length < 5) { arr.push(rec); return; }
    let mi = 0; for (let q = 1; q < 5; q++) if (arr[q][key] < arr[mi][key]) mi = q;
    if (rec[key] > arr[mi][key]) arr[mi] = rec;
  }
  Recorder.prototype._lagReport = function () {
    const L = this._lag, by = (k) => (a, b) => b[k] - a[k];
    return { frames: L.frames, dtOver25: L.dtOver25, dtOver33: L.dtOver33, dtOver50: L.dtOver50, wOver8: L.wOver8, wOver16: L.wOver16, wMax: r1(L.wMax),
      dtTop: L.dtTop.slice().sort(by(2)), wTop: L.wTop.slice().sort(by(3)) };
  };
  Recorder.prototype._frame = function (now, ran, wMs) {
    const e = this.e, u = e.universe, M = Graph.math, CLSR = Graph.Universe.CLS.ROOM;
    this.fn++;
    { const L = this._lag, w = +wMs || 0, dt = L.prev >= 0 ? now - L.prev : 0; L.prev = now; L.frames++;
      if (dt > 25) L.dtOver25++; if (dt > 33) L.dtOver33++; if (dt > 50) L.dtOver50++;
      if (w > 8) L.wOver8++; if (w > 16) L.wOver16++; if (w > L.wMax) L.wMax = w;
      if (dt > 25 || w > 8) { const rec = [this.fn, r1(now - this.t0), r1(dt), r1(w), ran ? 1 : 0, r3(+e._minInterval || 0), u.activeCount | 0];
        if (dt > 25) top5(L.dtTop, 2, rec); if (w > 8) top5(L.wTop, 3, rec); } }
    if (this.full) return;
    const f = { n: this.fn, t: r1(now - this.t0), w: r1(+wMs || 0) };
    let any = false;
    if (ran) f.ran = 1;
    const c = e.camera, cam = [r1(c.x), r1(c.y), r3(c.scale)];
    if (!this._cam || cam[0] !== this._cam[0] || cam[1] !== this._cam[1] || cam[2] !== this._cam[2]) { f.cam = cam; this._cam = cam; any = true; }
    const gestures = e.director?.probe() || [];
    const sk = gestures.map(g => [g.kind, g.i, g.gen, g.zone, +g.symmetric].join(':')).join('|');
    if (sk !== this._sess) {
      f.gestures = gestures.map(g => ({ kind: g.kind, k: this._obj(g.i), zone: g.zone || null, symmetric: g.symmetric }));
      f.s = f.gestures[0] || null;   // прежнее поле для читателей записей одного жеста
      this._sess = sk; any = true;
    }
    const ds = (e.director && e.director.stats) || {};
    const st = [ds.пинов | 0, ds.стравливается | 0, u.activeCount | 0, r3(+e._minInterval || 0)], sts = st.join(',');
    if (sts !== this._st) { f.st = st; this._st = sts; any = true; }
    if (this._ev.length) { f.ev = this._ev; this._ev = []; any = true; }
    if (this._hover) { f.hov = this._hover; this._hover = null; any = true; }
    const sel = this._pick(), rows = [], wp = this._wp, tp = this._tp, row = this._row || (this._row = new Array(NC));
    for (let q = 0; q < sel.length; q++) {
      const i = sel[q], isR = u.cls[i] === CLSR;
      M.getWorldPos(u, i, wp); M.localTargetToWorld(u, i, tp);
      const ws = M.getWorldScale(u, i);
      row[0] = this._obj(i); row[1] = r1(wp[0]); row[2] = r1(wp[1]); row[3] = r3(ws);
      if (isR) { row[4] = r1(u.get_fact_frame_w(i)); row[5] = r1(u.get_fact_frame_h(i)); row[11] = r1(u.get_fact_frame_lx(i)); row[12] = r1(u.get_fact_frame_ly(i)); }
      else { row[4] = r1(u.get_fact_size_w(i)); row[5] = r1(u.get_fact_size_h(i)); row[11] = 0; row[12] = 0; }
      row[6] = r1(tp[0]); row[7] = r1(tp[1]); row[8] = r3(u.get_fact_morph(i)); row[9] = r3(u.get_pin_weight(i)); row[10] = u.flags[i] | 0;
      const pk = row[0], prev = this._prev.get(pk);
      let ch = !prev;
      if (prev) for (let k = 1; k < NC; k++) if (prev[k] !== row[k]) { ch = true; break; }
      if (ch) { const cp = row.slice(); rows.push(cp); this._prev.set(pk, cp); }
    }
    if (rows.length) { f.rows = rows; any = true; }
    if (this._tw.length) { f.tw = this._tw; this._tw = []; any = true; }
    if (this._s2buf.length) { f.s2 = this._s2buf; f.s2st = this._s2st; this._s2buf = []; any = true; }
    this._sel0.clear(); for (let q = 0; q < sel.length; q++) this._sel0.add(sel[q]);
    if (!any) return;
    this.frames.push(f);
    if (this.frames.length >= this.maxFrames) this.full = true;
  };

  Graph.Recorder = Recorder;
  Graph.recorderOf = function (engine) { return engine.recorder || (engine.recorder = new Recorder(engine)); };
})();
