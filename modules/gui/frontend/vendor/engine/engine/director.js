// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · director.js — DIRECTOR: управляющий положением нод ради пользователя.

   Один Director на мир. Захват принадлежит указателю, прямоугольник — телу,
   сессия физики — комнате. Смена состава захватов фиксирует промежуточную
   геометрию в памяти. В мир попадает только общий результат полного такта.

   ЧЕГО ОН НЕ ДЕЛАЕТ (решение автора Р4). Не открывает скоупов и не пишет цели/факт напрямую.
   Пишет ТОЛЬКО входные ленты через двери: instant_set/reset_node_place, set_relax_request,
   (позже set_pin_weight) и зовёт aligner.resized(i). Всё остальное делает такт: шаги
   set_instant_target_if_need / set_instant_facts_if_need переводят мировую коробку в слот/размер/факт.

   ЧЕТЫРЕ ВХОДА: down / move / up — из слоя ввода (input.js или лаборатории); tick — первым шагом
   stable_tick, до команд и расчёта целей (Р3). После применения факта — consumed().

   ВСЯ ГЕОМЕТРИЯ ЖЕСТА — В МИРОВЫХ (Р11). Экран знает только камера: курсор → camera.screenToWorld.
   Коробка жеста хранится краями L/T/R/B в мировых. Формула абсолютная (Р7 не путать): край =
   мировая точка курсора − grabOffset, где grabOffset запомнен на down. Инкрементов нет — после
   упора в лимит край догоняет курсор, а не отстаёт навсегда.

   ЛИМИТЫ РАЗМЕРА — В ЛОГИЧЕСКИХ (координаты комнаты тела, Р10): мировой размер → worldToLocalSize →
   кламп → localToWorldSize → обратно. Стоящий край при клампе остаётся стоящим.

   БУСИНА (узелок, морф < 0.5) — кликабельна, но не двигается и не ресайзится (Р9): down → 'click',
   без instant и без сессии физики; up на той же бусине → крючок onBeadClick(i).  */
