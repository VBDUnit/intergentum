// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · input.js — СЛОЙ ВВОДА: DOM-события → Director.down/move/up и камера. Про ноды не знает.

   ЧТО ЭТО. Единственное место, где живут DOM-события указателей,
   колеса и клавиш. Переводит их в: (а) вызовы Director'а с точкой В КООРДИНАТАХ ХОЛСТА (0,0 — левый
   верхний угол вьюпорта) и (б) пан/зум камеры. Pointer Events — единый API для мыши, тача и стилуса
   (e.pointerType), у стилуса боковая кнопка = buttons & 2, как ПКМ.

   Аналогии для читателя из WPF (автор): addEventListener(..., {capture:true}) = Preview-событие
   (туннель: холст видит down раньше содержимого ноды); setPointerCapture = Mouse.Capture;
   pointercancel = браузер отнял жест (системный скролл и т.п.) — отмена без щелчка.

   КЛАССИФИКАЦИЯ DOWN (Р17, Р20):
     клик по HUD                        → не наш
     средняя кнопка ИЛИ зажат пробел    → ПАН (за что угодно)
     два свободных касания одной поверхности → щипок. Остальные контакты независимы.
     иначе director.down(p):
       'gesture'  → захват указателя (move/up идут на холст даже за окном)
       'content'  → без захвата: содержимое ноды получает свои события (выделение текста)
       'click'    → бусина: ждём up, ничего не двигаем
       'none'     → ПАН

   СТРАХОВКИ ЗАВЕРШЕНИЯ (up не потерять — иначе instant висит): pointerup на window (туннель),
   pointercancel, lostpointercapture, window.blur, pointermove с buttons===0 при живой сессии.

   ДРОССЕЛЬ — в Director.move (Р18); здесь каждое событие → engine.wakeUpDude() (дроссель кадра).  */
