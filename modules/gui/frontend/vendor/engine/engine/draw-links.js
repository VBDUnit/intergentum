// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · draw-links.js — РЕЖИМ РИСОВАНИЯ СТРЕЛОК.
   Хозяин включает режим (engine.startDrawLinks(opts)), пользователь тянет 3D-линию от ноды к ноде, по отпусканию —
   событие. Что использует (своего — только состояние режима и протяжки):
     · линия — 3D-пунктир оверлея (addLink с концом-точкой { at }, setLinkTo — перецепить на ноду и обратно);
     · ввод — роль указателя 'draw' в input.js (down / move / up, пробел-пан, второй указатель);
     · вид запрещённых — правило DOM-бэкенда dom._dimK(i) там, где пишется прозрачность карточки / узелка и тени;
     · обводка — один элемент на ОДНО тело, пишется только при смене наведения / прилипания (и масштаба);
     · слоты содержимого — dom.setSlotsBlocked (мышь в содержимое не идёт), как у краёв ресайза.
   Двери Вселенной — только чтение (flags, cls, морф цели). Положение — engine.screenRectOf. Скоупов не открывает.
   Кадр (tick) — из Engine.frame, каждый кадр экрана: конец линии под курсором (мир под ним мог уехать), прилипание,
   автопан у края, плавный вход/выход вида запрещённых. Пока идёт протяжка — будит движок (линия перерисовывается). */
