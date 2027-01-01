// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · draw-links.js — РЕЖИМ РИСОВАНИЯ СТРЕЛОК.
   Хозяин включает режим (engine.startDrawLinks(opts)), пользователь тянет 3D-линию от ноды к ноде, по отпусканию —
   событие. Что использует (своего — только состояние режима и протяжки):
     · линия — 3D-пунктир оверлея (addLink с концом-точкой { at }, setLinkTo — перецепить на ноду и обратно);
     · ввод — роль указателя 'draw' в input.js (down / move / up, пробел-пан, второй указатель);
     · вид запрещённых — правило DOM-бэкенда dom._dimK(i) там, где пишется прозрачность карточки / узелка и тени;
     · обводка — один элемент на ОДНО тело, пишется только при смене наведения / прилипания (и масштаба);
     · слоты перехватывает input.js только для указателя с инструментом.
   Двери Вселенной — только чтение (flags, cls, морф цели). Положение — engine.screenRectOf. Скоупов не открывает.
   Кадр (tick) — из Engine.frame, каждый кадр экрана: конец линии под курсором (мир под ним мог уехать), прилипание,
   автопан у края, плавный вход/выход вида запрещённых. Пока идёт протяжка — будит движок (линия перерисовывается). */
(function () {
  const Graph = window.Intergentum.graph;
  const num = (v, d) => (typeof v === 'number' && v === v ? v : d);
  const CLS = () => Graph.Universe.CLS;

  // Выбор инструмента живёт дольше нажатия. Сессия внутри него принадлежит
  // конкретному захвату, включая время ожидания ответа после отпускания.
  function DrawLinks(engine) {
    this.e = engine;
    this.tools = new Map();
    this._ring = new Map();
    this.serial = 0;
    this.active = 0;
  }
  const D = DrawLinks.prototype;
  D.get = function (owner = null) {
    const tool = this.tools.get(owner);
    return tool?.on ? tool : null;
  };
  D.start = function (opts, owner = null) {
    let tool = this.tools.get(owner);
    if (!tool) {
      tool = new DrawTool(this, owner);
      this.tools.set(owner, tool);
    }
    return tool.start(opts);
  };
  D.stop = function (owner) { return this.get(owner)?.stop() || false; };
  D.clear = function () {
    for (const tool of this.tools.values()) { tool.stop(); tool.tip?.el?.remove(); }
    this.tools.clear();
    this.e.dom._dim = null;
    this._rings();
  };
  D.cancelAll = function (why) {
    for (const tool of this.tools.values()) tool.cancelDraw(why);
  };
  D.busy = function () {
    for (const tool of this.tools.values()) if (tool.busy()) return true;
    return false;
  };
  D.tick = function (now) {
    if (!this.tools.size) return false;
    let panned = false;
    this._inFrame = true;
    for (const [owner, tool] of this.tools) {
      if (tool.tick(now, panned)) panned = true;
      if (!tool.on && !tool.t) {
        tool.tip?.el?.remove();
        this.tools.delete(owner);
      }
    }
    this._inFrame = false;
    if (this._ringDirty) this._rings();
    if (!this.tools.size) this.e.dom._dim = null;
    if (this._ring.size && this._k !== this.e.camera.scale) { this._k = this.e.camera.scale; this.camChanged(); }
    return panned;
  };
  D.dimK = function (i, shadow) {
    // Нода, доступная хотя бы одному указателю, остаётся светлой.
    let k = -1;
    for (const tool of this.tools.values()) {
      if (this.active && !tool.on) continue;
      k = Math.max(k, tool.dimK(i, shadow));
      if (k >= 1) return 1;
    }
    return k >= 0 ? k : 1;
  };

  function DrawTool(group, owner) {
    this.group = group; this.owner = owner; this.e = group.e;
    this.on = false; this.o = null;
    this.ses = null;          // протяжка: { from, gen, h, pid, sx, sy, tgt, tgtGen, t0 }
    this.hov = -1;            // источник под курсором (до нажатия)
    this.t = 0;               // вход режима 0..1 (вид запрещённых)
    this._now = 0;
  }
  const P = DrawTool.prototype;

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
    const live = () => {
      if (!self.on || !self.o.ask) return false;
      if (kind === 'sources') return self._src === A;
      const s = self.ses;
      if (s?.ask !== A || !e.overlay._linkEndAlive(from, s.gen)) return false;
      return !s.wait || s.wait.target < 0 || e.overlay._linkEndAlive(s.wait.target, s.wait.gen);
    };
    const q = {
      kind, owner: this.owner, attempt: this.ses?.attempt, fromId: from >= 0 ? e.nodeIdOf(from) : null,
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
    if (!this.on || !this.o.ask || this.ses) return;
    this._ask('sources', -1, (A) => { this._src = A; });
    this._refresh();
  };
  P._answered = function (kind) {
    if (kind === 'targets' && this.ses) { const S = this.ses; if (S.wait) { this._resolveUp(S, null); return; } this._track(); }
    this._refresh();
  };
  // вид и курсор после смены правил: приглушение, обводка под неподвижным курсором, курсор режима
  P._refresh = function () {
    this.e.dom._dimDirty = true;
    if (!this.ses) this.e.input?.refreshHover();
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
    if (this.ses) this.stop();
    if (!this.on) { this.activation = ++this.group.serial; this.group.active++; }
    this.o = this._norm(opts); this.on = true;
    const d = this.e.dom; d._dim = this.group;   // правило вида запрещённых (dom._dimK)
    d._dimDirty = true;
    this._tipText = this.o.tooltip; this._idleText = this.o.idleTooltip; this._tipSync();
    this._src = null;
    if (this.o.ask) this._askSources(); else this._refresh();
    if (d._syncDrawBtn) d._syncDrawBtn();
    this.e.wakeUpDude();
    return true;
  };
  P.stop = function () {
    if (!this.on) return false;
    this.on = false; this.group.active--;
    if (this.ses) this.e.overlay?.remove(this.ses.h);
    this.ses = null; this._src = null; this.hov = -1;
    this.group._rings();
    this._tipSync();
    this.e.input?.refreshHover();
    this.e.dom._dimDirty = true;
    if (this.e.dom._syncDrawBtn) this.e.dom._syncDrawBtn();
    this.e.wakeUpDude();
    return true;
  };
  // Д-24: отменить протяжку по просьбе хозяина (Esc посреди протяжки), режим остаётся. Пара SnapEnter/Leave закрывается,
  // приходит onLinkDrawCancelled с reason 'host'. Без протяжки — false.
  P.cancelDraw = function (reason = 'host') {
    const S = this.ses; if (!S) return false;
    if (S.tgt >= 0 && this.e.universe.gen[S.tgt] === S.tgtGen) this._snapEvt('onLinkDrawSnapLeave', S, S.tgt);
    const e = this.e, u = e.universe, fromLive = (u.flags[S.from] & 1) && (u.gen[S.from] | 0) === S.gen;
    this.ses = null; this.group._rings(); this._tipSync();
    if (e.overlay) e.overlay.remove(S.h);
    const w = this._world(S.sx, S.sy);
    this._emit('onLinkDrawCancelled', { owner: this.owner, attempt: S.attempt, fromId: S.fromId, from: S.from,
      x: w[0], y: w[1], sx: S.sx, sy: S.sy, over: null, room: null, reason: fromLive ? reason : 'endpoint_gone', event: null });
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
    const session = this.ses = { attempt: ++this.group.serial, fromId: this.e.nodeIdOf(i), from: i, gen: this.e.universe.gen[i] | 0, h, pid, sx, sy, tgt: -1, tgtGen: -1, ask: null, wait: null };
    this._src = null;   // ответ «от кого» использован — после протяжки спросим заново
    this.setTooltip(this.o.tooltip);
    this.hov = -1; this.group._rings();
    this.e.dom._dimDirty = true;   // при протяжке приглушаются не-цели
    // Д-19: протяжка началась — источник известен; хозяин может сменить текст тултипа (после умолчания opts.tooltip)
    { const f = this.e.onLinkDrawStart;
      if (typeof f === 'function') { try { f(this.e.nodeIdOf(i), { owner: this.owner, attempt: session.attempt, from: i, h, setTooltip: (txt) => this.ses === session && this.setTooltip(txt), tooltip: this._tipText, event: ev || null }); } catch (err) { console.error('[Intergentum] onLinkDrawStart:', err); } } }
    if (this.ses !== session) return true;   // хозяин остановил режим из обработчика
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
    // До ответа или таймаута конец линии остаётся в точке отпускания в мире.
    if (this.o.ask && !(S.ask && S.ask.ready) && (this.e.universe.flags[S.from] & 1)) {
      const w = this._world(S.sx, S.sy);
      // Пока идёт проверка, и камера, и сами тела могут уехать. Ответ
      // разрешает только тело под курсором в момент отпускания.
      const target = this.pickAt(S.sx, S.sy, j => j !== S.from && this._cat(j), 0);
      if (target >= 0 && this._emit('onLinkDrawWait', { owner: this.owner, attempt: S.attempt,
        fromId: S.fromId, toId: this.e.nodeIdOf(target) }) === false) {
        this.cancelDraw('host');
        return;
      }
      if (this.ses !== S) return;
      S.wait = { target, gen: this.e.universe.gen[target], wx: w[0], wy: w[1], t0: performance.now(), ev: ev || null };
      this.e.wakeUpDude();
      return;
    }
    this._finishUp(S, ev, null);
  };
  // ожидание кончилось: ответ пришёл (timeout = null) или потолок вышел — цель под точкой отпускания по ответу
  P._resolveUp = function (S, reason) {
    if (this.ses !== S || !S.wait) return;
    if (!this.e.overlay._linkEndAlive(S.from, S.gen)) { this.cancelDraw('endpoint_gone'); return; }
    const W = S.wait, c = this.e.camera;
    S.sx = (W.wx - c.x) * c.scale; S.sy = (W.wy - c.y) * c.scale;
    S.wait = null;
    if (W.target >= 0 && !this.e.overlay._linkEndAlive(W.target, W.gen)) { this.cancelDraw('endpoint_gone'); return; }
    if (!reason && W.target >= 0 && this.canTo(W.target)) {
      S.tgt = W.target; S.tgtGen = W.gen;
      this.e.overlay.setLinkTo(S.h, S.tgt);
      this._snapEvt('onLinkDrawSnapEnter', S, S.tgt);
    } else if (!reason) reason = W.target < 0 ? 'empty' : 'not_allowed';
    this._finishUp(S, W.ev, reason, W);
  };
  P._finishUp = function (S, ev, reason, released) {
    if (this.ses !== S) return;
    const ov = this.e.overlay;
    if (!ov.isLive(S.h) || !ov._linkEndAlive(S.from, S.gen)) { this.cancelDraw('endpoint_gone'); return; }
    if (S.tgt >= 0 && this.e.universe.gen[S.tgt] === S.tgtGen) this._snapEvt('onLinkDrawSnapLeave', S, S.tgt);   // уход с цели — до «нарисована» (пара enter/leave всегда закрыта)
    this.ses = null; this.group._rings(); this._tipSync();
    this.e.dom._dimDirty = true;
    const e = this.e, u = e.universe;
    const tgt = S.tgt >= 0 && ov._linkEndAlive(S.tgt, S.tgtGen) ? S.tgt : -1;
    if (tgt < 0) {
      ov.remove(S.h);
      const w = this._world(S.sx, S.sy);
      const pk = released ? null : Graph.ResizeHit?.pick(u, e.camera, S.sx, S.sy);
      const room = pk && u.cls[pk.body] === CLS().ROOM ? pk.body : this._roomAt(w);
      const over = released ? released.target : pk && pk.body !== S.from ? pk.body : -1;
      this._emit('onLinkDrawCancelled', { owner: this.owner, attempt: S.attempt, fromId: S.fromId,
        from: S.from, x: w[0], y: w[1], sx: S.sx, sy: S.sy, over: over >= 0 ? e.nodeIdOf(over) : null,
        room: room >= 0 ? e.nodeIdOf(room) : null,
        reason: reason || (over >= 0 && u.cls[over] !== CLS().ROOM ? 'not_allowed' : 'empty'), event: ev || null });
      this._askSources();
      e.wakeUpDude(); return;
    }
    // уже имеющиеся линии между X и Y — в обе стороны (links), и в эту же сторону X → Y (existing, хэндлы)
    const links = ov ? ov.linksBetween(S.from, tgt, S.h) : [];
    const existing = links.filter((l) => l.from === S.from).map((l) => l.h);
    if (ov) ov.set(S.h, { clickable: this.o.style.clickable, data: { рисование: false } });
    const r = this._emit('onLinkDrawn', { owner: this.owner, attempt: S.attempt, from: S.from, to: tgt, fromId: e.nodeIdOf(S.from), toId: e.nodeIdOf(tgt), h: S.h, existing, links, event: ev || null });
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
  P.tick = function (now, panned) {
    const dt = Math.min(0.1, Math.max(0, (now - (this._now || now)) / 1000)); this._now = now;
    // вход/выход вида запрещённых — плавно; дошёл — движок может уснуть
    const want = this.on ? 1 : 0;
    if (this.t !== want) {
      const ms = this.o ? this.o.fadeMs : 200, st = dt * 1000 / ms;
      this.t = want > this.t ? Math.min(1, this.t + st) : Math.max(0, this.t - st);
      this.e.dom._dimDirty = true; this.e.wakeUpDude();
    }
    { const S = this.ses; if (S && S.wait && now - S.wait.t0 >= this.o.askTimeoutMs) this._resolveUp(S, 'timeout'); }
    // смена темы — перекрасить только ВИДИМЫЙ тултип (Д-20: спрятанный после выхода из режима показывался снова)
    if (this.tip && this.tip.visible()) this.tip.theme();
    const S = this.ses; if (!S) return;
    // автопан у края: скорость растёт к краю (квадратично), потолок panMax экранных px/с
    // Д-34: общий помощник engine._edgeAutoPan — край видимой части (setViewInsets), те же настройки; пробел / средняя — пан
    const rec = this.e.input?.pointers.get(S.pid);
    const pan = !panned && !S.wait && !rec?.state.space && !rec?.mid && !rec?.pinch &&
      this.e._edgeAutoPan(S.sx, S.sy, dt, this.o.edgePx, this.o.panMax);
    this._track();
    this.e.wakeUpDude();
    return pan;
  };

  P.busy = function () { return !!this.ses || this.t !== (this.on ? 1 : 0); };
  // конец линии под курсором; рядом с допустимой целью — прилип (внутри зоны), отлип — только снаружи зоны + snapPx
  P._track = function () {
    const S = this.ses, ov = this.e.overlay, u = this.e.universe; if (!S || !ov) return;
    if (!ov.isLive(S.h) || !ov._linkEndAlive(S.from, S.gen)) { this.cancelDraw('endpoint_gone'); return; }
    if (S.wait) {
      if (S.wait.target >= 0 && !ov._linkEndAlive(S.wait.target, S.wait.gen)) this.cancelDraw('endpoint_gone');
      return;
    }
    let t = S.tgt;
    if (t >= 0 && (!(u.flags[t] & 1) || (u.gen[t] | 0) !== S.tgtGen || !this.canTo(t) || this.pickAt(S.sx, S.sy, (j) => j === t, this.o.snapPx) !== t)) t = -1;
    if (t < 0) t = this.pickAt(S.sx, S.sy, (j) => this.canTo(j), 0);
    if (t !== S.tgt) {
      const old = S.tgt, oldGen = S.tgtGen;
      S.tgt = t; S.tgtGen = t >= 0 ? u.gen[t] | 0 : -1; if (t >= 0) ov.setLinkTo(S.h, t);
      // наведение на цель во время протяжки: хозяин может сменить тултип (info.setTooltip) — например «агент X сможет писать Y»
      if (old >= 0 && u.gen[old] === oldGen && (u.flags[old] & 1)) this._snapEvt('onLinkDrawSnapLeave', S, old);
      if (t >= 0 && this.ses === S) this._snapEvt('onLinkDrawSnapEnter', S, t);
    }
    if (this.ses !== S) return;   // обработчик события выключил режим
    if (t < 0) { const w = this._world(S.sx, S.sy); ov.setLinkTo(S.h, { at: [w[0], w[1]] }); }
    this.group._rings();
    this._tipPlace();
  };
  P._snapEvt = function (fn, S, t) {
    const f = this.e[fn]; if (typeof f !== 'function') return;
    const e = this.e;
    try { f(S.fromId, e.nodeIdOf(t), { owner: this.owner, attempt: S.attempt, from: S.from, to: t, h: S.h, setTooltip: (txt) => this.ses === S && this.setTooltip(txt), tooltip: this._tipText }); }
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
  P.leave = function () { this._out = true; this._setHov(-1); if (!this.ses) this._tipSync(); };
  // тултип — общий элемент у курсора (Graph.CursorTip, overlay.js): тот же вид, что у подсказки линии (Д-23)
  P._ct = function () { return this.tip || (this.tip = new Graph.CursorTip(this.e)); };
  P._tip = function (txt) {
    const t = this._ct();
    if (txt == null) { t.hide(); return; }
    t.show(txt, this.o.tipMax);
    this._tipPlace();
  };
  P._tipPlace = function () {
    const S = this.ses, px = S ? S.sx : this._px, py = S ? S.sy : this._py;
    this._ct().place(px, py, this.o.tipGap, this.group.tools);
  };
  P._world = function (sx, sy) { const c = this.e.camera, w = this._w || (this._w = [0, 0]); w[0] = c.x + sx / c.scale; w[1] = c.y + sy / c.scale; return w; };
  D._roomAt = P._roomAt = function (w) {
    const u = this.e.universe, d = this.e.dom, r = this._rr || (this._rr = new Float64Array(4)); let best = -1, ba = Infinity;
    for (const [i, el] of d.roomEls) {
      if (el.style.display === 'none' || !(u.flags[i] & 1) || !d.bodyWorldRect(u, i, r)) continue;
      if (w[0] >= r[0] && w[0] <= r[2] && w[1] >= r[1] && w[1] <= r[3]) { const a = (r[2] - r[0]) * (r[3] - r[1]); if (a < ba) { ba = a; best = i; } }
    }
    return best;
  };

  // ── ОБВОДКА (одно-два тела; запись только при смене) ──
  P._setHov = function (i) {
    const gen = this.e.universe.gen[i];
    if (this.hov === i && this.hovGen === gen) return;
    this.hov = i; this.hovGen = gen;
    this.group._rings();
  };
  D._rings = function () {
    // Несколько линий обновляют свои концы в одном кадре. Обход общих
    // обводок нужен один раз, после последнего изменения.
    if (this._inFrame) { this._ringDirty = true; return; }
    this._ringDirty = false;
    const u = this.e.universe;
    for (const r of this._ring.values()) r.px = 0;
    const mark = (i, gen, px) => {
      if (!(i >= 0 && (u.flags[i] & 1) && u.gen[i] === gen)) return;
      let r = this._ring.get(i);
      if (!r) { r = { px: 0 }; this._ring.set(i, r); }
      r.px = Math.max(r.px, px);
    };
    for (const tool of this.tools.values()) if (tool.on) {
      const s = tool.ses, px = tool.o.ringPx;
      if (s) { mark(s.from, s.gen, px); mark(s.tgt, s.tgtGen, px); }
      else mark(tool.hov, tool.hovGen, px);
    }
    for (const [i, r] of this._ring) if (!r.px || !this._ringEl(i, r)) {
      r.el?.remove(); this._ring.delete(i);
    }
  };

  D._ringEl = function (i, R) {
    const d = this.e.dom, u = this.e.universe, card = d.cards.get(i), bead = card ? null : d.beads.get(i);
    const host = card && card.style.display !== 'none' ? card : bead && bead.style.display !== 'none' ? bead.lastChild : null;
    if (!host) return false;
    const r = this.e.screenRectOf(i), lw = u.get_fact_size_w(i);
    if (!r || !(lw > 0)) return false;
    const k = lw / Math.max(1e-6, r.w);   // логических px на экранный (вид живёт в логических px чанка; раскладку не читаем)
    const t = R.px * k;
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
  D.camChanged = function () { if (this._ring.size) for (const [i, R] of this._ring) this._ringEl(i, R); };
  // вид тела пересоздан (смена LOD, пул) — обводку перевесить
  D.viewChanged = function (i) { if (this._ring.has(i)) this._rings(); };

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
