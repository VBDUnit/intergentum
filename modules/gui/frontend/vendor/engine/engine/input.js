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
     второй и далее палец при активном первом → камерный жест (пан по центроиду, зум по расстоянию),
                                          Director получает move({paused:true})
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
    this.primaryId = -1;                // указатель, отданный Director'у (или пану)
    this.primaryRole = null;
    this.camIds = [];                   // указатели камерного жеста (пан/зум двумя пальцами)
    this._camPrev = null;               // {cx, cy, dist}
    this._lastCursor = null;
    // ЗАЩИТА ОТ СЛУЧАЙНОГО РЕСАЙЗА (решение автора 05.10.2026): жест над нодой начинается только если курсор перед down
    // двигался медленно (прицеливание). Размашистый пан, случайно ухвативший край ноды, остаётся паном. Кольцевой буфер
    // последних hover-позиций (экранные px + timeStamp); скорость — средняя за окно CFG.gestureApproachWindowMs (не секунда: человек
    // быстро подводит и потом прицеливается — считаем только прицеливание). Тач истории hover не имеет — критерий не применяется.
    this._trail = []; this._trailMax = 16;
    this._wheelUntil = new WeakMap();   // один канал DOM и по каналу на различимый указатель
    this.stats = { down: 0, up: 0, cancel: 0, blur: 0, потерянныхUp: 0, пан: 0, камерныхЖестов: 0 };
    engine.universe.stats.input = this.stats;   // прибор — у мира, не у страницы
    this._subs = [];                  // все подписки экземпляра: dispose() снимает их разом
    this._over = false;               // указатель над хостом — клавиатура адресована этому движку
    this._bind();
  }

  Input.prototype._pt = function (e) {
    const r = this.e._hostRect || this.host.getBoundingClientRect();
    return { sx: e.clientX - r.left, sy: e.clientY - r.top, buttons: e.buttons, timeStamp: e.timeStamp, type: e.pointerType, id: e.pointerId };
  };
  Input.prototype._contextMenu = function (e) {
    const E = this.e;
    if (E.draw && E.draw.ses) return;
    const R = this._rDrag; if (R && R.moved && performance.now() - R.t < 600) return;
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
    return !!rec && (!S || (S === this.director.session && (u.flags[S.i] & 1) && u.gen[S.i] === S.gen));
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
      pointerenter(e) { if (typeof e.pointerId === 'number') self._over = true; },
      pointerleave(e) {
        if (typeof e.pointerId === 'number') self._over = false;
        if (self.e.overlay) self.e.overlay.hover(null, null);
        if (self.e.draw) self.e.draw.leave();
        if (self.primaryId === -1) self.e._setHover(-1, null);
      },
      pointerdown(e) {
        self._down(e);
        const rec = self.pointers.get(e.pointerId);
        if (!rec) return false;
        rec.start = e;
        if (['gesture', 'content', 'click'].includes(rec.role)) rec.session = self.director.session;
        return { bindTarget: rec.role === 'content' || rec.role === 'claim' };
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
      wheel(e, key) { self._wheel(e, key); },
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
    this._on(host, 'wheel', deliver, { passive: false });

    this._on(window, 'keydown', (e) => {
      if (e.code !== 'Space' || !self._keysMine(e) || self._typing(e.target)) return;
      // фокус внутри слота ноды — клавиши принадлежат контролу, движок их не трогает вообще (контракт §7ж)
      const ae = document.activeElement;
      if (ae && ae.closest && self.host.contains(ae) && ae.closest('[data-intergentum-slot]')) return;
      if (!self.space) { self.space = true; self._cursor(); }
      e.preventDefault?.();
    });
    this._on(window, 'keyup', (e) => { if (e.code === 'Space' && self.space) { self.space = false; self._cursor(); } });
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
    if (this._isHud(e.target)) return;
    // КОЛЕСО НАД СОДЕРЖИМЫМ — ПРАВИЛО ВСТРАИВАЮЩЕГО (решение автора): engine.wheelPolicy(ctx) → 'content' | 'camera'.
    // 'content' — событие остаётся содержимому (родная прокрутка), камера не трогается. Нет правила — камера, как было.
    // Пинч трекпада (ctrlKey) — всегда камера.
    if (!e.ctrlKey) {
      const i = this._slotBody(e.target);
      if (i >= 0 && !this._wheelCameraLatched(i, e, key)) {
        let r = 'camera';
        if (typeof this.e.wheelPolicy === 'function') {
          try { r = this.e.wheelPolicy(this.e.dom.contentContext(i, e)); } catch (err) { console.error('[Intergentum] wheelPolicy:', err); }
        }
        // прокрутка содержимого — работа с нодой: она приоритетная (решение автора 06.10.2026), фокус ввода не нужен
        if (r === 'content') { this._touchPriority(i); return; }
      }
    }
    // колесо ушло камере, пока правило «нода закрыла экран» держится — продлить (крутим дальше — зумим дальше)
    const now = e.timeStamp ?? performance.now();
    if (now < this._wheelUntil.get(key)) this._wheelUntil.set(key, now + (+this.cfg.wheelCameraLatchMs || 0));
    const p = this._pt(e);
    this._wheelCamera(e, p.sx, p.sy);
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
  Input.prototype._touchPriority = function (i) {
    const u = this.e.universe;
    if (u.get_priority_body && u.get_priority_body() === i) return;
    this.e._prioHint = 'wheel';   // причина для onPriorityChanged (патч 3)
    if (u.set_priority_body) u.set_priority_body(i);
    u.set_relax_request(i, 0);
    this.e.wakeUpDude();
  };
  // КРАЯ НОДЫ ПРИНАДЛЕЖАТ РАМКЕ (06.10.2026): курсор над зоной ресайза/шапкой — слот этой карточки на время наведения
  // перестаёт принимать указатель. Иначе полосу ресайза перекрывает содержимое (полоса прокрутки поля, курсор-I) —
  // зона выглядит крошечной. Уход курсора из зоны возвращает слоту его режим по LOD.
  Input.prototype._edgeSlot = function (i) {
    const d = this.e.dom, prev = this._edgeCard;
    const card = i >= 0 ? d.cards.get(i) : null;
    if (prev && prev !== card && prev._slot) prev._slot.style.pointerEvents = prev._lod === 0 && !d._slotsOff ? 'auto' : 'none';
    this._edgeCard = card && card._slot ? card : null;
    if (this._edgeCard && this._edgeCard._slot.style.pointerEvents !== 'none') this._edgeCard._slot.style.pointerEvents = 'none';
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
  Input.prototype._setFocusBody = function (i) {
    const u = this.e.universe, d = this.e.dom, dir = this.director;
    if (d._focusBody === i) return;
    d._focusBody = i;
    if (dir) dir.focusBody = i;
    if (i >= 0) { if (u.get_priority_body() !== i) this.e._prioHint = 'pointer'; if (u.set_priority_body) u.set_priority_body(i); u.set_relax_request(i, 0); }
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

  // ── DOWN ──
  Input.prototype._down = function (e) {
    const CFG = this.cfg;
    if (this._isHud(e.target)) return;
    // КЛИКАБЕЛЬНЫЙ ОВЕРЛЕЙ ПРИОРИТЕТНЕЕ НОДЫ: попадание — векторно, в полосе hitPx вдоль кривой.
    // Содержимое ноды под линией нажатия не получает (stopPropagation в фазе захвата; preventDefault гасит mousedown → фокус не уходит).
    // Увод дальше 4 px — это уже пан, клика не будет.
    if (this.e.overlay && this.primaryId === -1 && e.button === 0 && !this.space) {
      const p0 = this._pt(e), hit = this.e.overlay.hitTest(p0.sx, p0.sy);
      if (hit) {
        e.preventDefault?.(); e.stopPropagation?.();
        this.e.wakeUpDude();
        this.pointers.set(e.pointerId, { sx: p0.sx, sy: p0.sy, x0: p0.sx, y0: p0.sy, buttons: e.buttons, type: e.pointerType, role: 'overlay', hit });
        this.primaryId = e.pointerId; this.primaryRole = 'overlay';
        this._capture(e.pointerId);
        this.stats.оверлей = (this.stats.оверлей | 0) + 1;
        return;
      }
    }
    // ЛИНИЯ К РОДИТЕЛЮ (Д-32): ловля включена хозяином — нажатие на линию поглощается как на кликабельный оверлей
    if (this.e._elPick && this.primaryId === -1 && e.button === 0 && !this.space) {
      const p0 = this._pt(e), bi = this.e._elPickAt(p0);
      if (bi >= 0) {
        e.preventDefault?.(); e.stopPropagation?.();
        this.e.wakeUpDude();
        this.pointers.set(e.pointerId, { sx: p0.sx, sy: p0.sy, x0: p0.sx, y0: p0.sy, buttons: e.buttons, type: e.pointerType, role: 'overlay', hit: { el: bi, g: this.e.universe.gen[bi] | 0 } });
        this.primaryId = e.pointerId; this.primaryRole = 'overlay';
        this._capture(e.pointerId);
        return;
      }
    }
    // нажатие в слот — работа с нодой (фокусная = она); нажатие на холсте вне слотов — фокусной больше нет
    { const sb = this._slotBody(e.target); if (sb >= 0) this._setFocusBody(sb); else if (this.e.dom._focusBody >= 0) this._setFocusBody(-1); }
    const p = this._pt(e);
    this.stats.down++;
    this.e.wakeUpDude();
    const rec = { sx: p.sx, sy: p.sy, x0: p.sx, y0: p.sy, btn: e.button, buttons: e.buttons, type: e.pointerType, role: null };
    this.pointers.set(e.pointerId, rec);

    const primary = this.pointers.get(this.primaryId);
    if (primary?.type === 'touch' && rec.type === 'touch' &&
        (primary.role === 'content' || primary.role === 'claim')) {
      primary.multiTouch = true;
      rec.role = 'orphan';
      return;
    }
    // второй палец/указатель при живом первом → камерный жест
    if (this.primaryId !== -1 && this.primaryId !== e.pointerId) {
      rec.role = 'cam'; rec.t0 = performance.now(); this.camIds.push(e.pointerId); this._camPrev = null; this.stats.камерныхЖестов++;
      if (this.camIds.length === 1) this._pinchKey = {};   // Д-29: щипок — один жест, пока на холсте два прибора
      this._capture(e.pointerId);
      return;
    }
    this.primaryId = e.pointerId;
    if (e.button === 1 || this.space) { this._startPan(e, rec); return; }
    // быстрый подход — это пан, даже если под курсором край ноды (содержимое и бусина не страдают: там и так нет захвата)
    const fast = e.pointerType !== 'touch' && this._approachSpeed(e.timeStamp) > (CFG.gestureMaxApproachSpeedPx || Infinity);
    // РЕЖИМ РИСОВАНИЯ СТРЕЛОК (draw-links.js): нажатие на допустимый источник — протяжка (роль 'draw'); мимо — пан.
    // Нода не переносится и не ресайзится, содержимое нажатие не получает (слоты выключены режимом).
    const DR = this.e.draw;
    if (DR && DR.on) {
      if (e.button === 0 && !this.space && DR.down(e.pointerId, p.sx, p.sy, e)) {
        e.preventDefault?.(); e.stopPropagation?.();
        rec.role = 'draw'; this.primaryId = e.pointerId; this.primaryRole = 'draw';
        this._capture(e.pointerId);
        this._cursor();
        return;
      }
      this.primaryId = e.pointerId; this._startPan(e, rec); return;
    }
    // Д-27: нажатие в зону ресайза, которую взяло содержимое — жест содержимого: ни ресайза, ни переноса, ни пана, без
    // захвата и без preventDefault (у тумба свой захват); до отпускания движок в этот указатель не вмешивается
    if (Graph.ResizeHit && e.button === 0) {
      const pk = Graph.ResizeHit.pick(this.e.universe, this.camera, p.sx, p.sy);
      if (pk && pk.hit && pk.hit.zone !== 'center' && this.e.universe.get_target_morph(pk.body) >= 0.5 && this._edgeClaim(pk.body, pk.hit.zone, p, e, 'down')) {
        rec.role = 'claim'; this.primaryRole = 'claim'; this._touchPriority(pk.body);
        this.stats.краюСодержимого = (this.stats.краюСодержимого | 0) + 1;
        return;
      }
    }
    const r = this.director ? this.director.down(p, { noGesture: fast }) : 'none';
    if (fast) this.stats.быстрыхDown = (this.stats.быстрыхDown | 0) + 1;
    rec.role = r; this.primaryRole = r;
    // ресайз наружу (onNodeResized, патч 3): размер на нажатии — сравнится после такта отпускания
    if (r === 'gesture' && this.director.session) { const si = this.director.session.i, u = this.e.universe; rec.rsz = [si, u.get_target_size_w(si), u.get_target_size_h(si)]; }
    // жест рамки: родное поведение под курсором (выделение текста, захват полосы прокрутки поля) — не начинать
    if (r === 'gesture') { e.preventDefault?.(); this._capture(e.pointerId); this._cursor(); }
    else if (r === 'none') this._startPan(e, rec);
    // 'content' и 'click' — без захвата, содержимое получает событие дальше
  };
  Input.prototype._startPan = function (e, rec) {
    rec.role = 'pan'; this.primaryRole = 'pan'; this.stats.пан++;
    this._capture(e.pointerId);
    this._curEl().style.cursor = 'grabbing'; this._lastCursor = 'grabbing';
  };

  // ── MOVE ──
  Input.prototype._move = function (e) {
    const p = this._pt(e);
    const rec = this.pointers.get(e.pointerId);
    this._lastEv = e;   // Д-27: clientX / pointerType для вопроса кромки при наведении
    if (!rec) { this._trailPush(p, e.timeStamp); this._hover(p, e.timeStamp); return; }
    // пропущенный up (кнопку отпустили за окном без захвата) — закрыть
    if (!this._valid(rec)) { this._up(e, 'target'); return; }
    if (e.buttons === 0) { this.stats.потерянныхUp++; this._up(e, 'buttons0'); return; }
    this.e.wakeUpDude();
    const dx = p.sx - rec.sx, dy = p.sy - rec.sy;
    if (Math.hypot(p.sx - rec.x0, p.sy - rec.y0) > 4) rec.moved = true;
    rec.sx = p.sx; rec.sy = p.sy; rec.buttons = e.buttons;
    // тултип ожидания режима рисования едет за курсором и при пане (ЛКМ / тач / стилус / средняя кнопка / пробел)
    if (this.e.draw && this.e.draw.on && e.pointerId === this.primaryId) this.e.draw.pointer(p.sx, p.sy);

    if (rec.role === 'cam' || (this.camIds.length && e.pointerId === this.primaryId)) { this._camGesture(); if (rec.role === 'cam') return; }
    if (e.pointerId !== this.primaryId) return;
    if (rec.role === 'claim') return;   // Д-27: жест содержимого на кромке — не наш

    if (rec.role === 'overlay') {
      if (Math.hypot(p.sx - rec.x0, p.sy - rec.y0) > 4) {
        rec.role = 'pan'; this.primaryRole = 'pan'; this.stats.пан++;
        this._curEl().style.cursor = 'grabbing'; this._lastCursor = 'grabbing';
        this.camera.pan(p.sx - rec.x0, p.sy - rec.y0); this._cameraChanged(); this._userCam('pan', rec.type, rec);
      }
      return;
    }
    if (rec.role === 'pan') { this.camera.pan(dx, dy); this._cameraChanged(); if (dx || dy) this._userCam('pan', rec.type, rec); return; }
    // протяжка стрелки: пробел — пан (едет мир вместе с линией), конец линии под курсором в обоих случаях
    // средняя кнопка мыши, зажатая поверх левой (аккорд — то же событие указателя), равносильна пробелу
    if (rec.role === 'draw') {
      const mid = rec.type === 'mouse' && (e.buttons & 4) !== 0;
      if (mid !== !!this._midPan) { this._midPan = mid; this._cursor(); }
      if (this.space || mid) { this.camera.pan(dx, dy); this._cameraChanged(); if (dx || dy) this._userCam('pan', rec.type, rec); }
      if (this.e.draw) this.e.draw.move(p.sx, p.sy);
      return;
    }
    if (rec.role === 'gesture') {
      if (this.space) { this.camera.pan(dx, dy); this._cameraChanged(); if (dx || dy) this._userCam('pan', rec.type, rec); this.director.move(p, { paused: true }); return; }   // Р17: пробел = пан, ресайз приостановлен
      if (this.camIds.length) { this.director.move(p, { paused: true }); return; }
      this.director.move(p);
    }
  };
  // пан/зум по камерным указателям (двум и более): центроид и среднее расстояние
  Input.prototype._camGesture = function () {
    const ids = [this.primaryId].concat(this.camIds).filter((id) => this.pointers.has(id));
    if (ids.length < 2) return;
    let cx = 0, cy = 0;
    ids.forEach((id) => { const q = this.pointers.get(id); cx += q.sx; cy += q.sy; });
    cx /= ids.length; cy /= ids.length;
    let dist = 0; ids.forEach((id) => { const q = this.pointers.get(id); dist += Math.hypot(q.sx - cx, q.sy - cy); }); dist /= ids.length;
    const prev = this._camPrev;
    if (prev) {
      this.camera.pan(cx - prev.cx, cy - prev.cy);
      if (prev.dist > 1 && dist > 1) this.camera.zoomAt(dist / prev.dist, cx, cy);
      this._cameraChanged();
      { const pr = this.pointers.get(this.primaryId); this._userCam('pinch', pr ? pr.type : 'touch', this._pinchKey || (this._pinchKey = {})); }
    }
    this._camPrev = { cx, cy, dist };
  };
  // Д-28 · «КАМЕРУ ДВИНУЛ ЧЕЛОВЕК» — наружу один раз на жест (engine.onCameraUser). key — объект жеста (запись указателя);
  // колесо — серия без паузы дольше cfg.cameraUserGapMs (300) = один жест. Протяжка у края (автопан режима рисования),
  // облёт и автонаведение сюда не заходят: зовётся только из веток ввода, где камеру двигает сам человек.
  // Д-29: жест целиком — начало / ход / конец ведёт движок (engine._camGesture); здесь — только вид, прибор и ключ жеста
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
    this.e._camGestureEnd(rec);   // Д-29: жест этого указателя (пан) кончился
    if (rec.role === 'cam' || (this._pinchKey && this.camIds.length && id === this.primaryId)) {
      // щипок кончился, как только один из двух приборов ушёл
      if (this._pinchKey) { this.e._camGestureEnd(this._pinchKey); this._pinchKey = null; }
    }
    if (rec.role === 'cam') {
      // второй прибор во время протяжки: короткое касание на месте над кликабельным оверлеем — клик по нему
      if (why === 'up' && this.primaryRole === 'draw' && this.e.overlay && rec.t0 && performance.now() - rec.t0 < 350) {
        const q = this._pt(e);
        if (Math.hypot(q.sx - rec.x0, q.sy - rec.y0) <= 4) { const hit = this.e.overlay.hitTest(rec.x0, rec.y0); if (hit) this.e.overlay.click(hit, q); }
      }
      this.camIds = this.camIds.filter((x) => x !== id); this._camPrev = null;
      // второй палец ушёл — мир ехал не за пальцем ресайза: перебазировать хват (Р17)
      if (this.primaryRole === 'gesture' && this.pointers.has(this.primaryId)) { const q = this.pointers.get(this.primaryId); this.director.rebaseGrab({ sx: q.sx, sy: q.sy }); }
      return;
    }
    // Д-25: правая кнопка — запомнить, был ли увод (contextmenu на Windows приходит ПОСЛЕ отпускания)
    if (rec.btn === 2) { const q = this._pt(e); this._rDrag = { moved: why !== 'up' || rec.moved || Math.hypot(q.sx - rec.x0, q.sy - rec.y0) > 4, t: performance.now() }; }
    if (id !== this.primaryId) return;
    const p = this._pt(e);
    if (rec.role === 'claim') { this.primaryId = -1; this.primaryRole = null; this._hover(p); return; }   // Д-27: не конец нашего жеста
    const tap = why === 'up' && !rec.multiTouch && !rec.moved && e.button === 0 &&
      Math.hypot(p.sx - rec.x0, p.sy - rec.y0) <= 4;
    if (rec.role === 'overlay' && tap) {
      const bi = rec.hit.el;
      if (bi != null) {
        if (this.e._elPick && this.e._elPickAt(p) === bi && this.e.universe.gen[bi] === rec.hit.g) this.e._elPickClick(bi, p);
      } else if (this.e.overlay?.isLive(rec.hit.h) && this.e.overlay.hitTest(p.sx, p.sy)?.h === rec.hit.h) {
        this.e.overlay.click(rec.hit, p);
      }
    }
    if (rec.role === 'draw' && this._midPan && why === 'up' && (e.buttons & 1)) { this._midPan = false; this._cursor(); return; }   // отпущена средняя, левая держится
    if (rec.role === 'draw') { this._midPan = false; }
    if (rec.role === 'draw') {   // протяжка стрелки: отпустили — событие хозяину; сорвалось (cancel / потеря захвата) — отмена без событий
      if (this.e.draw) { if (why === 'up') this.e.draw.up(p.sx, p.sy, e); else this.e.draw.cancel(); }
      this.primaryId = -1; this.primaryRole = null;
      this.camIds.forEach((cid) => { const q = this.pointers.get(cid); if (q) q.role = 'orphan'; });
      this.camIds = []; this._camPrev = null;
      this._hover(p);
      return;
    }
    // КЛИК ПО НОДЕ НАРУЖУ (onNodeClick): нажали и отпустили на той же ноде без увода (≤ 4 px). Узелок — тем же событием
    // с info.bead (патч 3; прежний director.onBeadClick тоже зовётся). Решается ДО director.up — тот может начать перекладку.
    let clickBody = -1;
    if (tap && rec.role === 'click' && rec.btn === 0 && Graph.ResizeHit) {
      const pk = Graph.ResizeHit.pick(this.e.universe, this.camera, p.sx, p.sy), S = this.director && this.director.session;
      if (pk && S && S.i === pk.body) clickBody = pk.body;
    }
    // Быстрый подход к краю отдаёт down пану ('pan') — клик без увода по ноде всё равно клик.
    if (tap && rec.btn === 0 && !this.space && Graph.ResizeHit &&
        (rec.role === 'gesture' || rec.role === 'content' || rec.role === 'pan')) {
      const pk = Graph.ResizeHit.pick(this.e.universe, this.camera, p.sx, p.sy), S = this.director && this.director.session;
      if (pk && this.e.universe.get_target_morph(pk.body) >= 0.5) {
        const pk0 = rec.role === 'pan' ? Graph.ResizeHit.pick(this.e.universe, this.camera, rec.x0, rec.y0) : null;
        if (rec.role === 'pan' ? (pk0 && pk0.body === pk.body) : (S && S.i === pk.body)) clickBody = pk.body;
      }
    }
    // значок шапки (Д-12): клик по ноде, и нажатие, и отпускание — над значком; решается до director.up (тот может
    // начать перекладку — значок уедет из-под курсора)
    const iconClick = clickBody >= 0 && this.e.onNodeIconClick && this.e.dom.headerIconAt(clickBody, rec.x0, rec.y0, this.e._hostRect) && this.e.dom.headerIconAt(clickBody, p.sx, p.sy, this.e._hostRect);
    if (rec.session && rec.session === this.director.session) {
      const accept = why === 'up' && (rec.role !== 'click' || clickBody >= 0);
      this.director.up(accept ? p : null, { paused: this.space || this.camIds.length > 0 });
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
    if (click) this.e._emitBody('onNodeClick', clickBody, p);
    if (!native && click?.pair && e.detail === 2 && this.e.flyTo) this._doubleClick(clickBody, p);
    if (iconClick) this.e._emitBody('onNodeIconClick', clickBody, p, { x: p.sx, y: p.sy, event: e });
    if (why === 'up' && rec.rsz && this._valid(rec)) this.e._queueResized(rec.rsz[0], rec.rsz[1], rec.rsz[2]);
    this.primaryId = -1; this.primaryRole = null;
    // оставшиеся камерные пальцы — новых ролей не получают; ждём их up
    this.camIds.forEach((cid) => { const q = this.pointers.get(cid); if (q) q.role = 'orphan'; });
    this.camIds = []; this._camPrev = null;
    if (why === 'up' && rec.type !== 'touch') this._hover(p);
    else { this._edgeSlot(-1); this._cursor(); this.e._setHover(-1, null); }
  };
  Input.prototype._endAll = function (why) {
    if (why === 'blur') this.stats.blur++;
    if (this.director && this.director.session) this.director.up(null);
    if (this.e.draw) this.e.draw.cancel();   // протяжка стрелки сорвалась (blur и т.п.) — без событий
    this.pointers.forEach((rec, id) => {
      this.e._camGestureEnd(rec);
      try { rec.capture?.releasePointerCapture(id); } catch (_) {}
    });
    if (this._pinchKey) this.e._camGestureEnd(this._pinchKey);
    this._pinchKey = null; this._midPan = false; this.space = false;
    this._trail.length = 0; this._wheelUntil = new WeakMap(); this._rDrag = null;
    this._clicks = null; this._domClick = null;
    this._lastEv = null;
    this._edgeSlot(-1);
    this.e._setHover(-1, null);
    if (this.director && this.director.session) this.director._finish();
    this.pointers.clear(); this.primaryId = -1; this.primaryRole = null; this.camIds = []; this._camPrev = null;
    this._curEl().style.cursor = 'grab'; this._lastCursor = 'grab';
  };

  // ── СКОРОСТЬ ПОДХОДА ──
  Input.prototype._trailPush = function (p, ts) {
    const t = this._trail; t.push({ x: p.sx, y: p.sy, t: ts });
    if (t.length > this._trailMax) t.shift();
  };
  // средняя скорость (экранные px/с) по точкам внутри окна перед now; меньше двух точек — 0 (неизвестно = медленно)
  Input.prototype._approachSpeed = function (now) {
    const CFG = this.cfg;
    const win = CFG.gestureApproachWindowMs || 200, t = this._trail;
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
  Input.prototype._hover = function (p, ts) {
    const CFG = this.cfg;
    if (this.e.draw && this.e.draw.on) this.e.draw.pointer(p.sx, p.sy);   // тултип ожидания режима рисования (Д-17)
    if (this.primaryId !== -1) return;
    let cur = 'grab', edge = -1;
    // над кликабельным оверлеем: указатель-«палец»; слот ноды под ним на время наведения не ловит указатель — иначе его курсор
    // (текстовый I) перебивает курсор холста (тот же механизм, что у краёв ресайза)
    if (!this.space && this.e.overlay) {
      const hit = this.e.overlay.hitTest(p.sx, p.sy, true);   // наведение ловят и некликабельные с тултипом по наведению
      this.e.overlay.hover(hit, p);
      if (hit && hit.click) {
        if (this.e.draw && this.e.draw.on) this.e.draw.hover(-1e9, -1e9);   // над оверлеем — не источник
        this.e._setHover(-1, p);   // кликабельный оверлей поверх — тело под ним не наведено
        const pk = Graph.ResizeHit && this.e._hostRect ? Graph.ResizeHit.pick(this.e.universe, this.camera, p.sx, p.sy) : null;
        this._edgeSlot(pk ? pk.body : -1);
        // Д-21: в режиме рисования — курсор режима (cursorOverLink), не «палец»: в стёрке тыкать надо именно в линию
        this._cursor(this.e.draw && this.e.draw.on ? this.e.draw.cursorOverLink() : 'pointer');
        if (this.e._elPick) this.e._elPickHover(-1, p);   // оверлей поверх — линия к родителю не наведена
        return;
      }
    }
    // ЛИНИЯ К РОДИТЕЛЮ (Д-32): ловля включена — под курсором линия → горячая, курсор как над кликабельной линией оверлея
    if (this.e._elPick) {
      const bi = this.space ? -1 : this.e._elPickAt(p);
      this.e._elPickHover(bi, p);
      if (bi >= 0) {
        if (this.e.draw && this.e.draw.on) this.e.draw.hover(-1e9, -1e9);
        this.e._setHover(-1, p);
        this._edgeSlot(-1);
        this._cursor(this.e.draw && this.e.draw.on ? this.e.draw.cursorOverLink() : 'pointer');
        return;
      }
    }
    let hov = -1;
    // РЕЖИМ РИСОВАНИЯ: курсор-перекрестье, зон ресайза и значка нет; источник под курсором — обводка (draw-links.js)
    if (this.e.draw && this.e.draw.on) {
      this._edgeSlot(-1);
      if (!this.space) this.e.draw.hover(p.sx, p.sy);
      const pk = Graph.ResizeHit && this.e._hostRect ? Graph.ResizeHit.pick(this.e.universe, this.camera, p.sx, p.sy) : null;
      this._cursor(this.space ? 'grab' : this.e.draw.cursor());
      if (!this.space) this.e._setHover(pk ? pk.body : -1, p);
      return;
    }
    if (this.space) cur = 'grab';
    else if (Graph.ResizeHit && this.e._hostRect) {
      const pk = Graph.ResizeHit.pick(this.e.universe, this.camera, p.sx, p.sy);
      if (pk) {
        hov = pk.body;
        const bead = this.e.universe.get_target_morph(pk.body) < 0.5;
        // быстро едем — курсор ресайза не обещаем (иначе «курсор обещал, а вышел пан»)
        const fast = ts != null && this._approachSpeed(ts) > (CFG.gestureMaxApproachSpeedPx || Infinity);
        cur = bead ? 'pointer' : (fast && pk.hit.zone !== 'center' ? 'grab' : pk.hit.cursor);
        // Д-27: кромку взяло содержимое — курсор и наведение его (слот не глушим, курсор ресайза не ставим)
        const claimed = !bead && !fast && pk.hit.zone !== 'center' && this._edgeClaim(pk.body, pk.hit.zone, p, this._lastEv, 'hover');
        if (claimed) cur = 'default';
        // значок шапки — палец (Д-12), если хозяин слушает щелчок по нему; зоны ресайза у края — главнее
        if (!bead && !/resize$/.test(cur) && this.e.onNodeIconClick && this.e.dom.headerIconAt(pk.body, p.sx, p.sy, this.e._hostRect)) cur = 'pointer';
        if (!bead && !fast && !claimed && pk.hit.zone !== 'center') edge = pk.body;
      }
    }
    this._edgeSlot(edge);
    this._cursor(cur, hov);
    if (!this.space) this.e._setHover(hov, p);   // наведение по телам наружу (onNodeHover); пробел-пан — наведение держится
  };
  Input.prototype._cursor = function (cur, body) {
    if (cur == null) {
      const rec = this.pointers.get(this.primaryId);
      cur = this.space || (rec && rec.role === 'draw' && this._midPan) ? 'grabbing' : rec && rec.role === 'draw' ? this.e.draw.cursor() : (rec && rec.role === 'gesture' && this.director.session ? (Graph.ResizeHit.CURSOR && Graph.ResizeHit.CURSOR[this.director.session.zone]) || this._lastCursor : (rec && rec.role === 'pan' ? 'grabbing' : 'grab'));
    }
    if (this._lastCursor !== cur) { this._curEl().style.cursor = cur; this._lastCursor = cur; }
    this._cardCursor(body >= 0 && this.primaryId === -1 ? body : -1, cur);
  };
  // КУРСОР НАД НОДОЙ — на корне её карточки: шапка, хром, кромка и содержимое слота ловят указатель сами и берут курсор
  // по наследству от карточки (плоскость под миром им не видна). Пересчёт — одна карточка. Ушёл с карточки, жест
  // (захват — курсор с плоскости) или наведение не на ноду — с прежней карточки снимается. Содержимое со своим cursor
  // (поле ввода, ссылка) перекрывает унаследованный, как и раньше.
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