(function () {
  const Graph = window.Intergentum.graph;
  const num = (v, d) => (typeof v === 'number' && v === v ? v : d);
  const CLS = () => Graph.Universe.CLS;

  function DrawLinks(engine) {
    this.e = engine;
    this.on = false; this.o = null;
    this.ses = null;          // протяжка: { from, gen, h, pid, sx, sy, tgt, tgtGen, t0 }
    this.hov = -1;            // источник под курсором (до нажатия)
    this.t = 0;               // вход режима 0..1 (вид запрещённых)
    this._now = 0;
    this._ring = new Map();   // тело → { el, k, col } — обводки (0–2 штуки)
  }
  const P = DrawLinks.prototype;

  // ── ПАРАМЕТРЫ ──
  P._norm = function (o) {
    o = o || {}; const C = this.e.cfg;
    // сторона правил: объект родов | false / 'none' — ни одного тела (режим без рисования: «стёрка» и т.п.)
    const side = (s, d) => s === false || s === 'none' ? { agents: false, tools: false, beads: false, gui: false } : ({ agents: s && s.agents != null ? !!s.agents : d.agents, tools: s && s.tools != null ? !!s.tools : d.tools,
      beads: !!(s && s.beads), gui: !!(s && s.gui) });
    const D = { agents: true, tools: true };
    const set = (a) => { const S = new Set(); if (Array.isArray(a)) for (const r of a) { const i = this.e._resolve(r); if (i >= 0) S.add(i + ':' + (this.e.universe.gen[i] | 0)); } return S; };
    const st = o.style || {};
    return {
      style: { asset: st.asset || C.drawLinkAsset || 'link', opacity: num(st.opacity, 1), arrow: st.arrow || 'end', clickable: st.clickable !== false, heightMul: num(st.heightMul, 1) },
      // from: false — рисовать нельзя вовсе: и целей нет (все ноды бледнеют)
      from: side(o.from, D), to: side(o.from === false || o.from === 'none' ? false : o.to, D), allow: set(o.allow), deny: set(o.deny),
      dimOp: num(o.disabledOpacity, num(C.drawDimOpacity, 0.35)), dimSh: num(o.disabledShadowK, num(C.drawDimShadowK, 0.3)),
      fadeMs: Math.max(1, num(o.fadeMs, num(C.drawFadeMs, 200))),
      snapPx: Math.max(0, num(o.snapPx, num(C.drawSnapPx, 8))), minHitPx: Math.max(0, num(o.minHitPx, num(C.drawMinHitPx, 14))),
      ringPx: Math.max(0.5, num(o.ringPx, num(C.drawRingPx, 3))),
      cursor: o.cursor ? String(o.cursor) : 'crosshair',   // CSS cursor режима (например url(eraser.png) 4 28, auto)
      cursorOverLink: o.cursorOverLink ? String(o.cursorOverLink) : null,   // Д-21: над кликабельным оверлеем (нет — cursor)
      // Д-24: ask — «от кого» и «к кому от этого» спрашиваются у хозяина (onLinkDrawAskSources / onLinkDrawAskTargets);
      // роды from / to и allow — правило для ответа 'any', deny — всегда. askTimeoutMs — сколько ждать «к кому» на отпускании.
      ask: !!o.ask, askTimeoutMs: Math.max(0, num(o.askTimeoutMs, num(C.drawAskTimeoutMs, 3000))),
      tooltip: o.tooltip != null ? String(o.tooltip) : null,
      idleTooltip: o.idleTooltip != null && o.idleTooltip !== '' ? String(o.idleTooltip) : null,
      tipMax: Math.max(40, num(o.tooltipMaxPx, num(C.drawTooltipMaxPx, 280))), tipGap: num(o.tooltipGapPx, num(C.drawTooltipGapPx, 18)),
      edgePx: Math.max(1, num(o.autoPanEdgePx, num(C.drawAutoPanEdgePx, 48))), panMax: Math.max(0, num(o.autoPanMaxPx, num(C.drawAutoPanMaxPx, 480)))
    };
  };
  // род тела для правил: 'agents' | 'tools' | 'beads' | 'gui' | null (комната, мёртвое — никогда)
  P._cat = function (i) {
    const u = this.e.universe, C = CLS(), ov = this.e.overlay;
    if (!(i >= 0 && i < u.count) || !(u.flags[i] & 1) || u.cls[i] === C.ROOM) return null;
    if (ov && !ov._linkEndAlive(i)) return null;
    if (u.get_target_morph(i) < 0.5) return 'beads';
    if (u.cls[i] === C.GUI) return 'gui';
    return u.subcls[i] === 1 || u.cls[i] === C.TOOL ? 'tools' : 'agents';
  };
  // правило: запрет главнее разрешения, разрешение — поверх рода
  // ключ «i:gen» без новой строки на каждый вызов (Д-34, решение автора 19.10.2026): строка — одна на тело и поколение
  P._key = function (i) {
    const g = this.e.universe.gen[i] | 0, K = this._kc || (this._kc = []), G = this._kg || (this._kg = []);
    if (G[i] !== g || K[i] === undefined) { K[i] = i + ':' + g; G[i] = g; }
    return K[i];
  };
  P._ok = function (i, side) {
    const c = this._cat(i); if (!c) return false;
    const key = this._key(i), o = this.o;
    if (o.deny.has(key)) return false;
    // Д-24: ответ хозяина — пока не пришёл, нельзя никого; список — только перечисленные (ключ с поколением: родившиеся
    // после ответа и переродившиеся слоты — не в нём); 'any' — по родам и allow, как без вопросов
    if (o.ask) {
      const A = side === 'from' ? this._src : (this.ses && this.ses.ask);
      if (!A || !A.ready) return false;
      if (A.set !== 'any') return A.set.has(key);
    }
    if (o.allow.has(key)) return true;
    return !!o[side][c];
  };
  // ── ВОПРОСЫ ХОЗЯИНУ (Д-24) ──
  // Вопрос — объект q = { kind, fromId, alive, answer(list) }. Ответ — когда угодно позже: [ref…] | 'any' | [].
  // Идемпотентность: каждый вопрос — свой номер; новый вопрос того же вида (новая протяжка, режим перезапущен, выключен,
  // протяжка отменена) делает прежний мёртвым — его answer молча ничего не делает (→ false), q.alive — false. Принят
  // только первый ответ живого вопроса. Исключение в обработчике — вопрос остаётся без ответа (лог), режим живёт.
  P._ask = function (kind, from, holder) {
    const e = this.e, seq = this._askSeq = (this._askSeq | 0) + 1, self = this;
    const A = { seq, ready: false, set: null };
    holder(A);
    const live = () => self.on && self.o.ask && (kind === 'sources' ? self._src === A : !!self.ses && self.ses.ask === A);
    const q = {
      kind, fromId: from >= 0 ? e.nodeIdOf(from) : null,
      get alive() { return live() && !A.ready; },
      answer(list) {
        if (!live() || A.ready) return false;
        A.set = list === 'any' ? 'any' : self._keys(list); A.ready = true;
        self._answered(kind);
        return true;
      }
    };
    const f = kind === 'sources' ? e.onLinkDrawAskSources : e.onLinkDrawAskTargets;
    if (typeof f !== 'function') { console.warn('[Intergentum] режим рисования с ask: нет обработчика', kind === 'sources' ? 'onLinkDrawAskSources' : 'onLinkDrawAskTargets'); return q; }
    try { if (kind === 'sources') f(q); else f(q.fromId, q); } catch (err) { console.error('[Intergentum] ' + (kind === 'sources' ? 'onLinkDrawAskSources' : 'onLinkDrawAskTargets') + ':', err); }
    return q;
  };
  P._keys = function (a) { const S = new Set(); if (Array.isArray(a)) for (const r of a) { const i = this.e._resolve(r); if (i >= 0) S.add(i + ':' + (this.e.universe.gen[i] | 0)); } return S; };
  // режим без протяжки — спросить «от кого» (вкл., нарисовано, отменено); прежний ответ больше не действует
  P._askSources = function () {
    if (!this.on || !this.o.ask || this.ses || this._stopping) return;
    this._ask('sources', -1, (A) => { this._src = A; });
    this._refresh();
  };
  P._answered = function (kind) {
    if (kind === 'targets' && this.ses) { const S = this.ses; if (S.wait) { this._resolveUp(S, null); return; } this._track(); }
    this._refresh();
  };
  // вид и курсор после смены правил: приглушение, обводка под неподвижным курсором, курсор режима
  P._refresh = function () {
    this._dimGen = (this._dimGen | 0) + 1; this.e.dom._dimDirty = true;
    const inp = this.e.input;
    if (!this.ses && this._px != null && this._out === false && inp && !inp.pointers.size && inp._hover) inp._hover({ sx: this._px, sy: this._py });
    this.e.wakeUpDude();
  };
  // курсор: пока «от кого» не пришёл — «подождите»
  P.cursor = function () {
    if (this.o && this.o.ask && !this.ses && !(this._src && this._src.ready)) return 'progress';
    return this.o && this.o.cursor || 'crosshair';
  };
  // Д-21: курсор режима над кликабельным оверлеем (линия, маркер) — свой, если задан, иначе курсор режима
  P.cursorOverLink = function () { return this.o && (this.o.cursorOverLink || this.o.cursor) || 'crosshair'; };
  P.canFrom = function (i) { return this.on && this._ok(i, 'from'); };
  P.canTo = function (i) { const S = this.ses; return this.on && !!S && i !== S.from && this._ok(i, 'to'); };

  // ── РУЧКИ ──
  P.start = function (opts) {
    const was = this.on;
    this.o = this._norm(opts); this.on = true;
    const d = this.e.dom; d._dim = this;   // правило вида запрещённых (dom._dimK)
    d.setSlotsBlocked(true);
    this._dimGen = (this._dimGen | 0) + 1; d._dimDirty = true;
    if (this.ses) this.e.overlay && this.e.overlay.set(this.ses.h, { opacity: this.o.style.opacity });
    this._tipText = this.o.tooltip; this._idleText = this.o.idleTooltip; this._tipSync();
    if (!was) this._t0 = this._now;
    this._src = null;
    if (this.o.ask) this._askSources(); else this._refresh();
    if (d._syncDrawBtn) d._syncDrawBtn();
    this.e.wakeUpDude();
    return true;
  };
  P.stop = function () {
    if (!this.on) return false;
    this._stopping = true; try { this.cancel(); } finally { this._stopping = false; }   // выход — «от кого» не спрашивать
    this.on = false; this._src = null; this._setHov(-1); this._tipSync();
    this.e.dom.setSlotsBlocked(false);
    this._dimGen = (this._dimGen | 0) + 1; this.e.dom._dimDirty = true;
    if (this.e.dom._syncDrawBtn) this.e.dom._syncDrawBtn();
    this.e.wakeUpDude();
    return true;
  };
  // отмена протяжки без событий (выход из режима, detach, clear)
  P.cancel = function () {
    const S = this.ses; if (!S) return;
    this.ses = null;
    if (this.e.overlay) this.e.overlay.remove(S.h);
    this._tipSync();   // режим остался — снова текст ожидания
    this._rings();
    this._askSources();   // Д-24: режим остался — снова «от кого»
    this.e.wakeUpDude();
  };
  // Д-24: отменить протяжку по просьбе хозяина (Esc посреди протяжки), режим остаётся. Пара SnapEnter/Leave закрывается,
  // приходит onLinkDrawCancelled с reason 'host'. Без протяжки — false.
  P.cancelDraw = function (reason = 'host') {
    const S = this.ses; if (!S) return false;
    if (S.tgt >= 0) this._snapEvt('onLinkDrawSnapLeave', S, S.tgt);
    const e = this.e, u = e.universe, fromLive = (u.flags[S.from] & 1) && (u.gen[S.from] | 0) === S.gen;
    this.ses = null; this._rings(); this._tipSync();
    if (e.overlay) e.overlay.remove(S.h);
    if (fromLive) { const w = this._world(S.sx, S.sy); this._emit('onLinkDrawCancelled', { fromId: e.nodeIdOf(S.from), from: S.from, x: w[0], y: w[1], sx: S.sx, sy: S.sy, over: null, room: null, reason, event: null }); }
    this._askSources();
    this._refresh();
    return true;
  };

  // ── ВВОД (зовёт input.js) ──
  // тело под точкой холста с экранным минимумом зоны (мелкие ноды, узелки); null — нет
  P.pickAt = function (sx, sy, test, pad) {
    const e = this.e, u = e.universe, m = this.o.minHitPx;
    let best = -1, bd = Infinity;
    const pk = Graph.ResizeHit && Graph.ResizeHit.pick(u, e.camera, sx, sy);
    if (pk && test(pk.body)) return pk.body;
    // мелкие: зона не меньше minHitPx по стороне, ближайшее к курсору
    for (const i of this._near(sx, sy, m + pad)) {
      if (!test(i)) continue;
      const r = e.screenRectOf(i); if (!r) continue;
      const hw = Math.max(r.w, m) / 2 + pad, hh = Math.max(r.h, m) / 2 + pad, cx = r.x + r.w / 2, cy = r.y + r.h / 2;
      const dx = Math.abs(sx - cx), dy = Math.abs(sy - cy);
      if (dx <= hw && dy <= hh) { const d = dx + dy; if (d < bd) { bd = d; best = i; } }
    }
    return best >= 0 ? best : -1;
  };
  // кандидаты-мелочь у курсора: видимые тела, нарисованные мельче minHitPx (их единицы), — из того, что DOM нарисовал
  P._near = function (sx, sy, R) {
    const d = this.e.dom, out = this._nb || (this._nb = []); out.length = 0;
    const scan = (map) => { for (const [i, el] of map) if (el.style.display !== 'none') out.push(i); };
    scan(d.beads);
    for (const [i, el] of d.cards) if (el.style.display !== 'none' && el._lod >= 2) out.push(i);
    return out;
  };
  P.hover = function (sx, sy) {
    if (!this.on || this.ses) return;
    this._setHov(this.pickAt(sx, sy, (i) => this.canFrom(i), 0));
  };
  // нажатие: true — протяжка начата (роль 'draw'), false — не источник (ввод решает сам: пан и т.п.)
  // ev — событие указателя (для onLinkDrawStart.info.event), необязательно
  P.down = function (pid, sx, sy, ev) {
    if (!this.on || this.ses) return false;
    const i = this.pickAt(sx, sy, (j) => this.canFrom(j), 0);
    if (i < 0) return false;
    const ov = this.e.overlay; if (!ov) return false;
    const w = this._world(sx, sy), st = this.o.style;
    const h = ov.addLink({ from: i, to: { at: [w[0], w[1]] }, asset: st.asset, arrow: st.arrow, opacity: st.opacity, heightMul: st.heightMul, clickable: false, data: { рисование: true } });
    if (h < 0) return false;
    this.ses = { from: i, gen: this.e.universe.gen[i] | 0, h, pid, sx, sy, tgt: -1, tgtGen: -1, ask: null, wait: null };
    this._src = null;   // ответ «от кого» использован — после протяжки спросим заново
    this.setTooltip(this.o.tooltip);
    this._setHov(-1);
    this._dimGen++; this.e.dom._dimDirty = true;   // при протяжке приглушаются не-цели
    // Д-19: протяжка началась — источник известен; хозяин может сменить текст тултипа (после умолчания opts.tooltip)
    { const f = this.e.onLinkDrawStart;
      if (typeof f === 'function') { try { f(this.e.nodeIdOf(i), { from: i, h, setTooltip: (txt) => this.setTooltip(txt), tooltip: this._tipText, event: ev || null }); } catch (err) { console.error('[Intergentum] onLinkDrawStart:', err); } } }
    if (!this.ses) return true;   // хозяин остановил режим из обработчика
    // Д-24: «к кому от X» — линия уже тянется, но не прилипает, пока нет ответа (ответ может прийти и синхронно)
    if (this.o.ask) { const S = this.ses; this._ask('targets', i, (A) => { S.ask = A; }); if (this.ses !== S) return true; }
    this._track();
    this.e.wakeUpDude();
    return true;
  };
  P.move = function (sx, sy) { const S = this.ses; if (!S || S.wait) return; S.sx = sx; S.sy = sy; this._track(); this.e.wakeUpDude(); };
  // отпускание: событие хозяину; его ответ решает судьбу линии и режима
  P.up = function (sx, sy, ev) {
    const S = this.ses; if (!S || S.wait) return;
    if (sx != null) { S.sx = sx; S.sy = sy; this._track(); }
    if (this.ses !== S) return;
    // Д-24: отпустили до ответа «к кому» — ждём ответа (потолок askTimeoutMs) и решаем по точке отпускания (в МИРЕ: камеру
    // за время ожидания можно двигать); конец линии стоит там, где отпустили
    if (this.o.ask && !(S.ask && S.ask.ready) && (this.e.universe.flags[S.from] & 1)) {
      const w = this._world(S.sx, S.sy);
      S.wait = { wx: w[0], wy: w[1], t0: this._now || 0, ev: ev || null };
      this.e.wakeUpDude();
      return;
    }
    this._finishUp(S, ev, null);
  };
  // ожидание кончилось: ответ пришёл (timeout = null) или потолок вышел — цель под точкой отпускания по ответу
  P._resolveUp = function (S, reason) {
    if (this.ses !== S || !S.wait) return;
    const W = S.wait, c = this.e.camera;
    S.sx = (W.wx - c.x) * c.scale; S.sy = (W.wy - c.y) * c.scale;
    S.wait = null;
    if (reason === 'timeout') { if (S.tgt >= 0) this._snapEvt('onLinkDrawSnapLeave', S, S.tgt); S.tgt = -1; }
    else this._track();
    this._finishUp(S, W.ev, reason);
  };
  P._finishUp = function (S, ev, reason) {
    if (this.ses !== S) return;
    const ov = this.e.overlay;
    if (!ov.isLive(S.h)) { this.cancelDraw('endpoint_gone'); return; }
    if (S.tgt >= 0) this._snapEvt('onLinkDrawSnapLeave', S, S.tgt);   // уход с цели — до «нарисована» (пара enter/leave всегда закрыта)
    this.ses = null; this._rings(); this._tipSync();
    this._dimGen++; this.e.dom._dimDirty = true;
    const e = this.e, u = e.universe;
    const fromLive = ov._linkEndAlive(S.from, S.gen);
    const tgt = S.tgt >= 0 && ov._linkEndAlive(S.tgt, S.tgtGen) ? S.tgt : -1;
    if (!fromLive || tgt < 0) {
      if (ov) ov.remove(S.h);
      if (fromLive) {
        const w = this._world(S.sx, S.sy), pk = Graph.ResizeHit && Graph.ResizeHit.pick(u, e.camera, S.sx, S.sy);
        const room = pk && u.cls[pk.body] === CLS().ROOM ? pk.body : this._roomAt(w);
        const over = pk && pk.body !== S.from && u.cls[pk.body] !== CLS().ROOM ? pk.body : -1;
        // reason: 'timeout' — ответа «к кому» не дождались; 'not_allowed' — под точкой нода, но к ней нельзя; 'empty' — мимо нод
        this._emit('onLinkDrawCancelled', { fromId: e.nodeIdOf(S.from), from: S.from, x: w[0], y: w[1], sx: S.sx, sy: S.sy,
          over: pk && pk.body !== S.from ? e.nodeIdOf(pk.body) : null, room: room >= 0 ? e.nodeIdOf(room) : null,
          reason: reason || (over >= 0 ? 'not_allowed' : 'empty'), event: ev || null });
      }
      this._askSources();
      e.wakeUpDude(); return;
    }
    // уже имеющиеся линии между X и Y — в обе стороны (links), и в эту же сторону X → Y (existing, хэндлы)
    const links = ov ? ov.linksBetween(S.from, tgt, S.h) : [];
    const existing = links.filter((l) => l.from === S.from).map((l) => l.h);
    if (ov) ov.set(S.h, { clickable: this.o.style.clickable, data: { рисование: false } });
    const r = this._emit('onLinkDrawn', { from: S.from, to: tgt, fromId: e.nodeIdOf(S.from), toId: e.nodeIdOf(tgt), h: S.h, existing, links, event: ev || null });
    const keepLink = !!(r && r.keepLink), keepMode = !(r && r.keepMode === false);
    if (!keepLink && ov) ov.remove(S.h);
    if (!keepMode) this.stop(); else this._askSources();
    e.wakeUpDude();
  };
  P._emit = function (fn, info) {
    const f = this.e[fn]; if (typeof f !== 'function') return null;
    try { return fn === 'onLinkDrawn' ? f(info.fromId, info.toId, info) : f(info); } catch (err) { console.error('[Intergentum] ' + fn + ':', err); }
    return null;
  };

  // ── КАДР (из Engine.frame) ──
  P.tick = function (now) {
    const dt = Math.min(0.1, Math.max(0, (now - (this._now || now)) / 1000)); this._now = now;
    // вход/выход вида запрещённых — плавно; дошёл — движок может уснуть
    const want = this.on ? 1 : 0;
    if (this.t !== want) {
      const ms = this.o ? this.o.fadeMs : 200, st = dt * 1000 / ms;
      this.t = want > this.t ? Math.min(1, this.t + st) : Math.max(0, this.t - st);
      this.e.dom._dimDirty = true; this.e.wakeUpDude();
      if (this.t === 0 && !this.on) this.e.dom._dim = null;
    }
    if (this._ring.size && this._k !== this.e.camera.scale) { this._k = this.e.camera.scale; this.camChanged(); }
    { const S = this.ses; if (S && S.wait && now - S.wait.t0 >= this.o.askTimeoutMs) this._resolveUp(S, 'timeout'); }
    // смена темы — перекрасить только ВИДИМЫЙ тултип (Д-20: спрятанный после выхода из режима показывался снова)
    if (this._ctip && this._ctip.visible()) this._ctip.theme();
    const S = this.ses; if (!S) return;
    // автопан у края: скорость растёт к краю (квадратично), потолок panMax экранных px/с
    // Д-34: общий помощник engine._edgeAutoPan — край видимой части (setViewInsets), те же настройки; пробел / средняя — пан
    if (!(this.e.input && (this.e.input._draw?.state.space || this.e.input._draw?.mid))) this.e._edgeAutoPan(S.sx, S.sy, dt, this.o.edgePx, this.o.panMax);
    this._track();
    this.e.wakeUpDude();   // протяжка: линия перерисовывается каждый кадр
  };
  // нужны ли кадры экрана (Engine.idleState): протяжка или плавный вход/выход
  P.busy = function () { return !!this.ses || this.t !== (this.on ? 1 : 0); };
  // конец линии под курсором; рядом с допустимой целью — прилип (внутри зоны), отлип — только снаружи зоны + snapPx
  P._track = function () {
    const S = this.ses, ov = this.e.overlay, u = this.e.universe; if (!S || !ov) return;
    if (!ov.isLive(S.h) || !ov._linkEndAlive(S.from, S.gen)) { this.cancelDraw('endpoint_gone'); return; }
    if (S.wait && !(S.ask && S.ask.ready)) return;
    let t = S.tgt;
    if (t >= 0 && (!(u.flags[t] & 1) || (u.gen[t] | 0) !== S.tgtGen || !this.canTo(t) || this.pickAt(S.sx, S.sy, (j) => j === t, this.o.snapPx) !== t)) t = -1;
    if (t < 0) t = this.pickAt(S.sx, S.sy, (j) => this.canTo(j), 0);
    if (t !== S.tgt) {
      const old = S.tgt;
      S.tgt = t; S.tgtGen = t >= 0 ? u.gen[t] | 0 : -1; if (t >= 0) ov.setLinkTo(S.h, t);
      // наведение на цель во время протяжки: хозяин может сменить тултип (info.setTooltip) — например «агент X сможет писать Y»
      if (old >= 0 && (u.flags[old] & 1)) this._snapEvt('onLinkDrawSnapLeave', S, old);
      if (t >= 0 && this.ses === S) this._snapEvt('onLinkDrawSnapEnter', S, t);
    }
    if (this.ses !== S) return;   // обработчик события выключил режим
    if (t < 0) { const w = this._world(S.sx, S.sy); ov.setLinkTo(S.h, { at: [w[0], w[1]] }); }
    this._rings();
    this._tipPlace();
  };
  P._snapEvt = function (fn, S, t) {
    const f = this.e[fn]; if (typeof f !== 'function') return;
    const e = this.e;
    try { f(e.nodeIdOf(S.from), e.nodeIdOf(t), { from: S.from, to: t, h: S.h, setTooltip: (txt) => this.setTooltip(txt), tooltip: this._tipText }); }
    catch (err) { console.error('[Intergentum] ' + fn + ':', err); }
  };

  // ── ТУЛТИП У КУРСОРА (только во время протяжки) ──
  // Текст задаёт хозяин: во время протяжки — opts.tooltip, setTooltip / engine.setDrawTooltip, info.setTooltip в событиях
  // наведения на цель; пока режим включён, а протяжки нет (Д-17), — opts.idleTooltip / engine.setDrawIdleTooltip. Курсор
  // ушёл с холста — тултип ожидания прячется.
  // Экранные px, постоянный размер; сторона — от курсора к середине экрана, с гистерезисом; перенос по tipMax.
  // Запись — только при изменении (текст, тема, сторона, позиция); высота читается один раз на смену текста.
  P.setTooltip = function (txt) { this._tipText = txt == null || txt === '' ? null : String(txt); this._tipSync(); };
  P.setIdleTooltip = function (txt) { this._idleText = txt == null || txt === '' ? null : String(txt); if (this.o) this.o.idleTooltip = this._idleText; this._tipSync(); };
  // какой текст сейчас показывать: протяжка — её; режим без протяжки — ожидания (курсор над холстом); иначе — ничего
  P._tipSync = function () { this._tip(!this.on ? null : this.ses ? this._tipText : (this._out !== false ? null : this._idleText)); };
  // курсор над холстом (зовёт ввод на каждое движение, пока режим включён) и ушёл с холста
  P.pointer = function (sx, sy) {
    this._px = sx; this._py = sy;
    if (this._out !== false) { this._out = false; if (!this.ses) this._tipSync(); }
    if (!this.ses) this._tipPlace();
  };
  P.leave = function () { this._out = true; if (!this.ses) this._tipSync(); };
  // тултип — общий элемент у курсора (Graph.CursorTip, overlay.js): тот же вид, что у подсказки линии (Д-23)
  P._ct = function () { return this._ctip || (this._ctip = new Graph.CursorTip(this.e)); };
  P._tip = function (txt) {
    const t = this._ct();
    if (txt == null) { t.hide(); return; }
    t.show(txt, this.o.tipMax);
    this._tipPlace();
  };
  P._tipPlace = function () {
    const S = this.ses, px = S ? S.sx : this._px, py = S ? S.sy : this._py;
    this._ct().place(px, py, this.o.tipGap);
  };
  P._world = function (sx, sy) { const c = this.e.camera, w = this._w || (this._w = [0, 0]); w[0] = c.x + sx / c.scale; w[1] = c.y + sy / c.scale; return w; };
  P._roomAt = function (w) {
    const u = this.e.universe, d = this.e.dom, r = this._rr || (this._rr = new Float64Array(4)); let best = -1, ba = Infinity;
    for (const [i, el] of d.roomEls) {
      if (el.style.display === 'none' || !(u.flags[i] & 1) || !d.bodyWorldRect(u, i, r)) continue;
      if (w[0] >= r[0] && w[0] <= r[2] && w[1] >= r[1] && w[1] <= r[3]) { const a = (r[2] - r[0]) * (r[3] - r[1]); if (a < ba) { ba = a; best = i; } }
    }
    return best;
  };

  // ── ОБВОДКА (одно-два тела; запись только при смене) ──
  P._setHov = function (i) { if (this.hov === i) return; this.hov = i; this._rings(); };
  P._rings = function () {
    const want = new Set(), S = this.ses;
    if (this.on) { if (S) { want.add(S.from); if (S.tgt >= 0) want.add(S.tgt); } else if (this.hov >= 0) want.add(this.hov); }
    for (const [i, R] of this._ring) if (!want.has(i) || !this._ringEl(i, R)) { if (R.el.parentNode) R.el.parentNode.removeChild(R.el); this._ring.delete(i); }
    for (const i of want) { let R = this._ring.get(i); if (!R) { R = { el: null, k: 0, col: '', host: null }; if (this._ringEl(i, R)) this._ring.set(i, R); } }
  };
  // элемент обводки внутри вида тела (карточка — по кромке изнутри; узелок — кольцо снаружи); false — вида нет
  P._ringEl = function (i, R) {
    const d = this.e.dom, u = this.e.universe, card = d.cards.get(i), bead = card ? null : d.beads.get(i);
    const host = card && card.style.display !== 'none' ? card : bead && bead.style.display !== 'none' ? bead.lastChild : null;
    if (!host) return false;
    const r = this.e.screenRectOf(i), lw = u.get_fact_size_w(i);
    if (!r || !(lw > 0)) return false;
    const k = lw / Math.max(1e-6, r.w);   // логических px на экранный (вид живёт в логических px чанка; раскладку не читаем)
    const t = this.o.ringPx * k;
    const base = card ? card._bgBase : null, col = d._ringColor(base, i);
    if (!R.el || R.host !== host) {
      if (R.el && R.el.parentNode) R.el.parentNode.removeChild(R.el);
      R.el = document.createElement('div'); R.el.setAttribute('data-draw-ring', '1');
      R.el.style.cssText = 'position:absolute;pointer-events:none;box-sizing:border-box;border-style:solid;border-radius:inherit;z-index:3;';
      host.appendChild(R.el); R.host = host; R.k = 0; R.col = '';
    }
    if (R.k !== t) { const s = R.el.style, o = card ? 0 : -t; s.left = s.top = s.right = s.bottom = o + 'px'; s.borderWidth = t + 'px'; if (!card) s.borderRadius = '50%'; R.k = t; }
    if (R.col !== col) { R.el.style.borderColor = col; R.col = col; }
    return true;
  };
  // зум меняет логическую толщину обводки — подправить (запись — только если поменялось)
  P.camChanged = function () { if (this._ring.size) for (const [i, R] of this._ring) this._ringEl(i, R); };
  // вид тела пересоздан (смена LOD, пул) — обводку перевесить
  P.viewChanged = function (i) { if (this._ring.has(i)) this._rings(); };

  // ── ВИД ЗАПРЕЩЁННЫХ (правило для dom._dimK) ──
  // множитель прозрачности тела: 1 — как есть; без режима — 1 (быстрый путь в dom._dimK — d._dim === null)
  P.dimK = function (i, shadow) {
    if (this.t <= 0) return 1;
    let ok;
    const c = this._cat(i);
    if (!c) return 1;   // комнаты не приглушаются
    if (this.ses) ok = i === this.ses.from || this.canTo(i);
    else ok = this.o.ask ? this._ok(i, 'from') : (this._ok(i, 'from') || this._ok(i, 'to'));
    if (ok) return 1;
    const o = this.o, m = shadow ? o.dimSh : o.dimOp;
    return 1 - (1 - m) * this.t;
  };

  Graph.DrawLinks = DrawLinks;
})();