(function () {
  const Graph = window.Intergentum.graph;
  if (Graph.__loaded_input) { console.warn('[Intergentum] модуль input: повторное исполнение подавлено (П-1)'); return; }
  Graph.__loaded_input = 1;
  // конфиг — у экземпляра (this.cfg = engine.cfg), модульного нет (06.10.2026, движок-компонент)

  function Input(engine, host) {
    this.e = engine; this.host = host; this.cfg = engine.cfg;
    this.camera = engine.camera; this.director = engine.director;
    this.pointers = new Map();          // pointerId → {sx, sy, buttons, type, role: 'gesture'|'content'|'click'|'pan'|'cam'}
    this.space = false;
    this.states = new Map();         // наведение и история живут дольше одного нажатия
    this._cameraOwner = null;       // контакт, пара пальцев или серия колеса
    this._domPointer = null;         // адрес штатного курсора и пробела
    this._lastCursor = null;
    // ЗАЩИТА ОТ СЛУЧАЙНОГО РЕСАЙЗА (решение автора 05.10.2026): жест над нодой начинается только если курсор перед down
    // двигался медленно (прицеливание). Размашистый пан, случайно ухвативший край ноды, остаётся паном. Кольцевой буфер
    // последних hover-позиций (экранные px + timeStamp); скорость — средняя за окно CFG.gestureApproachWindowMs (не секунда: человек
    // быстро подводит и потом прицеливается — считаем только прицеливание). Тач истории hover не имеет — критерий не применяется.
    this._trailMax = 16;
    this._wheelUntil = new WeakMap();   // один канал DOM и по каналу на различимый указатель
    this.stats = { down: 0, up: 0, cancel: 0, blur: 0, потерянныхUp: 0, пан: 0, камерныхЖестов: 0 };
    engine.universe.stats.input = this.stats;   // прибор — у мира, не у страницы
    this._subs = [];                  // все подписки экземпляра: dispose() снимает их разом
    this._over = false;               // указатель над хостом — клавиатура адресована этому движку
    this._bind();
  }

  Input.prototype._owner = function (e) {
    const id = e.pointerId;
    if (this.e.inputPort?.toolOwner) return this.e.inputPort.toolOwner(id, e);
    return typeof id === 'object' ? id : null;
  };
  Input.prototype._pt = function (e) {
    const r = this.e._hostRect || this.host.getBoundingClientRect();
    return { sx: e.clientX - r.left, sy: e.clientY - r.top, buttons: e.buttons, timeStamp: e.timeStamp, type: e.pointerType, id: e.pointerId, owner: this._owner(e) };
  };
  Input.prototype._contextMenu = function (e) {
    const E = this.e;
    if (E.draw?.get(this._owner(e))?.ses) return;
    const R = this.states.get(e.pointerId ?? this._domPointer)?.rightDrag; if (R && R.moved && performance.now() - R.t < 600) return;
    const p = this._pt(e), u = E.universe, CL = Graph.Universe.CLS;
    const pk = Graph.ResizeHit && Graph.ResizeHit.pick(u, this.camera, p.sx, p.sy);
    const extra = { event: e, clientX: e.clientX, clientY: e.clientY };
    if (pk && u.cls[pk.body] !== CL.ROOM) { E._emitBody('onNodeContextMenu', pk.body, p, extra); return; }
    const f = E.onBackgroundContextMenu; if (typeof f !== 'function') return;
    const w = this.camera.screenToWorld(p.sx, p.sy, { x: 0, y: 0 }), room = pk ? pk.body : (E.draw && E.draw._roomAt ? E.draw._roomAt([w.x, w.y]) : -1);
    try { f({ x: w.x, y: w.y, sx: p.sx, sy: p.sy, room: room >= 0 ? E.nodeIdOf(room) : null, roomActivityId: room >= 0 ? E._actOf(room) : null, event: e, clientX: e.clientX, clientY: e.clientY }); }
    catch (err) { console.error('[Intergentum] onBackgroundContextMenu:', err); }
  };
  Input.prototype._isHud = function (t) { const d = this.e.dom; return d && d.debug && d.debug.contains(t); };

  // ПОДПИСКИ ЭКЗЕМПЛЯРА (06.10.2026, движок-компонент). Каждая регистрируется здесь, чтобы dispose() снял ВСЕ:
  // раньше слушатели на window жили вечно — после detach движка они продолжали ловить события страницы.
  Input.prototype._on = function (target, type, fn, opts) {
    target.addEventListener(type, fn, opts);
    this._subs.push([target, type, fn, opts]);
  };
  Input.prototype.dispose = function () {
    for (const [t, type, fn, opts] of this._subs) t.removeEventListener(type, fn, opts);
    this._subs.length = 0;
    if (this._surface) this._surface.close();
    else this._endAll('unmount');
    this._surface = null;
  };
  Input.prototype.cancel = function (why) {
    if (this._surface) this._surface.cancel(why);
    else this._endAll(why);
  };
  Input.prototype._valid = function (rec) {
    const S = rec && rec.session, u = this.e.universe;
    return !!rec && (!S || (S === this.director.grabs.get(rec.id) && (u.flags[S.i] & 1) && u.gen[S.i] === S.gen));
  };
  // Индекс может освободиться между событиями неподвижного указателя.
  Input.prototype.checkTargets = function () {
    if (!this.pointers.size) return;
    for (const [id, rec] of this.pointers) {
      if (this._valid(rec)) continue;
      if (this._surface) this._surface.cancelPointer(id, 'target');
      else this._up(rec.start, 'target');
    }
  };
  Input.prototype._capture = function (id) {
    if (typeof id !== 'number') return;
    const el = this._curEl();
    try { el.setPointerCapture(id); this.pointers.get(id).capture = el; } catch (_) {}
  };
  // Пробел для панорамирования получает экземпляр, над которым указатель или внутри которого фокус.
  Input.prototype._keysMine = function (e) {
    const a = document.activeElement;
    const t = e.target;
    return this._over || (a && a !== document.body && this.host.contains(a)) || (t instanceof Node && this.host.contains(t));
  };

  Input.prototype._bind = function () {
    const CFG = this.cfg;
    const host = this.host, self = this;
    host.style.touchAction = 'none';
    // ПРАВЫЙ ЩЕЛЧОК (Д-25): браузерное меню гасится всегда (кроме HUD). Содержимое ноды решает само: его обработчик
    // contextmenu, вызвавший preventDefault, «взял» событие — движок молчит (как колесо у содержимого). Иначе — тело под
    // курсором (нода / узелок) → onNodeContextMenu; мимо тел (поле, комната) → onBackgroundContextMenu. Не во время
    // протяжки стрелки и не после перетаскивания правой кнопкой (увод > 4 px — это перенос / пан, не щелчок).
    this._on(host, 'contextmenu', (e) => {
      if (self._isHud(e.target)) return;
      const taken = e.defaultPrevented;
      e.preventDefault?.();
      if (taken) return;
      self._contextMenu(e);
    });
    // DOM оставляет выбор фазы и доверенное событие браузеру. Порт принимает те же
    // операции для других источников. В самостоятельном графе посредник не нужен.
    const ops = {
      pointerenter(e) { if (typeof e.pointerId === 'number') { self._over = true; self._domPointer = e.pointerId; } },
      pointerleave(e) { self._leave(e.pointerId); },
      key(e) {
        if (e.code !== 'Space' || !['keydown', 'keyup'].includes(e.type)) return false;
        const rec = self.pointers.get(e.pointerId);
        if (rec && ['content', 'claim'].includes(rec.role)) return false;
        self._keyboardSpace(e, e.type === 'keydown');
        return true;
      },
      cursor: key => self.states.get(key)?.cursor,
      focusTarget: e => self.pointers.get(e.pointerId)?.activation ? host : e.target,
      keepFocusOnEscape: id => !!self.pointers.get(id)?.activation,
      guardFocus(target) {
        // Адрес вложенного контрола теряет силу вместе с поколением карточки,
        // даже если DOM-узел ещё подключён и уже возвращён в горячий пул.
        const i = self._slotBody(target), u = self.e.universe;
        if (i < 0) return null;
        const gen = u.gen[i];
        return () => (u.flags[i] & 1) && u.gen[i] === gen && self._slotBody(target) === i;
      },
      focusWithin(id, target) { self._setFocusBody(self._slotBody(target), id); },
      cancelKey(e) { if (e.code === 'Space') self._keyboardSpace(e, false); },
      unbind(id) { self._space(id, false); },
      pointerdown(e) {
        self._down(e);
        const rec = self.pointers.get(e.pointerId);
        if (!rec) return false;
        if (!['content', 'claim', 'click'].includes(rec.role) && self._slotBody(e.target) >= 0) e.stopPropagation?.();
        rec.start = e;
        if (['gesture', 'content', 'click'].includes(rec.role)) rec.session = self.director.grabs.get(e.pointerId);
        return { bindTarget: rec.role === 'content' || rec.role === 'claim',
          captureMoves: rec.role === 'gesture' || rec.role === 'pan' || rec.role === 'cam' };
      },
      pointermove(e) { self._move(e); },
      pointerup(e) { self._up(e, 'up'); },
      pointercancel(e, why) { self._up(e, why || 'cancel'); },
      captured(e) {
        const rec = self.pointers.get(e.pointerId);
        return rec && rec.capture === e.target;
      },
      lostpointercapture(e) { if (ops.captured(e)) self._up(e, 'lost'); },
      valid(id) { return self._valid(self.pointers.get(id)); },
      reset(why) { self._endAll(why); },
      wheelCapture(e, key) { return self._wheel(e, key); },
      intercept(e) {
        if (e.type !== 'pointerdown' && e.type !== 'pointermove') return false;
        if (self._slotBody(e.target) < 0) return false;
        if (self.e.draw?.get(self._owner(e)) || e.button === 1 || self.states.get(e.pointerId)?.space) return true;
        const p = self._pt(e), pick = self.director?.pick(p);
        if (!pick || pick.hit.zone === 'center') return false;
        if (self.e.universe.get_target_morph(pick.body) < 0.5) return true;
        if (e.type === 'pointerdown') return e.button !== 0 || !self._claimDown(pick, p, e);
        return !self._edgeClaim(pick.body, pick.hit.zone, p, e, 'hover');
      },
    };
    this._surface = this.e.inputPort?.register(host, ops);
    const deliver = this._surface ? this._surface.native : e => ops[e.type](e);
    this._on(host, 'pointerenter', deliver);
    this._on(host, 'pointerleave', deliver);
    this._on(host, 'pointerdown', deliver, { capture: true });
    this._on(host, 'pointermove', deliver, { capture: true });
    // Отпускание вне холста закрывает и нажатие в содержимом без DOM-захвата.
    this._on(window, 'pointerup', deliver, { capture: true });
    this._on(host, 'mousedown', (e) => { if (e.button === 1) e.preventDefault?.(); });
    this._on(window, 'pointercancel', deliver, { capture: true });
    this._on(host, 'lostpointercapture', deliver);
    if (!this._surface) {
      this._on(window, 'blur', () => self._endAll('blur'));
      const doc = host.ownerDocument;
      if (doc) this._on(doc, 'visibilitychange', () => { if (doc.hidden) self._endAll('hidden'); });
    }

    // ДВОЙНОЙ КЛИК (06.10.2026, решение автора): по ноде (любая её часть) или по шапке комнаты — перелёт камеры к ней
    // (engine.flyTo, те же правила: вписывание, минимум для мелких, отдаление в середине). Сначала ноды (они поверх),
    // потом шапки комнат — от самой вложенной к корневой. Пустое место — ничего.
    this._on(host, 'dblclick', (e) => {
      if (self._isHud(e.target) || !self.e.flyTo) return;
      const p = self._pt(e), u = self.e.universe, cam = self.camera, M = Graph.math, CLSR = Graph.Universe.CLS.ROOM;
      const pk = Graph.ResizeHit && Graph.ResizeHit.pick(u, cam, p.sx, p.sy);
      // наружу — onNodeDblClick (вкладка управления и т.п.); вернул false — перелёт по умолчанию отменён
      if (pk) {
        const click = self._domClick;
        if (click?.pair && click.body === pk.body && click.gen === u.gen[pk.body]) {
          e.preventDefault();
          self._doubleClick(pk.body, p);
        }
        return;
      }
      const w = cam.screenToWorld(p.sx, p.sy, { x: 0, y: 0 });
      let best = -1, bestDepth = -1;
      for (let r = 0; r < u.count; r++) {
        if (!(u.flags[r] & 1) || u.cls[r] !== CLSR) continue;
        const m = M.getRoomMatrix(u, r, { sx: 1, tx: 0, ty: 0 });
        const x0 = m.sx * u.get_fact_frame_lx(r) + m.tx, y0 = m.sx * u.get_fact_frame_ly(r) + m.ty;
        const fw = u.get_fact_frame_w(r) * m.sx, hh = (+CFG.roomHeaderPx || 16) * m.sx;
        if (w.x < x0 || w.x > x0 + fw || w.y < y0 || w.y > y0 + hh) continue;
        let d = 0, q = u.roomIdx[r]; while (q >= 0 && d < 32) { d++; q = u.roomIdx[q]; }
        if (d > bestDepth) { bestDepth = d; best = r; }
      }
      if (best >= 0) { self._userCam('fly', 'mouse'); self.e.flyTo([best]); e.preventDefault?.(); }
    });

    // СОДЕРЖИМОЕ НОД (контракт §7ж): фокус ввода внутри слота → нода фокусная: приоритетная, не стравливается, всегда в DOM.
    // Снимается, только когда пользователь нажал на холсте ВНЕ этого слота (или фокус ушёл в слот другой ноды). Уход фокуса
    // в body (контекстное меню, тултип либы живут там) фокусную НЕ снимает — по контракту это не уход из ноды.
    this._on(host, 'focusin', (e) => { const i = self._slotBody(e.target); if (i >= 0) self._setFocusBody(i); });
    // Решение до прокрутки: достижение края этим событием не должно
    // превращать тот же шаг колеса ещё и в зум.
    this._on(host, 'wheel', e => {
      this.e.onGraphInput?.(e);
      const taken = this._surface ? this._surface.native(e) : this._wheel(e);
      if (taken) e.stopPropagation?.();
    }, { capture: true, passive: false });

    this._on(window, 'keydown', (e) => {
      if (e.defaultPrevented || e.code !== 'Space' || !self._keysMine(e) || self._typing(e.target)) return;
      // фокус внутри слота ноды — клавиши принадлежат контролу, движок их не трогает вообще (контракт §7ж)
      const ae = document.activeElement;
      if (ae && ae.closest && self.host.contains(ae) && ae.closest('[data-intergentum-slot]')) return;
      if (!self.space) { self.space = true; self._spaceId = self._domPointer; self._space(self._spaceId, true); }
      e.preventDefault?.();
    });
    this._on(window, 'keyup', (e) => { if (e.code === 'Space' && self.space) { self.space = false; self._space(self._spaceId, false); self._spaceId = null; } });
  };
  Input.prototype._doubleClick = function (body, p) {
    if (this.e._emitBody('onNodeDblClick', body, p) !== false) {
      this._userCam('fly', p.type || 'mouse');
      this.e.flyTo([body]);
    }
  };
  // тело ноды, в слоте которой лежит элемент (или -1). Карточка — родитель слота, её тело — el._body.
  Input.prototype._slotBody = function (t) {
    const s = t && t.closest ? t.closest('[data-intergentum-slot]') : null;
    if (!s || !this.host.contains(s)) return -1;
    const card = s.parentNode, d = this.e.dom;
    return (card && card._body !== undefined && d.cards.get(card._body) === card) ? card._body : -1;
  };
  Input.prototype._wheel = function (e, key = this) {
    if (this._isHud(e.target)) return false;
    if (typeof e.pointerId === 'object') this.e.onGraphInput?.(e);
    // КОЛЕСО НАД СОДЕРЖИМЫМ — ПРАВИЛО ВСТРАИВАЮЩЕГО (решение автора): engine.wheelPolicy(ctx) → 'content' | 'camera'.
    // 'content' — событие остаётся содержимому (родная прокрутка), камера не трогается. Нет правила — камера, как было.
    // Пинч трекпада (ctrlKey) — всегда камера.
    if (!e.ctrlKey && !this.e.draw?.get(this._owner(e))) {
      const i = this._slotBody(e.target);
      if (i >= 0 && !this._wheelCameraLatched(i, e, key)) {
        let r = 'camera';
        if (typeof this.e.wheelPolicy === 'function') {
          try { r = this.e.wheelPolicy(this.e.dom.contentContext(i, e)); } catch (err) { console.error('[Intergentum] wheelPolicy:', err); }
        }
        // прокрутка содержимого — работа с нодой: она приоритетная (решение автора 06.10.2026), фокус ввода не нужен
        if (r === 'content') { this._touchPriority(i); return false; }
      }
    }
    // колесо ушло камере, пока правило «нода закрыла экран» держится — продлить (крутим дальше — зумим дальше)
    const now = e.timeStamp ?? performance.now();
    if (now < this._wheelUntil.get(key)) this._wheelUntil.set(key, now + (+this.cfg.wheelCameraLatchMs || 0));
    const p = this._pt(e);
    if (this._takeCamera(key, true)) this._wheelCamera(e, p.sx, p.sy);
    else e.preventDefault?.();
    return true;
  };
  // Когда нода закрыла холст, колесо позволяет отдалиться без Ctrl. Фиксация
  // продлевается только событиями той же серии, пока пользователь крутит колесо.
  Input.prototype._wheelCameraLatched = function (i, e, key = this) {
    const C = this.cfg, now = e.timeStamp ?? performance.now();
    let on = now < this._wheelUntil.get(key);
    if (!on && Graph.ResizeHit) {
      const s = Graph.ResizeHit.hitTest(this.e.universe, i, this.camera, -1e9, -1e9).screen;
      const m = +C.wheelCoverMarginPx || 0, vw = this.camera.vw, vh = this.camera.vh;
      if (s) on = s.cx - s.w / 2 <= m && s.cy - s.h / 2 <= m && s.cx + s.w / 2 >= vw - m && s.cy + s.h / 2 >= vh - m;
    }
    if (on) { this._wheelUntil.set(key, now + (+C.wheelCameraLatchMs || 0)); this.stats.колесоКамерой = (this.stats.колесоКамерой | 0) + 1; }
    return on;
  };
  // приоритет без фокуса ввода: последняя тронутая нода (та же дверь, что у Director.down)
  Input.prototype._touchPriority = function (i, reason = 'wheel') {
    const u = this.e.universe;
    if (u.get_priority_body && u.get_priority_body() === i) return;
    u._assignPriority(i, reason);
    u.set_relax_request(i, 0);
    this.e.wakeUpDude();
  };
  // Меняем только вид указателя. Отключение pointer-events у всего
  // слота закрыло бы тумб и поля для всех остальных указателей.
  Input.prototype._edgeSlot = function (i, cursor) {
    const next = i >= 0 ? this.e.dom.cards.get(i)?._slot : null;
    const prev = this._edgeSlotNode;
    if (prev && prev !== next) {
      prev.removeAttribute('data-eng-edge');
      prev.style.removeProperty('--eng-edge-cursor');
    }
    if (next && (next !== prev || cursor !== this._edgeCursor)) {
      next.setAttribute('data-eng-edge', '');
      next.style.setProperty('--eng-edge-cursor', cursor);
    }
    this._edgeSlotNode = next;
    this._edgeCursor = cursor;
  };
  // Д-27 · КРОМКА: РЕСАЙЗ ИЛИ СОДЕРЖИМОЕ (13.10.2026). Точка в зоне ресайза ноды — спросить, не «взяло» ли её содержимое
  // (тумб полосы прокрутки и т.п.). Порядок: engine.edgePolicy(ctx) → 'content' | 'resize'; нет — control.claimsPoint(info);
  // нет и его — ресайз, как было. Ответ не кешируется: спрашивается на каждое наведение над кромкой (не чаще pointermove) и
  // на каждое нажатие. Ошибка обработчика — ресайз (лог).
  Input.prototype._edgeClaim = function (i, zone, p, e, phase) {
    const E = this.e, rec = E.dom._mounted && E.dom._mounted.get(i), control = rec ? rec.control : null;
    const pol = E.edgePolicy, cm = control && typeof control.claimsPoint === 'function';
    if (typeof pol !== 'function' && !cm) return false;
    const info = { clientX: e ? e.clientX : null, clientY: e ? e.clientY : null, sx: p.sx, sy: p.sy, edge: zone, pointerType: e && e.pointerType || 'mouse', phase };
    try {
      if (typeof pol === 'function') { info.nodeId = E.nodeIdOf(i); info.i = i; info.activityId = E._actOf(i); info.control = control; return pol(info) === 'content'; }
      return !!control.claimsPoint(info);
    } catch (err) { console.error('[Intergentum] ' + (typeof pol === 'function' ? 'edgePolicy' : 'claimsPoint') + ':', err); return false; }
  };
  Input.prototype._claimDown = function (pick, p, e) {
    if (!this._edgeClaim(pick.body, pick.hit.zone, p, e, 'down')) return false;
    this._touchPriority(pick.body, 'pointer');
    this.stats.краюСодержимого = (this.stats.краюСодержимого | 0) + 1;
    return true;
  };
  Input.prototype._setFocusBody = function (i, key = null) {
    const u = this.e.universe, bodies = this.director?.focusBodies;
    if (!bodies) return;
    if (i < 0) {
      if (!bodies.delete(key)) return;
    } else {
      const gen = u.gen[i], old = bodies.get(key);
      if (old?.i === i && old.gen === gen) return;
      bodies.set(key, { i, gen });
      u._assignPriority(i, 'pointer');
      u.set_relax_request(i, 0);
    }
    this.e.wakeUpDude();
  };
  // КОЛЕСО → КАМЕРА в точке холста (sx, sy). Зовут колесо над холстом и сессия перетаскивания (drag-targets.js, Д-34).
  Input.prototype._wheelCamera = function (e, sx, sy) {
    const CFG = this.cfg;
    e.preventDefault?.();
    if (e.ctrlKey) this.camera.zoomAt(Math.pow(CFG.pinchStep, -e.deltaY), sx, sy);      // pinch трекпада
    else if (e.deltaX !== 0) this.camera.pan(-e.deltaX, -e.deltaY);                     // двухпальцевый свайп
    else this.camera.zoomAt(Math.pow(CFG.zoomStep, -e.deltaY), sx, sy);                 // колесо
    this._cameraChanged();
    this._userCam(e.ctrlKey ? 'pinch' : (e.deltaX !== 0 ? 'pan' : 'wheel'), 'mouse');
    this.e.wakeUpDude();
  };
  Input.prototype._typing = function (t) { return t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable); };

  Input.prototype._state = function (id) {
    let q = this.states.get(id);
    if (!q) { q = { trail: [], hover: -1, edge: -1, cursor: 'grab' }; this.states.set(id, q); }
    return q;
  };
  Input.prototype._leave = function (id) {
    const q = this.states.get(id);
    if (q) { q.out = true; q.point = null; this._publish(id, -1, -1, 'grab'); }
    this.e.overlay?.hover(null, null, id);
    const owner = q?.owner ?? (typeof id === 'object' ? id : null);
    this.e.draw?.get(owner)?.leave();
    if (this.e._elPicks?.has(owner)) this.e._elPickHover(-1, null, owner);
    if (!this.pointers.has(id) && !q?.space) this.states.delete(id);
    if (id !== this._domPointer) return;
    this._over = false;
    this._edgeSlot(-1);
  };
  Input.prototype._keyboardSpace = function (e, down) {
    const q = this.states.get(e.pointerId) || (down && this._state(e.pointerId));
    if (!q) return;
    if (down) (q.keyboards ??= new Set()).add(e.keyboard);
    else q.keyboards?.delete(e.keyboard);
    this._space(e.pointerId, !!q.keyboards?.size);
  };
  Input.prototype._space = function (id, on) {
    if (id == null) return;
    const q = this.states.get(id) || (on && this._state(id));
    if (!q || !!q.space === on) return;
    q.space = on;
    const rec = this.pointers.get(id);
    if (rec && rec.role === 'gesture' && !rec.pinch) {
      if (on) this.director.move(rec.point, { paused: true });
      else this.director.rebaseGrab(rec.point);
    }
    if (!on && rec && rec.role !== 'pan' && !rec.mid) this._releaseCamera(rec);
    this._cursor(id);
    if (!on && q.out && !rec) this.states.delete(id);
  };
  Input.prototype.cameraBusy = function () {
    if (this._wheelEnd && performance.now() >= this._wheelEnd) {
      this._wheelEnd = 0;
      this._cameraOwner = null;
    }
    return this._cameraOwner !== null;
  };
  Input.prototype._takeCamera = function (key, wheel) {
    if (this.cameraBusy() && this._cameraOwner !== key) return false;
    this._cameraOwner = key;
    this._wheelEnd = wheel ? performance.now() + (+this.cfg.cameraUserGapMs || 300) : 0;
    return true;
  };
  Input.prototype._releaseCamera = function (key) {
    if (this._cameraOwner !== key) return;
    this.e._camGestureEnd(this._wheelEnd ? null : key);
    this._cameraOwner = null; this._wheelEnd = 0;
  };
  Input.prototype._pan = function (rec, dx, dy) {
    if ((!dx && !dy) || !this._takeCamera(rec)) return;
    this.camera.pan(dx, dy); this._cameraChanged(); this._userCam('pan', rec.type, rec);
  };
  // Щипок принадлежит только двум совместимым контактам. Третий не меняет центроид.
  Input.prototype._joinPinch = function (rec) {
    if (rec.type !== 'touch') return false;
    for (const other of this.pointers.values()) {
      if (other === rec || other.type !== 'touch' || other.id.source !== rec.id.source ||
          other.id.device !== rec.id.device || other.pinch ||
          !['pan', 'gesture', 'draw'].includes(other.role)) continue;
      const pair = { a: other, b: rec };
      if (this._cameraOwner === other) this._releaseCamera(other);
      other.multiTouch = rec.multiTouch = true;
      rec.role = 'cam'; rec.t0 = performance.now();
      rec.pinch = other.pinch = pair;
      if (other.role === 'gesture') this.director.move(other.point, { paused: true });
      this.stats.камерныхЖестов++;
      this._capture(rec.id);
      return true;
    }
    return false;
  };
  Input.prototype._down = function (e) {
    const CFG = this.cfg;
    if (this._isHud(e.target)) return;
    this.e.onGraphInput?.(e);
    const id = e.pointerId, p = this._pt(e), q = this._state(id);
    q.out = false; q.point = null; q.owner = p.owner;
    if (typeof id === 'number') {
      this._domPointer = id;
      if (this.space && this._spaceId == null) { this._spaceId = id; q.space = true; }
    }
    const rec = { id, point: p, sx: p.sx, sy: p.sy, x0: p.sx, y0: p.sy, btn: e.button,
      buttons: e.buttons, type: e.pointerType, role: null, state: q };
    this.pointers.set(id, rec);
    this.stats.down++;
    const DR = this.e.draw?.get(p.owner);
    rec.activation = DR?.activation;
    if (DR && this._slotBody(e.target) >= 0) {
      e.preventDefault?.(); e.stopPropagation?.();
    }
    this.e.wakeUpDude();
    if (this.e.overlay && e.button === 0 && !q.space) {
      const hit = this.e.overlay.hitTest(p.sx, p.sy, false, p.owner);
      if (hit) {
        e.preventDefault?.(); e.stopPropagation?.();
        rec.role = 'overlay'; rec.hit = hit;
        this._capture(e.pointerId);
        this.stats.оверлей = (this.stats.оверлей | 0) + 1;
        return;
      }
    }
    // ЛИНИЯ К РОДИТЕЛЮ (Д-32): ловля включена хозяином — нажатие на линию поглощается как на кликабельный оверлей
    if (this.e._elPicks?.has(p.owner) && e.button === 0 && !q.space) {
      const bi = this.e._elPickAt(p);
      if (bi >= 0) {
        e.preventDefault?.(); e.stopPropagation?.();
        const u = this.e.universe, parent = u.parentIdx[bi];
        rec.role = 'overlay'; rec.hit = { el: bi, g: u.gen[bi], parent, parentGen: u.gen[parent] };
        this._capture(e.pointerId);
        return;
      }
    }
    // нажатие в слот — работа с нодой (фокусная = она); нажатие на холсте вне слотов — фокусной больше нет
    // Фокус дополнительных указателей приходит через порт, в том числе из вложенных контролов.
    if (!DR && typeof id === 'number') this._setFocusBody(this._slotBody(e.target));
    if (e.button === 1 || q.space) { this._startPan(e, rec); return; }
    const fast = e.pointerType !== 'touch' && this._approachSpeed(e.timeStamp, id) > (CFG.gestureMaxApproachSpeedPx || Infinity);
    // РЕЖИМ РИСОВАНИЯ СТРЕЛОК (draw-links.js): нажатие на допустимый источник — протяжка (роль 'draw'); мимо — пан.
    // Нода не переносится и не ресайзится, содержимое не получает нажатие этого указателя.
    if (DR) {
      if (this._joinPinch(rec)) return;
      if (DR.ses) { rec.role = 'busy'; this._cursor(id); return; }
      if (e.button === 0 && DR.down(e.pointerId, p.sx, p.sy, e)) {
        e.preventDefault?.(); e.stopPropagation?.();
        rec.role = 'draw'; rec.tool = DR; rec.attempt = DR.ses;
        this._capture(e.pointerId);
        this._cursor(id);
        return;
      }
      this._startPan(e, rec); return;
    }
    // Д-27: нажатие в зону ресайза, которую взяло содержимое — жест содержимого: ни ресайза, ни переноса, ни пана, без
    // захвата и без preventDefault (у тумба свой захват); до отпускания движок в этот указатель не вмешивается
    const pick = this.director?.pick(p);
    if (pick && e.button === 0 && pick.hit.zone !== 'center' &&
        this.e.universe.get_target_morph(pick.body) >= 0.5 && this._claimDown(pick, p, e)) {
      rec.role = 'claim';
      return;
    }
    if ((!pick || pick.hit.zone !== 'center') && this._joinPinch(rec)) return;
    const r = this.director && pick ? this.director.down(p, { noGesture: fast, pick }) : 'none';
    if (fast) this.stats.быстрыхDown = (this.stats.быстрыхDown | 0) + 1;
    rec.role = r;
    if (r === 'busy') { e.preventDefault?.(); this._cursor(id); return; }
    // жест рамки: родное поведение под курсором (выделение текста, захват полосы прокрутки поля) — не начинать
    if (r === 'gesture') { e.preventDefault?.(); this._capture(e.pointerId); this._cursor(id); }
    else if (r === 'none') this._startPan(e, rec);
    // 'content' и 'click' — без захвата, содержимое получает событие дальше
  };
  Input.prototype._startPan = function (e, rec) {
    rec.role = 'pan'; this.stats.пан++;
    this._capture(e.pointerId);
    this._cursor(rec.id);
  };
  Input.prototype._move = function (e) {
    const p = this._pt(e), id = p.id, rec = this.pointers.get(id);
    if (typeof id === 'number') this._domPointer = id;
    if (!rec) {
      if (p.type === 'touch') return;
      const q = this._state(id); q.event = e; q.out = false;
      this._trailPush(p, e.timeStamp); this._hover(p, e.timeStamp); return;
    }
    if (!this._valid(rec)) { this._up(e, 'target'); return; }
    if (!e.buttons) { this.stats.потерянныхUp++; this._up(e, 'buttons0'); return; }
    this.e.wakeUpDude();
    const dx = p.sx - rec.sx, dy = p.sy - rec.sy;
    if (Math.hypot(p.sx - rec.x0, p.sy - rec.y0) > 4) rec.moved = true;
    rec.sx = p.sx; rec.sy = p.sy; rec.buttons = e.buttons; rec.point = p;
    if (rec.pinch) { this._camGesture(rec.pinch); return; }
    if (rec.role === 'overlay' && rec.moved) {
      rec.role = 'pan'; this.stats.пан++; this._cursor(id);
      this._pan(rec, p.sx - rec.x0, p.sy - rec.y0); return;
    }
    if (rec.role === 'pan') { this._pan(rec, dx, dy); return; }
    if (rec.role === 'draw') {
      if (!rec.attempt || rec.tool.ses !== rec.attempt) return;
      rec.tool.pointer(p.sx, p.sy);
      const mid = rec.type === 'mouse' && !!(e.buttons & 4);
      if (mid !== !!rec.mid) { rec.mid = mid; this._cursor(id); }
      if (rec.state.space || mid) this._pan(rec, dx, dy);
      else this._releaseCamera(rec);
      rec.tool.move(p.sx, p.sy);
    }
    if (rec.role === 'gesture') {
      if (rec.state.space) this._pan(rec, dx, dy);
      this.director.move(p, { paused: rec.state.space });
    }
  };
  Input.prototype._camGesture = function (pair) {
    const { a, b, prev } = pair;
    const cx = (a.sx + b.sx) / 2, cy = (a.sy + b.sy) / 2;
    const dist = Math.hypot(a.sx - b.sx, a.sy - b.sy) / 2;
    // Отказавшийся от камеры жест тоже обновляет точку отсчёта.
    pair.prev = { cx, cy, dist };
    if (!prev || !this._takeCamera(pair)) return;
    this.camera.pan(cx - prev.cx, cy - prev.cy);
    if (prev.dist > 1 && dist > 1) this.camera.zoomAt(dist / prev.dist, cx, cy);
    this._cameraChanged(); this._userCam('pinch', 'touch', pair);
  };
  Input.prototype._userCam = function (kind, pointerType, key) { this.e._camGesture(kind, pointerType || null, key || null); };
  Input.prototype._cameraChanged = function () { if (this.e.cancelFly) this.e.cancelFly(); if (this.director) this.director.cameraChanged(); };

  // ── UP ──
  Input.prototype._up = function (e, why) {
    const id = e.pointerId;
    const rec = this.pointers.get(id);
    if (!rec) return;
    if (!this._valid(rec)) why = 'target';
    this.stats[why === 'up' ? 'up' : 'cancel']++;
    this.pointers.delete(id);
    try { rec.capture?.releasePointerCapture(id); } catch (_) {}
    this.e.wakeUpDude();
    const p = this._pt(e), paired = rec.pinch;
    if (why === 'up' && rec.role === 'pan' && !paired) this._pan(rec, p.sx - rec.sx, p.sy - rec.sy);
    this._releaseCamera(rec);
    if (paired) {
      this._releaseCamera(paired);
      const other = paired.a === rec ? paired.b : paired.a;
      other.pinch = null;
      if (other.role === 'cam') other.role = 'pan';
      if (other.role === 'gesture' && !other.state.space) this.director.rebaseGrab(other.point);
      if (why === 'up' && other.role === 'draw' && !rec.moved && this.e.overlay &&
          performance.now() - rec.t0 < 350 && Math.hypot(p.sx - rec.x0, p.sy - rec.y0) <= 4) {
        const hit = this.e.overlay.hitTest(rec.x0, rec.y0, false, p.owner);
        if (hit) this.e.overlay.click(hit, p);
      }
    }
    if (rec.btn === 2) rec.state.rightDrag = { moved: why !== 'up' || rec.moved || Math.hypot(p.sx - rec.x0, p.sy - rec.y0) > 4, t: performance.now() };
    const tap = why === 'up' && !rec.multiTouch && !rec.moved && e.button === 0 &&
      Math.hypot(p.sx - rec.x0, p.sy - rec.y0) <= 4;
    if (rec.role === 'overlay' && tap && rec.activation === this.e.draw?.get(p.owner)?.activation) {
      const bi = rec.hit.el;
      if (bi != null) {
        const u = this.e.universe, hit = rec.hit;
        if (u.gen[bi] === hit.g && u.parentIdx[bi] === hit.parent && u.gen[hit.parent] === hit.parentGen &&
            this.e._elPicks?.has(p.owner) && this.e._elPickAt(p) === bi) this.e._elPickClick(bi, p);
      } else if (this.e.overlay?.isLive(rec.hit.h) && this.e.overlay.hitTest(p.sx, p.sy, false, p.owner)?.h === rec.hit.h) {
        this.e.overlay.click(rec.hit, p);
      }
    }
    if (rec.role === 'draw' && rec.attempt && rec.tool.ses === rec.attempt) {
      if (why === 'up') rec.tool.up(p.sx, p.sy, e);
      else rec.tool.cancelDraw(why);
    }
    let clickBody = -1;
    if (tap && rec.role === 'click' && rec.btn === 0 && Graph.ResizeHit) {
      const pk = Graph.ResizeHit.pick(this.e.universe, this.camera, p.sx, p.sy), S = rec.session;
      if (pk && S && S.i === pk.body) clickBody = pk.body;
    }
    // Быстрый подход к краю отдаёт down пану ('pan') — клик без увода по ноде всё равно клик.
    if (tap && !rec.activation && rec.btn === 0 && !rec.state.space && Graph.ResizeHit &&
        (rec.role === 'gesture' || rec.role === 'content' || rec.role === 'pan')) {
      const pk = Graph.ResizeHit.pick(this.e.universe, this.camera, p.sx, p.sy), S = rec.session;
      if (pk && this.e.universe.get_target_morph(pk.body) >= 0.5) {
        const pk0 = rec.role === 'pan' ? Graph.ResizeHit.pick(this.e.universe, this.camera, rec.x0, rec.y0) : null;
        if (rec.role === 'pan' ? (pk0 && pk0.body === pk.body) : (S && S.i === pk.body)) clickBody = pk.body;
      }
    }
    // значок шапки (Д-12): клик по ноде, и нажатие, и отпускание — над значком; решается до director.up (тот может
    // начать перекладку — значок уедет из-под курсора)
    const iconClick = clickBody >= 0 && this.e.onNodeIconClick && this.e.dom.headerIconAt(clickBody, rec.x0, rec.y0, this.e._hostRect) && this.e.dom.headerIconAt(clickBody, p.sx, p.sy, this.e._hostRect);
    if (rec.session && this._valid(rec)) {
      const accept = why === 'up' && (rec.role !== 'click' || clickBody >= 0);
      this.director.up(accept ? p : null, { id, paused: rec.state.space || !!paired });
    }
    // Интервал двойного щелчка определяет источник. Две успешные пары down/up
    // обязаны принадлежать одному указателю и одному поколению тела.
    const native = typeof id === 'number';
    const previous = native ? this._domClick : this._clicks?.get(id);
    const gen = clickBody >= 0 ? this.e.universe.gen[clickBody] : -1;
    const click = clickBody >= 0 ? { body: clickBody, gen, id,
      pair: previous?.id === id && previous.body === clickBody && previous.gen === gen } : null;
    if (native) this._domClick = click;
    else (this._clicks || (this._clicks = new WeakMap())).set(id, click);
    if (click) this.e._emitBody('onNodeClick', clickBody, p, { pointerKey: native ? null : id });
    if (!native && rec.btn === 2 && e.button === 2 && !rec.state.rightDrag.moved && this.host.contains(e.target)) this._contextMenu(e);
    if (!native && click?.pair && e.detail === 2 && this.e.flyTo) this._doubleClick(clickBody, p);
    if (iconClick) this.e._emitBody('onNodeIconClick', clickBody, p, { x: p.sx, y: p.sy, event: e });
    if (why === 'up' && rec.type !== 'touch' && !rec.state.out) this._hover(p);
    else this._leave(id);
  };
  Input.prototype._endAll = function (why) {
    if (why === 'blur') this.stats.blur++;
    this.e.draw?.cancelAll(why);
    this.e.onInputReset?.(why);
    this.pointers.forEach((rec, id) => {
      this.e._camGestureEnd(rec);
      try { rec.capture?.releasePointerCapture(id); } catch (_) {}
    });
    if (this._cameraOwner) this._releaseCamera(this._cameraOwner);
    this.space = false; this._spaceId = null;
    if (why !== 'blur' && why !== 'hidden') this.director?.focusBodies.clear();
    for (const id of this.states.keys()) this._leave(id);
    this.states.clear(); this._wheelUntil = new WeakMap();
    this._clicks = null; this._domClick = null;
    this._edgeSlot(-1);
    this.director?._finish(why);
    this.pointers.clear();
    this._curEl().style.cursor = 'grab'; this._lastCursor = 'grab';
  };

  // ── СКОРОСТЬ ПОДХОДА ──
  Input.prototype._trailPush = function (p, ts) {
    const t = this._state(p.id).trail; t.push({ x: p.sx, y: p.sy, t: ts });
    if (t.length > this._trailMax) t.shift();
  };
  // средняя скорость (экранные px/с) по точкам внутри окна перед now; меньше двух точек — 0 (неизвестно = медленно)
  Input.prototype._approachSpeed = function (now, id) {
    const CFG = this.cfg;
    const win = CFG.gestureApproachWindowMs || 200, t = this.states.get(id)?.trail || [];
    let path = 0, t0 = -1, t1 = -1, prev = null;
    for (let k = 0; k < t.length; k++) {
      const q = t[k]; if (now - q.t > win) continue;
      if (prev) { path += Math.hypot(q.x - prev.x, q.y - prev.y); t1 = q.t; } else t0 = q.t;
      prev = q;
    }
    if (t1 < 0 || t1 <= t0) return 0;
    return path / ((t1 - t0) / 1000);
  };

  // ── КУРСОР ──
  Input.prototype._publish = function (id, body, edge, cursor) {
    const q = this._state(id), gen = this.e.universe.gen[body];
    const changed = q.hover !== body || q.gen !== gen || q.edge !== edge || q.cursor !== cursor;
    q.hover = body; q.gen = gen; q.edge = edge; q.cursor = cursor;
    this.e._setHover(id, body, q.point);
    if (changed) this.e.onPointerHover?.({ id, body, gen, edge, cursor });
  };
  Input.prototype.refreshHover = function () {
    for (const q of this.states.values()) if (q.point && !q.out) this._hover(q.point);
  };
  Input.prototype._hover = function (p, ts) {
    const CFG = this.cfg, id = p.id ?? this._domPointer;
    if (id == null || this.pointers.has(id)) return;
    const q = this._state(id), native = id === this._domPointer;
    q.point = p; q.owner = p.owner;
    const show = (body, edge, cursor) => {
      this._publish(id, body, edge, cursor);
      if (!native) return;
      this._edgeSlot(edge, cursor); this._cursor(id, cursor, body);
    };
    const draw = this.e.draw?.get(p.owner);
    if (draw) draw.pointer(p.sx, p.sy);
    let hov = -1, cur = 'grab', edge = -1;
    if (!q.space && this.e.overlay) {
      const hit = this.e.overlay.hitTest(p.sx, p.sy, true, p.owner);
      this.e.overlay.hover(hit, p, id);
      if (hit?.click) {
        if (draw) draw.hover(-1e9, -1e9);
        if (this.e._elPicks?.has(p.owner)) this.e._elPickHover(-1, p);
        const pk = Graph.ResizeHit?.pick(this.e.universe, this.camera, p.sx, p.sy);
        return show(-1, pk ? pk.body : -1, draw ? draw.cursorOverLink() : 'pointer');
      }
    }
    if (this.e._elPicks?.has(p.owner)) {
      const bi = q.space ? -1 : this.e._elPickAt(p);
      this.e._elPickHover(bi, p);
      if (bi >= 0) {
        if (draw) draw.hover(-1e9, -1e9);
        return show(-1, -1, 'pointer');
      }
    }
    if (draw) {
      if (!q.space) draw.hover(p.sx, p.sy);
      const pk = Graph.ResizeHit?.pick(this.e.universe, this.camera, p.sx, p.sy);
      return show(pk ? pk.body : -1, pk ? pk.body : -1, q.space ? 'grab' : draw.cursor());
    }
    if (q.space) cur = 'grab';
    else if (Graph.ResizeHit && this.e._hostRect) {
      const pk = this.director?.pick(p);
      if (pk) {
        hov = pk.body;
        const bead = this.e.universe.get_target_morph(pk.body) < 0.5;
        // быстро едем — курсор ресайза не обещаем (иначе «курсор обещал, а вышел пан»)
        const fast = ts != null && this._approachSpeed(ts, id) > (CFG.gestureMaxApproachSpeedPx || Infinity);
        cur = bead ? 'pointer' : (fast && pk.hit.zone !== 'center' ? 'grab' : pk.hit.cursor);
        // Д-27: кромку взяло содержимое — курсор и наведение его (слот не глушим, курсор ресайза не ставим)
        const claimed = !bead && !fast && pk.hit.zone !== 'center' && this._edgeClaim(pk.body, pk.hit.zone, p, q.event, 'hover');
        if (claimed) cur = 'default';
        // значок шапки — палец (Д-12), если хозяин слушает щелчок по нему; зоны ресайза у края — главнее
        if (!bead && !/resize$/.test(cur) && this.e.onNodeIconClick && this.e.dom.headerIconAt(pk.body, p.sx, p.sy, this.e._hostRect)) cur = 'pointer';
        if (!bead && !fast && !claimed && pk.hit.zone !== 'center') edge = pk.body;
      }
    }
    show(hov, edge, cur);
  };
  Input.prototype._cursor = function (id, cur, body) {
    const rec = this.pointers.get(id);
    if (cur == null) {
      if (this.states.get(id)?.space || rec?.mid || rec?.role === 'pan') cur = 'grabbing';
      else if (rec?.role === 'draw') cur = rec.tool.cursor();
      else if (rec?.role === 'busy') cur = 'not-allowed';
      else if (rec?.role === 'gesture') cur = Graph.ResizeHit.CURSOR?.[this.director.grabs.get(id)?.zone] || 'grabbing';
      else cur = 'grab';
      this._publish(id, -1, -1, cur);
    }
    if (id !== this._domPointer) return;
    if (this._lastCursor !== cur) { this._curEl().style.cursor = cur; this._lastCursor = cur; }
    this._cardCursor(body >= 0 && !rec ? body : -1, cur);
  };
  Input.prototype._cardCursor = function (i, cur) {
    const d = this.e.dom, card = i >= 0 && d ? d.cards.get(i) : null, prev = this._curCard;
    if (prev && prev !== card) { prev.style.cursor = ''; this._curCard = null; }
    if (card) { if (card.style.cursor !== cur) card.style.cursor = cur; this._curCard = card; }
  };
  // элемент курсора и захвата указателя — плоскость курсора рендера (DomBackend.cursorEl); её нет — корень, как было.
  // События с неё всплывают в host — слушатели ввода на host их получают (в том числе lostpointercapture).
  Input.prototype._curEl = function () { const d = this.e.dom, c = d && d.cursorEl; return c && c.parentNode === this.host ? c : this.host; };

  Graph.Input = Input;
})();