(function () {
  const Graph = window.Intergentum.graph;
  if (Graph.__loaded_director) { console.warn('[Intergentum] модуль director: повторное исполнение подавлено (П-1)'); return; }
  Graph.__loaded_director = 1;

  // конфиг — у экземпляра (this.cfg = u.cfg), модульного нет (06.10.2026, движок-компонент)
  // Какие края едут у зоны (таблица, не indexOf: в 'center' есть буквы e и n).
  const AX = { e: [0, 1, 0, 0], w: [1, 0, 0, 0], n: [0, 0, 1, 0], s: [0, 0, 0, 1],
               ne: [0, 1, 1, 0], nw: [1, 0, 1, 0], se: [0, 1, 0, 1], sw: [1, 0, 0, 1], center: [0, 0, 0, 0],
               move: [1, 1, 1, 1] };   // [W, E, N, S]; move — все четыре края едут вместе (перемещение за шапку)

  function Director(universe, demiurge, camera) {
    this.u = universe;
    this.cfg = universe.cfg;
    this.d = demiurge;
    this.camera = camera;
    this.grabs = new Map();       // id указателя → захват
    this.bodies = new Map();      // индекс → общая геометрия текущего поколения
    this.rooms = new Map();       // комната → буферы расчёта соседей
    this.onResizeEnd = null;      // после потребления последней коробки, до раздачи событий
    this.onBeadClick = null;      // крючок клика по бусине: function (i)
    this.focusBodies = new Map(); // указатель (null — DOM) → тело и поколение, контракт §7ж
    this._w = { x: 0, y: 0 };     // скретч: мировая точка курсора
    this._s2 = [0, 0];
    this.stats = { жестов: 0, кликовБусины: 0, move: 0, moveПрименено: 0, moveДроссель: 0, moveОбъединено: 0, moveПауза: 0,
                   instantЗаписей: 0, upВызовов: 0, upХолостых: 0, перекладокЗапрошено: 0, толчков: 0, физИтераций: 0,
                   // автопины: за последний тик
                   пинов: 0, поставлено: 0, снято: 0, стравливается: 0, ставкаМакс: 0, камера: 'стоит', комнатОтсечено: 0, телПроверено: 0, tickMs: 0 };
    universe.stats.director = this.stats;   // прибор — у мира, не у страницы
    this._cam = { x: NaN, y: NaN, scale: NaN };     // память камеры для «двигалась ли» (П7)
    this._roomCut = null;                            // Uint8Array: 1 = корневая комната целиком вне зоны (отсев)
    this._w2 = [0, 0];
  }

  // ─────────────── справка: мировая ФАКТИЧЕСКАЯ коробка тела ───────────────
  // Место — через факт (тело нарисовано там), размер — через факт с учётом rscale.
  Director.prototype._factWorldBox = function (i, out4) {
    const u = this.u, M = Graph.math, s = this._s2;
    M.localFactToWorld(u, i, u.get_fact_pos_x(i), u.get_fact_pos_y(i), s);
    out4[0] = s[0]; out4[1] = s[1];
    M.localToWorldSize(u, i, u.get_fact_size_w(i), u.get_fact_size_h(i), s);
    out4[2] = s[0]; out4[3] = s[1];
    return out4;
  };

  // мировая ЦЕЛЕВАЯ коробка (только для оторванных: их место — цель)
  Director.prototype._targetWorldBox = function (i, out4) {
    const u = this.u, M = Graph.math, s = this._s2;
    M.localTargetToWorld(u, i, s);
    out4[0] = s[0]; out4[1] = s[1];
    M.localToWorldSize(u, i, u.get_target_size_w(i), u.get_target_size_h(i), s);
    out4[2] = s[0]; out4[3] = s[1];
    return out4;
  };

  // Лимиты тела в логических: 0 в ленте → глобальный дефолт.
  Director.prototype._limits = function (i) {
    const CFG = this.cfg;
    const u = this.u;
    return {
      minW: u.get_resize_min_w(i) || CFG.resizeMinLogical, minH: u.get_resize_min_h(i) || CFG.resizeMinLogical,
      maxW: u.get_resize_max_w(i) || CFG.resizeMaxLogical, maxH: u.get_resize_max_h(i) || CFG.resizeMaxLogical
    };
  };

  Director.prototype._alive = function (s) {
    return (this.u.flags[s.i] & 1) && this.u.gen[s.i] === s.gen;
  };
  Director.prototype.bodyFor = function (i) {
    const b = this.bodies.get(i);
    return b && this._alive(b) ? b : null;
  };

  // Маска краёв в том же порядке, что AX. Угол и симметрия занимаются целиком.
  function edges(zone, symmetric) {
    const [l, r, t, b] = AX[zone];
    return (symmetric && (l || r) ? 3 : l | r << 1) |
           (symmetric && (t || b) ? 12 : t << 2 | b << 3);
  }

  Director.prototype._base = function (b) {
    const [x, y, w, h] = b.box, cam = this.camera;
    b.cx0 = x; b.cy0 = y; b.w0 = w; b.h0 = h; b.asp = null;
    b.L = x - w / 2; b.R = x + w / 2; b.T = y - h / 2; b.B = y + h / 2;
    b.sx0 = (x - cam.x) * cam.scale; b.sy0 = (y - cam.y) * cam.scale;
    b.mask = 0;
    for (const g of b.grabs.values()) {
      b.mask |= g.mask;
      const p = g.lastP, world = cam.screenToWorld(p.sx, p.sy, this._w);
      const ax = AX[g.zone];
      g.offX = world.x - (g.zone === 'move' ? x : ax[0] ? b.L : b.R);
      g.offY = world.y - (g.zone === 'move' ? y : ax[2] ? b.T : b.B);
    }
  };

  // Шапка перекрывает верхнюю кромку. Если другой захват уже исключает
  // перенос, остаётся доступен исходный ресайз кромки, в том числе для hover.
  Director.prototype.pick = function (p) {
    const pk = Graph.ResizeHit?.pick(this.u, this.camera, p.sx, p.sy);
    if (pk?.hit.zone === 'move' && pk.hit.edge === 'n') {
      const b = this.bodyFor(pk.body);
      if (b?.kind === 'gesture' && !(b.mask & edges(pk.hit.edge, false))) {
        pk.hit.zone = pk.hit.edge;
        pk.hit.cursor = Graph.ResizeHit.CURSOR[pk.hit.zone];
      }
    }
    return pk;
  };

  Director.prototype.down = function (p, opts) {
    const u = this.u, pk = opts?.pick || this.pick(p);
    if (!pk) return 'none';
    const previous = this.grabs.get(p.id);
    if (previous && this._alive(previous)) return 'busy';
    if (previous) this.grabs.delete(p.id);
    const i = pk.body, gen = u.gen[i], zone = pk.hit.zone;
    if (u.get_target_morph(i) < 0.5) {
      this.grabs.set(p.id, { kind: 'click', i, gen });
      return 'click';
    }
    const kind = zone === 'center' ? 'content' : 'gesture';
    const symmetric = !!(p.buttons & 2) && zone !== 'move';
    const mask = edges(zone, symmetric);
    let b = this.bodyFor(i);
    if (b?.grabs.size && (b.kind !== kind || (mask & b.mask))) return 'busy';
    if (opts?.noGesture && kind === 'gesture') {
      this.stats.быстрыхПромахов = (this.stats.быстрыхПромахов | 0) + 1;
      return 'none';
    }
    if (!b) {
      if (!this.bodies.size) { this._rememberCamera(); this._cameraDirty = false; }
      b = { i, gen, grabs: new Map(), box: this._factWorldBox(i, []), last: [], mask: 0 };
      this.bodies.set(i, b);
    } else if (b.grabs.size) this._solve(b, true);
    // До применения финала следующий хват продолжает с принятой коробки.
    if (b.consumed) { b.resize = null; b.start = null; }
    u._returns.delete(i);
    const raised = u._raised, prev = raised.findIndex(item => item.i === i);
    if (prev >= 0) raised.splice(prev, 1);
    raised.push({ i, gen });
    b.kind = kind; b.consumed = b.published = false;
    const g = { i, gen, kind, zone, mask, symmetric, lastTs: p.timeStamp, lastP: p, accepted: p, paused: false };
    this.grabs.set(p.id, g);
    b.grabs.set(p.id, g);
    this._base(b);
    if (kind === 'gesture') {
      if (!b.resize) {
        // Жест начинается на видимой коробке. Во время анимации размер
        // цели может отличаться от неё даже при простом переносе.
        Graph.math.worldToLocalSize(u, i, b.box[2], b.box[3], this._w2);
        b.resize = [i, this._w2[0], this._w2[1]];
        b.start = b.box.slice();
      }
      this.stats.жестов++;
    }
    u._assignPriority(i, kind === 'gesture' ? 'resize' : 'pointer');
    u.set_relax_request(i, 0);
    return kind;
  };

  // Дроссель у каждого указателя свой. На границах жестов и при изменении
  // камеры всегда учитывается последняя полученная экранная точка.
  Director.prototype.move = function (p, opts) {
    const g = this.grabs.get(p.id);
    if (!g || g.kind !== 'gesture' || !this._alive(g)) return false;
    this.stats.move++;
    if (opts?.paused) {
      if (!g.paused) {
        const b = this.bodyFor(g.i);
        this._solve(b, true);
        g.paused = true;
        this._base(b);
      }
      this.stats.moveПауза++;
      return false;
    }
    g.lastP = p;
    // Ограничиваем частоту допуска на каждый захват. Пока уже допущенное
    // движение ждёт общего расчёта, уточняем точку до последнего отсчёта.
    if (g.pending) {
      this.stats.moveОбъединено++;
      return true;
    }
    if (!opts?.force && p.timeStamp - g.lastTs < (this.cfg.gestureMoveMinDt || 0) * 1000) {
      this.stats.moveДроссель++;
      return false;
    }
    g.lastTs = p.timeStamp;
    g.pending = true;
    return true;
  };

  Director.prototype._solve = function (S, flush) {
    if (S.kind !== 'gesture') return;
    const u = this.u, M = Graph.math, cam = this.camera;
    let L = S.L, R = S.R, T = S.T, B = S.B, active = 0;
    for (const g of S.grabs.values()) {
      if (g.paused) continue;
      if (flush || g.pending) {
        g.accepted = g.lastP;
        g.pending = false;
      }
      const p = g.accepted || g.lastP;
      const w = cam.screenToWorld(p.sx, p.sy, this._w);
      const x = w.x - g.offX, y = w.y - g.offY;
      if (g.zone === 'move') {
        S.box[0] = x; S.box[1] = y;
        return;
      }
      active |= g.mask;
      const ax = AX[g.zone];
      if (ax[0]) { L = x; if (g.symmetric) R = 2 * S.cx0 - L; }
      if (ax[1]) { R = x; if (g.symmetric) L = 2 * S.cx0 - R; }
      if (ax[2]) { T = y; if (g.symmetric) B = 2 * S.cy0 - T; }
      if (ax[3]) { B = y; if (g.symmetric) T = 2 * S.cy0 - B; }
    }
    if (!active) return;
    const hasW = active & 1, hasE = active & 2, hasN = active & 4, hasS = active & 8;
    const lim = this._limits(S.i), s = this._s2;
    M.worldToLocalSize(u, S.i, R - L, B - T, s);
    let lw = s[0], lh = s[1];
    // ПРОПОРЦИЯ (engine.setResizeAspect, 12.10.2026): угол — ведёт ось, изменившаяся сильнее относительно хвата; край —
    // вторая ось подгоняется (растёт от центра: ось вне зоны держит центр ниже). Лимиты — общий диапазон ширины, где обе
    // стороны в min/max; несовместимы с пропорцией — обычный кламп ниже (пропорция уступает лимитам).
    const asp = u.get_resize_aspect ? u.get_resize_aspect(S.i) : 0;
    if (asp !== 0) {
      if (S.asp == null) { M.worldToLocalSize(u, S.i, S.w0, S.h0, this._s2b || (this._s2b = [0, 0])); S.asp = asp > 0 ? asp : this._s2b[0] / Math.max(1e-6, this._s2b[1]); S.lw0 = this._s2b[0]; S.lh0 = this._s2b[1]; }
      const a = S.asp, byW = (hasE || hasW) && (!(hasN || hasS) || Math.abs(lw / S.lw0 - 1) >= Math.abs(lh / S.lh0 - 1));
      if (byW) lh = lw / a; else lw = lh * a;
      const lo = Math.max(lim.minW, lim.minH * a), hi = Math.min(lim.maxW, lim.maxH * a);
      if (lo <= hi) { if (!(lw > lo)) lw = lo; if (lw > hi) lw = hi; lh = lw / a; }
    }
    if (!(lw > lim.minW)) lw = lim.minW; if (lw > lim.maxW) lw = lim.maxW;
    if (!(lh > lim.minH)) lh = lim.minH; if (lh > lim.maxH) lh = lim.maxH;
    M.localToWorldSize(u, S.i, lw, lh, s);
    const ww = s[0], wh = s[1];
    // Два края сохраняют середину даже при пересечении. Свободная ось
    // следует за камерой, движение указателя вдоль края на неё не влияет.
    const center = cam.screenToWorld(S.sx0, S.sy0, this._w);
    S.box[0] = hasW && hasE ? (L + R) / 2 : hasW ? R - ww / 2 : hasE ? L + ww / 2 : center.x;
    S.box[1] = hasN && hasS ? (T + B) / 2 : hasN ? B - wh / 2 : hasS ? T + wh / 2 : center.y;
    S.box[2] = ww; S.box[3] = wh;
  };

  Director.prototype._place = function (b) {
    if (b.box.every((v, k) => v === b.last[k])) return false;
    if (!this.u.instant_set_node_place(b.i, ...b.box)) return false;
    if (b.last.length) this.stats.moveПрименено++;
    b.last = b.box.slice();
    this.stats.instantЗаписей++;
    return true;
  };

  // ════════════════════ ПОЛЕ ЗРЕНИЯ (Р21) ════════════════════
  // Тело «в поле зрения» = его экранный AABB (по ФАКТУ) пересекает вьюпорт с запасом frustumMargin
  // И не скрыто LOD (плашка шире lodCullPx; бусина — шире beadCullPx). Те же пороги, что у рендера
  // (dom-backend), чтобы Director и картинка говорили об одном. Возвращает экранную ширину или 0.
  Director.prototype.screenSizeIfVisible = function (i) {
    const CFG = this.cfg;
    const u = this.u, cam = this.camera, M = Graph.math, s = this._s2;
    if (!(u.flags[i] & 1)) return 0;
    M.localFactToWorld(u, i, u.get_fact_pos_x(i), u.get_fact_pos_y(i), s);
    const wx = s[0], wy = s[1];
    M.localToWorldSize(u, i, u.get_fact_size_w(i), u.get_fact_size_h(i), s);
    const k = cam.scale, sw = s[0] * k, sh = s[1] * k;
    const sx = (wx - s[0] / 2 - cam.x) * k, sy = (wy - s[1] / 2 - cam.y) * k;
    const Mg = CFG.frustumMargin || 0, vw = cam.vw, vh = cam.vh;
    if (sx > vw + Mg || sy > vh + Mg || sx + sw < -Mg || sy + sh < -Mg) return 0;
    const bead = u.get_target_morph(i) <= 0.5;
    if (bead ? sw < CFG.beadCullPx : sw < CFG.lodCullPx) return 0;
    return sw;
  };

  // ════════════════════ ФИЗИКА ЗАХВАТОВ ════════════════════
  // У комнаты один набор прямоугольников в мировых координатах. Индекс
  // членов общий для всех комнат, собирается при смене состава дерева.
  // Вложенная комната участвует в родителе своей рамкой ровно один раз.
  Director.prototype._indexRooms = function () {
    const u = this.u, index = new Map(), order = u.parentOrder();
    for (let i = 0; i < u.count; i++) {
      if (!(u.flags[i] & 1)) continue;
      if (u.cls[i] === Graph.Universe.CLS.ROOM && !index.has(i))
        index.set(i, { members: [], frame: [], pinned: false });
      const r = u.roomIdx[i];
      if (!index.has(r)) index.set(r, { members: [], frame: [], pinned: false });
      index.get(r).members.push(i);   // порядок мира, независимо от порядка захватов
    }
    for (let k = u._orderN - 1; k >= 0; k--) {
      const i = order[k];
      if (index.get(i)?.pinned || this.bodyFor(i) || (u.get_pin_weight(i) > 0 && !u.is_bead(i)))
        index.get(u.roomIdx[i]).pinned = true;
    }
    this._roomIndex = index;
    this._indexedHolds = [...this.bodies.values()];
    this._treeVersion = u.orderVersion;
  };

  Director.prototype._physOpen = function (S, previous) {
    const u = this.u, ids = new Map(), R = Graph.RoomPhysics;
    for (const b of S.held) ids.set(b.i, b.gen);
    const direct = ids.size;
    for (const i of this._roomIndex.get(S.room).members) {
      if (ids.has(i)) continue;
      if (u.cls[i] === Graph.Universe.CLS.ROOM) {
        if (!this._roomIndex.get(i)?.pinned) continue;
      } else {
        if (u.is_bead(i) || (u.flags[i] & Graph.Universe.F_FLOAT)) continue;
        if (!(u.get_pin_weight(i) > 0) && !u.detached[i]) continue;
        // При пане пополняем состав, уже удерживаемый сосед не отпускается.
        if (previous?.participants.get(i) !== u.gen[i] && !this.screenSizeIfVisible(i)) continue;
      }
      ids.set(i, u.gen[i]);
    }
    S.participants = ids;
    const P = S.P = R.level(S, ids.size);
    P.slot ||= new Map();
    P.slot.clear();
    let k = 0;
    for (const i of ids.keys()) {
      P.idx[k] = i; P.slot.set(i, k);
      P.role[k] = k < direct ? 3 : 0;
      u.set_relax_request(i, 0);
      k++;
    }
    P.opts.project = (w, blocked) => this._projectGroup(S, blocked);
  };

  // Указания мировые, локальные ленты хранят Float32. Готовим позу,
  // которая переживёт обе записи. x0/y0 — исходное место тела, ref —
  // центр проверяемого прямоугольника, slot — предложение для instant.
  Director.prototype._physSync = function (S) {
    const u = this.u, P = S.P, a = this._b4 || (this._b4 = []);
    const driver = S.held.some(b => b.resize);
    if (S.room >= 0) Graph.math.getWorldPos(u, S.room, a);
    S.x = S.room < 0 ? 0 : a[0]; S.y = S.room < 0 ? 0 : a[1];
    for (let k = 0; k < P.n; k++) {
      const i = P.idx[k], b = this.bodyFor(i);
      const q = b ? b.box : u.detached[i] ? this._targetWorldBox(i, a) : this._factWorldBox(i, a);
      P.x0[k] = P.slotX[k] = Math.fround(q[0]); P.y0[k] = P.slotY[k] = Math.fround(q[1]);
      P.tx[k] = Math.fround(q[2]); P.ty[k] = Math.fround(q[3]);
      // Рамку без прямого внешнего захвата ведут изменения её содержимого.
      const nested = this.rooms.has(i) && !driver;
      P.role[k] = !(q[2] > 0 && q[3] > 0) ? 2 : b || nested ? 3 : 0;
    }
  };

  function geometry(owner, n) {
    if (!owner.view || owner.view.cap < n) {
      const v = owner.view = { cap: Graph.Boxes.capacity(n) };
      Graph.RoomPhysics.fields(v, Float64Array, 'cx cy ex ey');
      v.role = new Uint8Array(v.cap);
    }
    owner.view.n = n;
    return owner.view;
  }

  // При переносе рамки свободные члены наследуют её движение. Для
  // удерживаемых известна мировая точка, вычитаем уже новое начало.
  // Внутреннюю геометрию проверяем до того, как примем сдвиг снаружи.
  Director.prototype._projectFrame = function (r, x, y, check, work, initial) {
    const u = this.u, row = this._roomIndex.get(r), slots = this.rooms.get(r)?.P;
    const BP = Graph.Boxes, M = Graph.math, a = this._s2;
    if (!row) return null;
    if (!BP.spend(work, 4 * row.members.length)) return null;
    const v = geometry(row, row.members.length);
    let left = Infinity, top = Infinity, right = -Infinity, bottom = -Infinity;
    row.blocked = false;
    for (let k = 0; k < v.n; k++) {
      const i = row.members[k], j = slots?.slot.get(i);
      if ((u.flags[i] & Graph.Universe.F_FLOAT) || u.is_bead(i)) { v.role[k] = 2; continue; }
      v.role[k] = 0;
      const fixed = j != null && slots.role[j] !== 2;
      const box = fixed ? null : this.bodyFor(i)?.box;
      let lx = u.get_fact_pos_x(i), ly = u.get_fact_pos_y(i);
      if (fixed || box) {
        M.worldFactToLocal(u, i, fixed ? slots.slotX[j] : Math.fround(box[0]),
          fixed ? slots.slotY[j] : Math.fround(box[1]), a, x, y);
        lx = Math.fround(a[0]); ly = Math.fround(a[1]);
      }
      let w, h;
      if (u.cls[i] === Graph.Universe.CLS.ROOM) {
        const f = this._projectFrame(i, x + lx, y + ly, check, work, initial);
        if (!f) return null;
        row.blocked ||= f.blocked;
        lx += f.frame[0] + f.frame[2] / 2; ly += f.frame[1] + f.frame[3] / 2;
        w = f.frame[2]; h = f.frame[3];
      } else {
        if (fixed || box) {
          M.worldToLocalSize(u, i, fixed ? slots.tx[j] : Math.fround(box[2]),
            fixed ? slots.ty[j] : Math.fround(box[3]), a);
          M.localToWorldSize(u, i, Math.fround(a[0]), Math.fround(a[1]), a);
        } else M.localToWorldSize(u, i, u.get_fact_size_w(i), u.get_fact_size_h(i), a);
        w = a[0]; h = a[1];
      }
      v.cx[k] = lx; v.cy[k] = ly; v.ex[k] = w / 2; v.ey[k] = h / 2;
      if (!(w > 0 && h > 0)) v.role[k] = 2;
      left = Math.min(left, lx - w / 2); top = Math.min(top, ly - h / 2);
      right = Math.max(right, lx + w / 2); bottom = Math.max(bottom, ly + h / 2);
    }
    // В исходном положении запоминаем прямоугольники, а не только
    // общую площадь. Компенсация не должна создать новую пару внутри.
    if (initial) row.bounds = [x + left, x + right, y + top, y + bottom];
    const ref = geometry(row.reference ||= {}, v.n);
    if (!check) {
      Graph.RoomPhysics.copy(v, v.cx, v.cy, ref.cx, ref.cy);
      Graph.RoomPhysics.copy(v, v.ex, v.ey, ref.ex, ref.ey);
    } else {
      const s = BP.inspect(v, work, true);
      if (!s.complete) { work.frameStop = s.stop; return null; }
      if (s.overlapping) {
        if (!BP.spend(work, v.n + s.overlapping)) return null;
        let active = 0;
        for (let i = 0; i < v.n; i++) active += v._contact[i];
        if (active > work.activeCap) { work.frameStop = 'cap'; return null; }
      }
      for (let p = 0; p < s.overlapping * 2; p += 2) {
        const i = v._pairs[p], j = v._pairs[p + 1];
        if (BP.overlapArea(v, i, j) > Math.max(BP.TOL, BP.overlapArea(ref, i, j))) row.blocked = true;
      }
    }
    this.d.projectFactFrame(r, this._frameDt, left !== Infinity, Math.fround(left), Math.fround(top),
      Math.fround(right), Math.fround(bottom), row.frame);
    return row;
  };

  Director.prototype._projectGroup = function (S, blocked, initial = false) {
    const P = S.P, u = this.u, M = Graph.math, work = this._boxBudget;
    if (!Graph.Boxes.spend(work, 3 * P.n)) return null;
    const v = blocked ? geometry(S, P.n) : P, a = this._s2;
    for (let k = 0; k < P.n; k++) {
      const i = P.idx[k];
      v.role[k] = P.role[k];
      if (P.role[k] === 2) continue;
      if (blocked) {
        P.slotX[k] = Math.fround(P.x0[k] + (P.cx[k] - P.refX[k]));
        P.slotY[k] = Math.fround(P.y0[k] + (P.cy[k] - P.refY[k]));
      }
      M.worldFactToLocal(u, i, P.slotX[k], P.slotY[k], a, S.x, S.y);
      let x = S.x + Math.fround(a[0]), y = S.y + Math.fround(a[1]);
      if (u.cls[i] === Graph.Universe.CLS.ROOM) {
        const moved = blocked && (P.slotX[k] !== P.x0[k] || P.slotY[k] !== P.y0[k]);
        const f = this._projectFrame(i, x, y, moved, work, initial);
        if (!f) return null;
        if (moved && f.blocked) blocked[k] = 1;
        v.ex[k] = f.frame[2] / 2; v.ey[k] = f.frame[3] / 2;
        x += f.frame[0] + v.ex[k]; y += f.frame[1] + v.ey[k];
      } else {
        M.worldToLocalSize(u, i, P.tx[k], P.ty[k], a);
        M.localToWorldSize(u, i, Math.fround(a[0]), Math.fround(a[1]), a);
        v.ex[k] = a[0] / 2; v.ey[k] = a[1] / 2;
      }
      v.cx[k] = x; v.cy[k] = y;
      if (blocked && S.guard) {
        const [l, r, t, b] = this._roomIndex.get(S.room).bounds;
        if (((S.guard & 1) && x - v.ex[k] < l) || ((S.guard & 2) && x + v.ex[k] > r) ||
            ((S.guard & 4) && y - v.ey[k] < t) || ((S.guard & 8) && y + v.ey[k] > b)) blocked[k] = 1;
      }
      if (!blocked) { P.refX[k] = x; P.refY[k] = y; }
    }
    return v;
  };

  function restoreGroup(S, reason) {
    const P = S.P;
    Graph.RoomPhysics.copy(P, P.x0, P.y0, P.slotX, P.slotY);
    S.moved = false;
    S.result = { complete: false, stop: reason, moved: 0 };
    for (const child of S.children) restoreGroup(child, reason);
  }

  // Наружная стенка ограничивает только выросшую грань рамки. Передаём
  // ограничение вниз, где Boxes отзовёт связанные с ней сдвиги. Остальные
  // пары в той же комнате могут разойтись. Каждая грань добавляется один раз.
  Director.prototype._guardFrame = function (S, mask) {
    if (!S.moved || !(mask & ~S.guard)) return false;
    S.guard |= mask;
    for (const child of S.children) this._guardFrame(child, mask);
    this._physStep(S);
    return true;
  };

  Director.prototype._checkFrames = function (S, result) {
    if (!S.children.length || !result.overlapping) return false;
    const v = S.view, base = S.before.view, BP = Graph.Boxes;
    if (!BP.spend(this._boxBudget, result.overlapping)) {
      restoreGroup(S, 'budget');
      return false;
    }
    let retry = false;
    for (let p = 0; p < result.overlapping * 2; p += 2) {
      const i = v._pairs[p], j = v._pairs[p + 1];
      if (BP.overlapArea(v, i, j) <= Math.max(BP.TOL, BP.overlapArea(base, i, j))) continue;
      for (const k of [i, j]) {
        const child = this.rooms.get(S.P.idx[k]);
        if (!child?.moved) continue;
        const other = k === i ? j : i;
        const left = v.cx[k] > v.cx[other], top = v.cy[k] > v.cy[other];
        const dx = (v.cx[k] - base.cx[k]) * (left ? -1 : 1) + v.ex[k] - base.ex[k];
        const dy = (v.cy[k] - base.cy[k]) * (top ? -1 : 1) + v.ey[k] - base.ey[k];
        const mask = (dx > 0 ? left ? 1 : 2 : 0) | (dy > 0 ? top ? 4 : 8 : 0);
        if (this._guardFrame(child, mask)) retry = true;
      }
    }
    return retry;
  };

  Director.prototype._physStep = function (S) {
    const P = S.P, BP = Graph.Boxes, work = this._boxBudget;
    if (P.n < 2) {
      S.result = { complete: true, stop: 'clear', moved: 0, overlapping: 0, depth: 0, area: 0 };
      S.moved = S.children.some(c => c.moved);
      return;
    }
    Graph.RoomPhysics.configure(P, this.cfg, work, true);
    // Четверть доступного остатка защищена для проекции и проверки смеси.
    P.opts.checkFloor = work.floor;
    do {
      if (!work.outer) return restoreGroup(S, 'limit');
      Graph.RoomPhysics.copy(P, P.x0, P.y0, P.slotX, P.slotY);
      if (!this._projectGroup(S, null)) return restoreGroup(S, 'budget');
      work.outer--;
      this.stats.физИтераций++;
      work.floor += (work.left - work.floor) >>> 2;
      try { S.result = BP.step(P, P.opts); }
      finally { work.floor = P.opts.checkFloor; }
      if (!S.result.complete) return restoreGroup(S, work.frameStop || S.result.stop);
    } while (this._checkFrames(S, S.result));
    if (S.guard && S.result.reverted) S.result.stop = 'frame';
    S.moved = S.result.moved > 0 || S.children.some(c => c.moved);
  };

  // Пассивный запиненный сосед получает ручное место даже без толчка:
  // иначе при росте родителя его мировой центр уедет вместе со слотом.
  Director.prototype._publishNeighbors = function (S) {
    const P = S.P, u = this.u, prev = this._b4;
    for (let k = 0; k < P.n; k++) {
      const i = P.idx[k];
      if (P.role[k] === 2 || this.bodyFor(i) || u.gen[i] !== S.participants.get(i) || !(u.flags[i] & 1)) continue;
      const x = P.slotX[k], y = P.slotY[k], w = P.tx[k], h = P.ty[k];
      if (u.instant_get_node_place(i, prev) && prev[0] === x && prev[1] === y && prev[2] === w && prev[3] === h) continue;
      if (!u.instant_set_node_place(i, x, y, w, h)) continue;
      this.stats.instantЗаписей++;
      if (x !== P.x0[k] || y !== P.y0[k]) this.stats.толчков++;
    }
  };

  // Публикация сдвига требует проверки всей цепочки до корня. До спуска
  // оставляем по шагу для каждого уровня с соседями. Сначала проверяем
  // детей, затем родителя. Отдельный бюджет ни на одном уровне не заводим.
  Director.prototype._physBranch = function (S) {
    const work = this._boxBudget, reserve = S.P.n > 1 && S.children.length > 0;
    if (reserve) {
      if (!work.outer) { restoreGroup(S, 'limit'); return false; }
      const before = geometry(S.before, S.P.n);
      if (!this._projectGroup(S, null, true)) { restoreGroup(S, 'budget'); return false; }
      Graph.RoomPhysics.copy(S.P, S.P.cx, S.P.cy, before.cx, before.cy);
      Graph.RoomPhysics.copy(S.P, S.P.ex, S.P.ey, before.ex, before.ey);
      work.outer--;
    }
    const done = !S.children.length || this._physBranches(S, S.children);
    if (reserve) work.outer++;
    work.frameStop = '';
    this._physStep(S);
    return done && S.result.stop !== 'limit' && S.result.stop !== 'budget';
  };

  // При следующем изменении входа первой идёт отложенная ветвь. Если
  // даже ей одной лимита мало, дадим ход соседней. Индекс может ожить
  // в другом поколении, тогда очередность снова определяется миром.
  Director.prototype._physBranches = function (owner, list) {
    const cursor = owner._deferred;
    const start = cursor ? Math.max(0, list.findIndex(s => s.room === cursor.room && s.gen === cursor.gen)) : 0;
    owner._deferred = null;
    for (let k = 0; k < list.length; k++) {
      const S = list[(start + k) % list.length];
      if (!this._physBranch(S) && !owner._deferred) {
        const next = k === 0 ? list[(start + 1) % list.length] : S;
        owner._deferred = { room: next.room, gen: next.gen };
      }
    }
    return !owner._deferred;
  };

  Director.prototype._physics = function (groups, cameraChanged, dt) {
    const previous = this.rooms, u = this.u, wanted = new Set();
    for (const [r, held] of groups) {
      if (!held.some(b => b.resize)) continue;
      for (let p = r; !wanted.has(p); p = u.roomIdx[p]) {
        wanted.add(p);
        if (p < 0 || u.roomIdx[p] < 0) break;
      }
    }
    if (!wanted.size) {
      this.rooms = new Map(); this._roomIndex = this._indexedHolds = this._deferred = null;
      return;
    }
    u.parentOrder();
    // Удержание содержимого внутри ещё не затронутой комнаты тоже может
    // сделать её рамку участником расчёта родителя. Пан меняет только отсев.
    const reindex = !this._roomIndex || this._treeVersion !== u.orderVersion ||
      this.bodies.size !== this._indexedHolds.length || this._indexedHolds.some(b => b !== this.bodyFor(b.i));
    let rebuild = reindex || cameraChanged || previous.size !== wanted.size;
    for (const r of wanted) {
      const old = previous.get(r), held = groups.get(r) || [];
      if (!old || old.held.length !== held.length || held.some((b, k) => b !== old.held[k])) rebuild = true;
    }
    if (reindex) this._indexRooms();
    const rooms = this.rooms = new Map(), changed = new Set();
    for (const room of wanted) {
      const old = previous.get(room), held = groups.get(room) || [];
      const S = rebuild ? { room, gen: u.gen[room], held, children: [],
        level: old?.level, view: old?.view, before: old?.before || {},
        _deferred: old?.gen === u.gen[room] ? old?._deferred : null } : old;
      if (rebuild) {
        this._physOpen(S, old);
        S.root = room;
        for (let k = 0; S.root >= 0 && u.roomIdx[S.root] >= 0 && k < u.count; k++) S.root = u.roomIdx[S.root];
      }
      rooms.set(room, S);
      if (rebuild || held.some(b => b.changed)) changed.add(S.root);
    }
    if (!changed.size) return;
    const roots = [], ordered = [...rooms.values()].filter(s => changed.has(s.root))
      .sort((a, b) => a.room - b.room);
    const work = Graph.Boxes.begin(this, this.cfg);
    work.outer = Graph.Boxes.limit(this.cfg.gesturePhysOuter, 32);
    this._frameDt = Math.min(dt || this.cfg.dt, this.cfg.dtCap);
    for (const S of ordered) {
      if (S.room === S.root) roots.push(S);
      else if (rebuild) rooms.get(u.roomIdx[S.room]).children.push(S);
      this._physSync(S);
      S.moved = false; S.guard = 0;
    }
    this._physBranches(this, roots);
    for (const S of ordered) this._publishNeighbors(S);
  };

  // Снимок для стенда по запросу, без копирования лент на каждом кадре.
  Director.prototype.physicsProbe = function () {
    const work = this._boxBudget;
    const rect = (v, k) => [v.cx[k], v.cy[k], v.ex[k] * 2, v.ey[k] * 2];
    return { budget: work && { total: work.total, left: work.left, cuts: work.cuts, scans: work.scans },
      rooms: [...this.rooms.values()].map(({ room, gen, participants, P, before, view, children, result }) => ({
        room, gen, ...result,
        bodies: Array.from({ length: P.n }, (_, k) => ({
          i: P.idx[k], gen: participants.get(P.idx[k]), role: P.role[k],
          input: [P.x0[k], P.y0[k], P.tx[k], P.ty[k]],
          collider: result.independent && P.role[k] !== 2 ?
            (children.length ? rect(before.view, k) : [P.refX[k], P.refY[k], 2 * P.ex[k], 2 * P.ey[k]]) : null,
          group: result.independent && P.role[k] === 0 ? P.idx[Graph.Boxes.movementGroup(P, k)] : null,
          reverted: !!result.independent && P._touch[k] === 2,
          checked: result.independent && P.role[k] !== 2 ? rect(view, k) : null,
          output: [P.slotX[k], P.slotY[k]],
        })),
      })) };
  };

  Director.prototype.cameraChanged = function () {
    this._cameraDirty = true;
  };

  Director.prototype.rebaseGrab = function (p) {
    const g = this.grabs.get(p.id);
    if (!g || g.kind !== 'gesture' || !this._alive(g)) return false;
    const b = this.bodyFor(g.i);
    this._solve(b, true);
    g.lastP = g.accepted = p;
    g.paused = false;
    this._base(b);
    return true;
  };

  Director.prototype.up = function (p, opts) {
    const id = opts?.id ?? p?.id, g = this.grabs.get(id);
    this.stats.upВызовов++;
    if (!g) { this.stats.upХолостых++; return false; }
    if (!this._alive(g)) { this.grabs.delete(id); return false; }
    if (g.kind === 'click') {
      this.grabs.delete(id);
      const pk = p && Graph.ResizeHit.pick(this.u, this.camera, p.sx, p.sy);
      if (pk && pk.body === g.i) { this.stats.кликовБусины++; this.onBeadClick?.(g.i); }
      return true;
    }
    const b = this.bodyFor(g.i);
    if (p && g.kind === 'gesture' && !opts?.paused) this.move(p, { force: true });
    this._solve(b, true);
    this.grabs.delete(id);
    b.grabs.delete(id);
    if (b.grabs.size) this._base(b);
    else {
      b.kind = 'ending';
      b.confirm = !!p;
      b.published = false;
    }
    return true;
  };

  // Подтверждение после применения цели И факта. Лёгкий кадр и пропуск
  // расчёта не снимают захват, частичное отпускание не создаёт события.
  Director.prototype.consumed = function () {
    for (const b of this.bodies.values()) {
      if (!b.published || b.consumed || !this._alive(b)) continue;
      b.consumed = true;
      if (b.confirm && b.resize && (b.start[2] !== b.box[2] || b.start[3] !== b.box[3]))
        this.onResizeEnd?.(...b.resize);
    }
  };

  // Подтверждение размера уже выдано. Передачу в укладку откладываем,
  // пока физика другого захвата удерживает это тело как соседа.
  Director.prototype._relayout = function (b) {
    if (!this._alive(b) || (!b.resize && this.cfg.relayoutOnContentClick === false)) return;
    const changed = !!(b.consumed && b.confirm && b.start &&
      b.box.some((v, k) => Math.fround(v) !== Math.fround(b.start[k])));
    this.u._returns.set(b.i, { gen: b.gen, changed, queued: false });
  };

  Director.prototype._queueReturns = function () {
    const u = this.u;
    if (!u._returns.size) return;
    const changed = [];
    for (const [i, entry] of u._returns) {
      if (!(u.flags[i] & 1) || u.gen[i] !== entry.gen) { u._returns.delete(i); continue; }
      if (entry.queued || u.instant_get_node_place(i, this._w2)) continue;
      entry.queued = true;
      if (entry.changed) changed.push(i);
      this.d.aligner.resized(i);
      this.stats.перекладокЗапрошено++;
    }
    if (changed.length) this._reorderRoots(changed);
  };

  // Освобождаем только вышедших из общего расчёта. Переход между
  // управляемым телом и соседом не выключает instant даже на один такт.
  Director.prototype._release = function (i, gen) {
    if (this.u.gen[i] !== gen || this.bodyFor(i)) return;
    const group = this.rooms.get(this.u.roomIdx[i]);
    if (group?.participants.get(i) !== gen) this.u.instant_reset_node_place(i);
  };

  Director.prototype._finish = function (why) {
    const bodies = this.bodies, rooms = this.rooms;
    this.grabs.clear();
    this.u._raised.length = 0;
    this._roomIndex = this._indexedHolds = this._deferred = null;
    this.bodies = new Map();
    this.rooms = new Map();
    for (const b of bodies.values()) {
      this._release(b.i, b.gen);
      this._relayout(b);
    }
    for (const group of rooms.values()) for (const [i, gen] of group.participants) {
      if (!bodies.has(i)) this._release(i, gen);
    }
    if (why === 'history' || why === 'world' || why === 'arrange') this.u._returns.clear();
    else this._queueReturns();
  };

  Director.prototype._applyGrabs = function (dt) {
    const cam = this.camera, m = this._cam, u = this.u;
    const cameraChanged = this._cameraDirty || m.x !== cam.x || m.y !== cam.y || m.scale !== cam.scale;
    this._cameraDirty = false;
    const groups = new Map(), finished = [];
    for (const [id, g] of this.grabs) if (!this._alive(g)) this.grabs.delete(id);
    // Порядок задаётся телами мира, независимо от порядка прихода указателей.
    const bodies = [...this.bodies.values()].sort((a, b) => a.i - b.i);
    for (const b of bodies) {
      if (!this._alive(b) || b.consumed) {
        this.bodies.delete(b.i);
        finished.push(b);
        continue;
      }
      this._solve(b, cameraChanged);
      const room = u.roomIdx[b.i];
      if (!groups.has(room)) groups.set(room, []);
      groups.get(room).push(b);
    }
    for (const held of groups.values()) for (const b of held) {
      b.changed = this._place(b);
      b.published = b.kind === 'ending' && b.box.every((v, k) => v === b.last[k]);
    }
    const previous = this.rooms;
    this._physics(groups, cameraChanged, dt);
    for (const [r, group] of previous) {
      if (this.rooms.get(r) === group) continue;
      for (const [i, gen] of group.participants) this._release(i, gen);
    }
    for (const b of finished) {
      if (!previous.get(u.roomIdx[b.i])?.participants.has(b.i)) this._release(b.i, b.gen);
      this._relayout(b);
    }
    if (finished.length) u._raised = u._raised.filter(q => this.bodyFor(q.i)?.gen === q.gen);
    this._queueReturns();
  };

  // Один край на корневую комнату по итоговым целям. Соседи сохраняют
  // взаимный порядок, равные края разрешаются по прежней стопке.
  Director.prototype._reorderRoots = function (ids) {
    const u = this.u, M = Graph.math, roots = this.d.rootRoomsOrdered().slice();
    if (roots.length < 2) return;
    const V = this.cfg.layoutOrientation === 'v', axis = V ? 0 : 1;
    const edge = r => V ? u.get_target_anchor_x(r) + u.get_target_frame_lx(r)
                        : u.get_target_anchor_y(r) + u.get_target_frame_ly(r);
    const tops = new Map(), pos = this._s2, size = this._w2;
    for (const i of ids) {
      const root = u.rootOfBody(i);
      if (root < 0) continue;
      M.localTargetToWorld(u, i, pos);
      M.localToWorldSize(u, i, u.get_target_size_w(i), u.get_target_size_h(i), size);
      tops.set(root, Math.min(tops.get(root) ?? edge(root), pos[axis] - size[axis] / 2));
    }
    const order = roots.map((r, k) => ({ r, k, top: tops.get(r) ?? edge(r) }));
    const byEdge = (a, b) => a.top - b.top || a.k - b.k;
    const moved = order.filter(q => tops.has(q.r)).sort(byEdge);
    const next = [];
    let j = 0;
    for (const q of order) {
      if (tops.has(q.r)) continue;
      while (j < moved.length && byEdge(moved[j], q) < 0) next.push(moved[j++].r);
      next.push(q.r);
    }
    while (j < moved.length) next.push(moved[j++].r);
    if (next.some((r, k) => r !== roots[k])) {
      u.set_root_order(next);
      this.stats.перестановокКомнат = (this.stats.перестановокКомнат | 0) + 1;
    }
  };

  // ═══════════════════════════ TICK ═══════════════════════════
  // До применения команд и расчёта целей. Автопины стоят на время жеста.
  Director.prototype.tick = function (dt) {
    if (this.grabs.size || this.bodies.size || this.rooms.size) {
      this._applyGrabs(dt);
      this._rememberCamera();
    } else if (this.cfg.directorAutoPins === false) {
      this._rememberCamera();
    } else {
      const t0 = performance.now();
      this._pinsAndRates(dt);
      this.stats.tickMs = performance.now() - t0;
    }
    // Срок жизни фокуса не зависит от автопинов, соседних жестов и видимости.
    for (const [key, body] of this.focusBodies) {
      if (!this._alive(body)) this.focusBodies.delete(key);
      else this.u.set_relax_request(body.i, 0);
    }
  };

  Director.prototype._rememberCamera = function () {
    const c = this.camera, m = this._cam; m.x = c.x; m.y = c.y; m.scale = c.scale;
  };

  // Экранный размер и дистанция за вьюпорт тела по ФАКТУ (П1): out = [SIZE = max(sw, sh), dist (0 внутри)].
  // ТОЛЬКО для тел-не-комнат: у них fact_pos — центр, fact_size — габарит. У комнаты рамка — отдельные ленты (_roomDistance).
  Director.prototype._sizeAndDistance = function (i, out) {
    const u = this.u, cam = this.camera, M = Graph.math, s = this._s2;
    M.localFactToWorld(u, i, u.get_fact_pos_x(i), u.get_fact_pos_y(i), s);
    const wx = s[0], wy = s[1];
    M.localToWorldSize(u, i, u.get_fact_size_w(i), u.get_fact_size_h(i), s);
    const k = cam.scale, sw = s[0] * k, sh = s[1] * k;
    const sx = (wx - s[0] / 2 - cam.x) * k, sy = (wy - s[1] / 2 - cam.y) * k;
    const dx = sx > cam.vw ? sx - cam.vw : (sx + sw < 0 ? -(sx + sw) : 0);
    const dy = sy > cam.vh ? sy - cam.vh : (sy + sh < 0 ? -(sy + sh) : 0);
    out[0] = sw > sh ? sw : sh; out[1] = dx > dy ? dx : dy;
    return out;
  };

  // П-4: насколько нарисованный узелок заходит в нарисованного родителя, экранные px (глубина пересечения, 0 — не касается).
  // Родитель — тело комнаты → узелок «снаружи».
  Director.prototype._beadOverlapPx = function (i) {
    const u = this.u, M = Graph.math, cam = this.camera, p = u.parentIdx[i];
    if (p < 0 || u.cls[p] === Graph.Universe.CLS.ROOM) return 0;
    const a = this._bo || (this._bo = [0, 0]), s = this._bs || (this._bs = [0, 0]);
    M.getWorldPos(u, i, a); const bx = a[0], by = a[1];
    M.drawnBodyWorldSize(u, i, cam.scale, s); const bw = s[0] / 2, bh = s[1] / 2;
    M.getWorldPos(u, p, a); M.drawnBodyWorldSize(u, p, cam.scale, s); const pw = s[0] / 2, ph = s[1] / 2;
    const ix = Math.min(bx + bw, a[0] + pw) - Math.max(bx - bw, a[0] - pw);
    const iy = Math.min(by + bh, a[1] + ph) - Math.max(by - bh, a[1] - ph);
    return (ix > 0 && iy > 0 ? (ix < iy ? ix : iy) : 0) * cam.scale;
  };
  // Дистанция за вьюпорт ФАКТ-РАМКИ КОМНАТЫ (левый верх + размер в координатах комнаты → мир через getRoomMatrix) —
  // ТОТ ЖЕ путь, что у рендера (dom-backend, рамки комнат). НАЙДЕНО АВТОРОМ (05.10.2026, скрины «пинов 0 при зуме 2×»):
  // отсев по комнатам считал коробку комнаты как у тела (fact_pos за центр ± fact_size/2) — у комнаты это не так (замер:
  // Director −555…555, реальная рамка 1.5…1080). При приближении к дальней части комнаты ложная коробка уходила за экран →
  // комната «отсечена» → всем членам unpin, хотя они крупные и в кадре.
  Director.prototype._roomDistance = function (r) {
    const u = this.u, cam = this.camera, M = Graph.math;
    const mR = M.getRoomMatrix(u, r, this._mRoom || (this._mRoom = { sx: 1, tx: 0, ty: 0 }));
    const fx = u.get_fact_frame_lx(r), fy = u.get_fact_frame_ly(r);
    const wx = mR.sx * fx + mR.tx, wy = mR.sx * fy + mR.ty, ww = u.get_fact_frame_w(r) * mR.sx, wh = u.get_fact_frame_h(r) * mR.sx;
    if (!(ww > 0 && wh > 0) || wx !== wx || wy !== wy) return 0;      // рамка ещё не посчитана — не отсекать
    const k = cam.scale, sx = (wx - cam.x) * k, sy = (wy - cam.y) * k, sw = ww * k, sh = wh * k;
    const dx = sx > cam.vw ? sx - cam.vw : (sx + sw < 0 ? -(sx + sw) : 0);
    const dy = sy > cam.vh ? sy - cam.vh : (sy + sh < 0 ? -(sy + sh) : 0);
    return dx > dy ? dx : dy;
  };

  // АВТОПИНЫ И СТАВКИ. Пишет только входные ленты: set_pin_weight, set_relax_request.
  // Стабильность ноды ∝ вероятность взаимодействия: SIZE < SMALL → unpin; SMALL..LARGE → пин + ставка lerp(полная→0);
  // > LARGE → пин, ставка 0. За вьюпортом: до frustum — пин; до frustum+smooth — пин + ставка lerp(0→полная); дальше — unpin.
  // Камера двигалась → ставка пана/зума всем запиненным. Итог = max (П8). Доля за тик = 1−exp(−k·dt) (П5).
  // ОТСЕВ: корневая комната, чья рамка целиком дальше frustum+smooth → всем её телам unpin без счёта геометрии.
  Director.prototype._pinsAndRates = function (dt) {
    const CFG = this.cfg;
    const u = this.u, cam = this.camera, st = this.stats, N = u.count, CLSR = Graph.Universe.CLS.ROOM, M = Graph.math;
    const SMALL = CFG.lodPx[0] * (1 - CFG.lodHysteresis), LARGE = CFG.directorLargePx;
    const FR = CFG.directorFrustumPx, SM = CFG.directorFrustumSmoothPx, FAR = FR + SM;
    const rate = CFG.relaxSmallRate;
    // камера (П7)
    const m = this._cam, moved = m.x === m.x && (m.x !== cam.x || m.y !== cam.y), zoomed = m.scale === m.scale && m.scale !== cam.scale;
    const kCam = Math.max(moved ? CFG.relaxPanRate : 0, zoomed ? CFG.relaxZoomRate : 0);
    st.камера = zoomed ? 'зум' : (moved ? 'пан' : 'стоит');
    this._rememberCamera();
    // отсев по корневым комнатам: рамка по факту (тело комнаты) дальше FAR → все члены вне зоны
    if (!this._roomCut || this._roomCut.length < N) this._roomCut = new Uint8Array(Math.max(N, 1024));
    const cut = this._roomCut, sd = this._s2b || (this._s2b = [0, 0]);
    let roomsCut = 0, roomsRelaxing = 0;
    const prioDiv = +CFG.priorityRelaxDivisor || 0;
    // корневая комната приоритетной ноды (цепочка roomIdx до верха)
    const pbI = u.get_priority_body();
    const prioRoot = pbI >= 0 ? u.rootOfBody(pbI) : -1;
    for (let r = 0; r < N; r++) {
      cut[r] = 0;
      if (!(u.flags[r] & 1) || u.cls[r] !== CLSR || u.roomIdx[r] >= 0) continue;
      if (this._roomDistance(r) > FAR) { cut[r] = 1; roomsCut++; continue; }
      // СТРАВЛИВАНИЕ ЯКОРЯ КОРНЕВОЙ КОМНАТЫ (решение автора 05.10.2026). Напряжение корневой — в её якоре (стопка хочет её
      // в другом месте, пины членов держат здесь); в ноды оно не переливается (у них слоты на укладке). Фаза 3 только
      // расталкивает наложения, притянуть к стопке некому — комната висела (review: 369 px). Теперь при движении камеры
      // корневая в зоне видимости получает камерную ставку, как нода; потолок скорости relax действует на неё отдельно.
      // Ставка — только камерная (у комнаты нет «размера на экране» в смысле GUI). CFG.relaxRootRooms = false → выкл.
      // Корневая, в которой (на любой глубине) сидит приоритетная нода, стравливается в priorityRelaxDivisor раз медленнее —
      // иначе нода, с которой работают, едет вместе с комнатой (решение автора 05.10.2026; вычисляется, не хранится).
      if (kCam > 0 && CFG.relaxRootRooms !== false) {
        const kr = (r === prioRoot && prioDiv > 1) ? kCam / prioDiv : kCam;
        u.set_relax_request(r, 1 - Math.exp(-kr * dt)); roomsRelaxing++;
      } else if (CFG.relaxUnpinnedInView !== false && CFG.relaxRootRooms !== false && this._pinsLast && this._pinsLast[r] === 0) {
        // КОРНЕВАЯ БЕЗ ПИНОВ ВНУТРИ ЕДЕТ К СТОПКЕ САМА (06.10.2026, то же правило, что для незапиненных нод): никто не держит —
        // значит, едет полной ставкой и при стоящей камере. Замер: после перемещения тула и отдаления ноды дошли до укладки
        // (собств. напряжение 0.6), а якорь review висел на 171 px — его стравливала только камерная ставка.
        // «Пинов внутри» — счётчик прошлого тика по корневым (_pinsLast), чтобы не обходить дерево дважды.
        u.set_relax_request(r, 1 - Math.exp(-CFG.relaxSmallRate * dt)); roomsRelaxing++;
      }
    }
    // СТРАВЛИВАНИЕ ВЛОЖЕННЫХ КОМНАТ (решение автора 08.10.2026, «дадим и посмотрим»). Найдено замером на стенде: слот
    // вложенной комнаты не стравливал никто — цикл нод пропускает комнаты, ветка выше только для корневых. Стабилизатор
    // сдвигает комнату, держа запиненную ноду внутри; пин снимается, сдвиг остаётся навсегда и копится с каждой
    // перекладкой (L3: 589, churn в L3: 654 единиц от укладки — за рамкой родителя). Правило — как у корневой: камерная
    // ставка при движении камеры; без пинов внутри (на любой глубине, счётчик прошлого тика _pinsIn) — сама, полной;
    // с приоритетной нодой внутри — в priorityRelaxDivisor раз медленнее. Запиненных детей держит компенсация relax.
    // Отсев: корневая отсечена или сама комната дальше FAR. ОТКАТ: CFG.relaxNestedRooms = false.
    if (CFG.relaxNestedRooms !== false && CFG.relaxRootRooms !== false) {
      const pinsIn = this._pinsIn;
      for (let r = 0; r < N; r++) {
        if (!(u.flags[r] & 1) || u.cls[r] !== CLSR || u.roomIdx[r] < 0) continue;
        let root = u.roomIdx[r], g = 0, hasPrio = false;
        while (root >= 0 && u.roomIdx[root] >= 0 && g++ < 32) root = u.roomIdx[root];
        if (root >= 0 && cut[root]) continue;
        if (this._roomDistance(r) > FAR) continue;
        if (pbI >= 0) { let q = u.roomIdx[pbI], gg = 0; while (q >= 0 && gg++ < 32) { if (q === r) { hasPrio = true; break; } q = u.roomIdx[q]; } }
        let k = 0;
        if (kCam > 0) k = kCam;
        else if (CFG.relaxUnpinnedInView !== false && pinsIn && pinsIn[r] === 0) k = CFG.relaxSmallRate;
        if (!(k > 0)) continue;
        if (hasPrio && prioDiv > 1) k /= prioDiv;
        u.set_relax_request(r, 1 - Math.exp(-k * dt)); roomsRelaxing++;
      }
    }
    if (!this._pinsLast || this._pinsLast.length < N) this._pinsLast = new Int32Array(Math.max(N, 1024));
    const pinsLast = this._pinsLast; pinsLast.fill(0, 0, N);
    if (!this._pinsIn || this._pinsIn.length < N) this._pinsIn = new Int32Array(Math.max(N, 1024));
    const pinsIn = this._pinsIn; pinsIn.fill(0, 0, N);   // пины внутри каждой комнаты на любой глубине (для вложенных)
    st.комнатОтсечено = roomsCut; st.комнатСтравливается = roomsRelaxing;
    let beadPins = 0, pins = 0, set = 0, unset = 0, relaxing = 0, kMax = 0, checked = 0, unsettled = 0, newborn = 0, unpinnedRelax = 0;
    const grace = (+CFG.directorNewbornGraceSec || 0) * (CFG.directorNewbornGraceMul == null ? 1 : +CFG.directorNewbornGraceMul);
    let born = null, bornGen = null;
    if (grace > 0) {
      if (!this._born || this._born.length < N) { const b = new Float64Array(Math.max(N, 1024)).fill(-1); if (this._born) b.set(this._born); this._born = b; const bg = new Int32Array(b.length).fill(-1); if (this._bornGen) bg.set(this._bornGen); this._bornGen = bg; }
      born = this._born; bornGen = this._bornGen;
    }
    // ── ПИН УЗЕЛКА — память директора, лент в универсуме нет ──
    // seen/seenGen — время ПЕРВОГО такта, когда директор увидел тело этого поколения (фора от рождения тела);
    // nodeBelow — метка такта: под узелком (через цепочку узелков) есть НОДА или вложенная комната.
    if (!this._seen || this._seen.length < N) {
      const L = Math.max(N, 1024), a = new Float64Array(L), g = new Int32Array(L).fill(-1), nb = new Int32Array(L);
      if (this._seen) { a.set(this._seen); g.set(this._seenGen); nb.set(this._nodeBelow); }
      this._seen = a; this._seenGen = g; this._nodeBelow = nb;
    }
    const seen = this._seen, seenGen = this._seenGen, nodeBelow = this._nodeBelow, TB = (this._beadTick = (this._beadTick | 0) + 1);
    for (let v = 0; v < N; v++) {   // от каждой ноды/комнаты вверх, пока родитель — узелок; уже помеченных не проходим повторно
      if (!(u.flags[v] & 1) || (u.cls[v] !== CLSR && u.is_bead(v))) continue;
      let p = u.parentIdx[v], g = 0;
      while (p >= 0 && g++ < 256 && nodeBelow[p] !== TB && (u.flags[p] & 1) && u.is_bead(p)) { nodeBelow[p] = TB; p = u.parentIdx[p]; }
    }
    const beadGrace = CFG.beadPinGraceSec == null ? 1.5 : +CFG.beadPinGraceSec;
    for (let i = 0; i < N; i++) {
      if (!(u.flags[i] & 1) || u.cls[i] === CLSR) continue;
      { const gS = u.gen ? (u.gen[i] | 0) : 0; if (seenGen[i] !== gS) { seen[i] = u.timeSec; seenGen[i] = gS; } }
      const pinned = u.get_pin_weight(i) > 0;
      // ОТОРВАННАЯ: пин НЕЛЬЗЯ и ставки нет — её держит определение (место в комнате), не пин
      if (u.detached && u.detached[i]) { if (pinned) { u.set_pin_weight(i, 0); unset++; } continue; }
      // корневая комната тела (цепочка короткая)
      let r = u.roomIdx[i], g = 0; while (r >= 0 && u.roomIdx[r] >= 0 && g++ < 32) r = u.roomIdx[r];
      // Метка разворота ставится ДО отсева по видимости (найдено 06.10.2026, director_check П-11): иначе нода, развернувшаяся
      // за экраном, получала «рождение» в момент, когда камера к ней приехала, и 0.5 с не пинилась уже на глазах.
      if (born && u.get_target_morph(i) >= 0.5) { const gg = u.gen ? (u.gen[i] | 0) : 0; if (born[i] < 0 || bornGen[i] !== gg) { born[i] = u.timeSec; bornGen[i] = gg; } }
      if (r >= 0 && cut[r]) { if (pinned) { u.set_pin_weight(i, 0); unset++; } continue; }
      // П-4 (решения автора 16–17.10.2026, было П14 «узелку пин нельзя»). Узелок можно пинить, только если: не парящий; под ним
      // есть нода или вложенная комната; тело старше beadPinGraceSec от рождения (успело отъехать от родителя); вышел за
      // нарисованный прямоугольник родителя (гистерезис beadPinEdgeInPx / beadPinEdgeOutPx, экранные px). Дальше — как нода, но
      // размер — ЭТАЛОН (beadPinRefPx). В счёт пинов комнаты (pinsLast/pinsIn) не входит — не голосует.
      const bead = u.is_bead(i);
      if (bead) {
        if (born) born[i] = -1;
        let ok = !(u.flags[i] & 128) && nodeBelow[i] === TB && u.timeSec - seen[i] >= beadGrace;
        if (ok) { const ov = this._beadOverlapPx(i); ok = ov <= (pinned ? (+CFG.beadPinEdgeOutPx || 6) : (+CFG.beadPinEdgeInPx || 2)); }
        if (!ok) { if (pinned) { u.set_pin_weight(i, 0); unset++; } continue; }
      }
      // ФОРА НОВОРОЖДЁННОЙ (решение автора 05.10.2026): после разворота узелка в плашку ноде даётся время отлететь от родителя —
      // пин не ставится CFG.directorNewbornGraceSec × CFG.directorNewbornGraceMul секунд (реального времени, не кадров). Потом —
      // пинится по общим правилам, доехала ли до цели — неважно. Метка разворота — память Director'а (timeSec первого кадра с морфом ≥ 0.5),
      // привязана к поколению тела (gen): переиспользованный индекс получает свою метку заново. Стартовая сцена при первом тике тоже получает фору.
      if (born && !bead) {
        const g = u.gen ? (u.gen[i] | 0) : 0;
        if (born[i] < 0 || bornGen[i] !== g) { born[i] = u.timeSec; bornGen[i] = g; }
        if (u.timeSec - born[i] < grace) { if (pinned) { u.set_pin_weight(i, 0); unset++; } newborn++; continue; }
      }
      checked++;
      this._sizeAndDistance(i, sd);
      const SIZE = bead ? M.getWorldScale(u, i) * (+CFG.beadPinRefPx || 190) * cam.scale : sd[0], dist = sd[1];   // dist — по своей коробке (фрустум)
      if (SIZE < SMALL || dist > FAR) {
        if (pinned) { u.set_pin_weight(i, 0); unset++; }
        // НЕЗАПИНЕННАЯ В КАДРЕ ЕДЕТ К УКЛАДКЕ САМА (решение автора 06.10.2026). Найдено: тул, утащенный далеко, на отдалении терял
        // пин и замирал («пинов 0, стравливается 0»): снять пин = «никто не держит», но и никто не тянет — цель незапиненной
        // переписывает только перекладка, а её нет. По замыслу «всё остальное елозит куда хочет» — едет к укладке полной ставкой
        // (тот же путь, что у мелких пинов: потолок 200 px/с, без прыжка; «цель = укладка мгновенно» отвергнуто — прыжок пружиной).
        // Только в кадре и только нарисованные (SIZE ≥ порог отрисовки): за кадром и невидимых догонит перекладка. relax пропускает
        // тех, у кого напряжение < eps — записей от них нет. ОТКАТ: CFG.relaxUnpinnedInView = false.
        if (CFG.relaxUnpinnedInView !== false && dist === 0 && SIZE >= (CFG.beadCullPx || 0) && !u.instant_get_node_place(i)) {
          u.set_relax_request(i, 1 - Math.exp(-rate * dt)); unpinnedRelax++;
        }
        continue;
      }
      // СНЯТО АВТОРОМ (05.10.2026): правило «пин только устоявшейся (факт догнал цель)». При интенсивном churn ноды не успевают
      // успокоиться — не пинятся вовсе, а запиненные складываются стопкой. Направление автора (обсуждается): фора новорождённой в кадрах
      // + пины, наложившиеся в ЦЕЛЯХ, расходятся физикой ящиков.
      if (!pinned) { u.set_pin_weight(i, 1); set++; }
      if (bead) beadPins++;
      else { pins++; if (r >= 0) pinsLast[r]++;
        { let q = u.roomIdx[i], gq = 0; while (q >= 0 && gq++ < 32) { pinsIn[q]++; q = u.roomIdx[q]; } } }
      const rSize = SIZE > LARGE ? 0 : rate * (1 - (SIZE - SMALL) / (LARGE - SMALL));
      const rFrus = dist <= FR ? 0 : rate * ((dist - FR) / SM);
      let k = Math.max(rSize, rFrus, kCam);
      // ПРИОРИТЕТНАЯ — СТРАВЛИВАЕТСЯ В N РАЗ МЕДЛЕННЕЕ (решение автора 05.10.2026): нода, с которой работает пользователь,
      // не должна заметно ползти при пане/зуме. Делитель CFG.priorityRelaxDivisor (10); ≤ 1 — без замедления.
      if (k > 0 && prioDiv > 1 && u.is_priority && u.is_priority(i)) k /= prioDiv;
      if (k > 0) { u.set_relax_request(i, 1 - Math.exp(-k * dt)); relaxing++; if (k > kMax) kMax = k; }
    }
    st.пинов = pins; st.пиновУзелков = beadPins; st.поставлено = set; st.снято = unset; st.стравливается = relaxing + unpinnedRelax; st.незапиненныхСтравл = unpinnedRelax; st.ставкаМакс = kMax; st.телПроверено = checked; st.вПути = unsettled; st.новорождённых = newborn;
  };

  // Справка для HUD/стендов.
  Director.prototype.probe = function () {
    const gestures = [];
    for (const g of this.grabs.values()) {
      if (!this._alive(g)) continue;
      const room = this.rooms.get(this.u.roomIdx[g.i]);
      gestures.push({ kind: g.kind, i: g.i, gen: g.gen, zone: g.zone, symmetric: !!g.symmetric,
        phys: room?.P.n || 0, box: this.bodyFor(g.i)?.box.slice() });
    }
    for (const b of this.bodies.values()) {
      if (b.kind === 'ending' && this._alive(b)) gestures.push({ kind: b.kind, i: b.i, gen: b.gen,
        phys: this.rooms.get(this.u.roomIdx[b.i])?.P.n || 0, box: b.box.slice() });
    }
    return gestures;
  };

  Graph.Director = Director;
})();
