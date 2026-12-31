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
    this.focusBody = -1;          // нода, в содержимом которой фокус ввода (ставит слой ввода; контракт §7ж): не стравливается
    this._w = { x: 0, y: 0 };     // скретч: мировая точка курсора
    this._s2 = [0, 0];
    this.stats = { жестов: 0, кликовБусины: 0, move: 0, moveПрименено: 0, moveДроссель: 0, moveПауза: 0,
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
    if (b.consumed) b.resize = null;
    b.kind = kind; b.consumed = b.published = false;
    const g = { i, gen, kind, zone, mask, symmetric, lastTs: p.timeStamp, lastP: p, accepted: p, paused: false };
    this.grabs.set(p.id, g);
    b.grabs.set(p.id, g);
    this._base(b);
    if (kind === 'gesture') {
      if (!b.resize) b.resize = [i, u.get_target_size_w(i), u.get_target_size_h(i)];
      this.stats.жестов++;
    }
    u.set_priority_body(i);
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
    if (!opts?.force && p.timeStamp - g.lastTs < (this.cfg.gestureMoveMinDt || 0) * 1000) {
      this.stats.moveДроссель++;
      return false;
    }
    g.lastTs = p.timeStamp;
    g.accepted = p;
    return true;
  };

  Director.prototype._solve = function (S, flush) {
    if (S.kind !== 'gesture') return;
    const u = this.u, M = Graph.math, cam = this.camera;
    let L = S.L, R = S.R, T = S.T, B = S.B, active = 0;
    for (const g of S.grabs.values()) {
      if (g.paused) continue;
      if (flush) g.accepted = g.lastP;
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

  // ════════════════════ СЕССИЯ ФИЗИКИ (Р13–Р15, TZ §4.3) ════════════════════
  // Буферы box-physics в МИРОВЫХ над телами СВОЕЙ комнаты ресайзнутой: она — роль 3 (толкает, её не
  // толкают, сама не едет — её место задаёт курсор); запиненные члены комнаты в поле зрения — роль 0
  // (пассивные, едут только реакцией); вложенная комната с пином в поддереве — одним ящиком роли 0.
  // Незапиненных не заливаем — их переложит укладчик на up. Толкнутым → instant с новым центром (тот же
  // канал, что у ресайзнутой); вложенной комнате-ящику — instant её телу (рамка производная, но якорь её
  // тела — координата; дети едут с ней — Р16).
  // Пополнение идемпотентно (Set), удаления нет (Р15).
  Director.prototype._physOpen = function (S) {
    const cap = 64;
    S.P = { n: 0, idx: [], cx: new Float64Array(cap), cy: new Float64Array(cap), ex: new Float64Array(cap), ey: new Float64Array(cap),
            role: new Int8Array(cap), tx: new Float64Array(cap), ty: new Float64Array(cap), stuck: new Int8Array(cap), slot: new Map() };
    for (const b of S.held) this._physAdd(S, b.i, 3);
    this._physFill(S);
  };
  Director.prototype._physGrow = function (P) {
    const cap = P.cx.length * 2;
    const g = (a, C) => { const b = new C(cap); b.set(a); return b; };
    P.cx = g(P.cx, Float64Array); P.cy = g(P.cy, Float64Array); P.ex = g(P.ex, Float64Array); P.ey = g(P.ey, Float64Array);
    P.tx = g(P.tx, Float64Array); P.ty = g(P.ty, Float64Array); P.role = g(P.role, Int8Array); P.stuck = g(P.stuck, Int8Array);
    P._sx = null; P._grid = null;   // внутренние буферы движка пересоберутся
  };
  Director.prototype._physAdd = function (S, j, role) {
    const P = S.P;
    if (P.slot.has(j)) return false;
    if (P.n >= P.cx.length) this._physGrow(P);
    const k = P.n++;
    P.idx[k] = j; P.slot.set(j, k); P.role[k] = role; P.stuck[k] = 0;
    this._physSync(S, k);
    S.participants.set(j, this.u.gen[j]);
    this.u.set_relax_request(j, 0);                       // Р19
    // ПРИБИТЬ ГВОЗДЯМИ СРАЗУ (найдено автором на Wacom, воспроизведено в лаборатории). Слот ребёнка — относительно
    // родителя; ресайз двигает центр родителя → мировые цели всех потомков едут за ним. Пин держит тело только в
    // кадре перекладки (фаза 2); между перекладками «стоит» умеет только instant. Замер: без этого запиненный
    // ребёнок уезжал на +50 при росте родителя на 100 без единой перекладки. Поэтому каждый запиненный участник
    // получает instant своей фактической коробкой в момент добавления, а не при первом касании. На up — сняться всем,
    // перекладка, пины удержат на факте, напряжение — стравит Director потом. Незапиненные потомки едут (Р16).
    if (role === 0 && P.role[k] !== 2) {
      const b4 = this._b4;
      const u = this.u;
      if (u.cls[j] === Graph.Universe.CLS.ROOM) { this._factWorldBox(j, b4); u.instant_set_node_place(j, b4[0], b4[1], b4[2], b4[3]); }
      else u.instant_set_node_place(j, P.cx[k], P.cy[k], P.ex[k] * 2, P.ey[k] * 2);
      this.stats.instantЗаписей++;
    }
    return true;
  };
  // координаты тела k из мира (факт) — при добавлении; дальше сессия ведёт свои центры сама
  Director.prototype._physSync = function (S, k) {
    const P = S.P, j = P.idx[k], u = this.u, b4 = this._b4 || (this._b4 = [0, 0, 0, 0]);
    if (u.cls[j] === Graph.Universe.CLS.ROOM) {
      // комната: центр — мировая позиция её тела (как в фазе 2), размер — коробка рамки (уже мировая)
      this._factWorldBox(j, b4);
      P.cx[k] = b4[0]; P.cy[k] = b4[1]; P.ex[k] = u.get_target_box_w(j) / 2; P.ey[k] = u.get_target_box_h(j) / 2;
      P.tx[k] = 0; P.ty[k] = 0;
    } else {
      // ОТОРВАННАЯ (замер хуком в сцене автора 15.10.2026): её место — ЦЕЛЬ, не факт. По факту
      // «прибить гвоздями» в _physAdd ставил ей цель = факт: факт ещё догонял цель — оторванная сдвигалась при начале
      // переноса ЛЮБОЙ ноды комнаты, и СОХРАНИТЬ записывал это как новое место. Остальным — как было (факт).
      if (u.detached && u.detached[j]) this._targetWorldBox(j, b4); else this._factWorldBox(j, b4);
      P.cx[k] = b4[0]; P.cy[k] = b4[1]; P.ex[k] = b4[2] / 2; P.ey[k] = b4[3] / 2;
      P.tx[k] = 0; P.ty[k] = 0;
    }
    if (!(P.ex[k] > 0 && P.ey[k] > 0)) P.role[k] = 2;
  };
  // заливка соседей: члены комнаты R (прямые), запиненные и видимые; вложенные комнаты — если в них есть пин
  Director.prototype._physFill = function (S) {
    const u = this.u, R = S.room, N = u.count, CLSR = Graph.Universe.CLS.ROOM;
    let added = 0;
    for (let j = 0; j < N; j++) {
      if (S.P.slot.has(j) || !(u.flags[j] & 1) || u.roomIdx[j] !== R) continue;
      if (u.cls[j] === CLSR) {
        if (!this._subtreeHasPin(j)) continue;
      } else {
        // оторванная — сосед сессии как запиненная: её толкает перенос чужой ноды
        if (u.is_bead(j)) continue;   // П-4: узелок без коллайдера — не ящик сессии, даже запиненный
        if (!(u.get_pin_weight(j) > 0) && !(u.detached && u.detached[j])) continue;
        if (!this.screenSizeIfVisible(j)) continue;
      }
      if (this._physAdd(S, j, 0)) added++;
    }
    return added;
  };
  Director.prototype._subtreeHasPin = function (room) {
    const u = this.u, N = u.count;
    for (let j = 0; j < N; j++) {
      if (!(u.flags[j] & 1) || !(u.get_pin_weight(j) > 0) || u.is_bead(j)) continue;   // П-4: пин узелка комнату не держит
      let cur = u.roomIdx[j], g = 0;
      while (cur >= 0 && g++ < 32) { if (cur === room) return true; cur = u.roomIdx[cur]; }
    }
    return false;
  };
  // В одной комнате все управляемые коробки уже известны до первого контакта.
  Director.prototype._physStep = function (S) {
    const CFG = this.cfg;
    const P = S.P, BP = Graph.Boxes;
    for (const b of S.held) {
      const k = P.slot.get(b.i), [x, y, w, h] = b.box;
      P.cx[k] = x; P.cy[k] = y; P.ex[k] = w / 2; P.ey[k] = h / 2;
    }
    if (!BP || P.n < 2) return 0;
    P.stuck.fill(0, 0, P.n);
    const snapX = P._snapX && P._snapX.length >= P.n ? P._snapX : (P._snapX = new Float64Array(P.cx.length));
    const snapY = P._snapY && P._snapY.length >= P.n ? P._snapY : (P._snapY = new Float64Array(P.cx.length));
    for (let k = 0; k < P.n; k++) {
      const j = P.idx[k];
      if (!(this.u.flags[j] & 1) || S.participants.get(j) !== this.u.gen[j]) P.role[k] = 2;
      snapX[k] = P.cx[k]; snapY[k] = P.cy[k];
    }
    const opts = P._gestureOpts || (P._gestureOpts = {});
    opts.budget = BP.begin(P, CFG);
    opts.drivenPairSplit = CFG.boxDrivenPairSplit !== false;
    opts.stuckPushesDriven = CFG.boxStuckPushesDriven !== false;
    const outer = BP.limit(CFG.gesturePhysOuter, 32);
    let it = 0;
    while (it < outer) {
      it++;
      const r = BP.step(P, opts);
      if (!r.complete || !r.moved || !r.overlapping) break;
    }
    // Удерживаемые тела уже опубликованы. Из физики берём только сдвиги соседей.
    let moved = 0;
    const u = this.u, CLSR = Graph.Universe.CLS.ROOM;
    for (let k = 0; k < P.n; k++) {
      if (P.role[k] !== 0) continue;
      const dx = P.cx[k] - snapX[k], dy = P.cy[k] - snapY[k];
      if (Math.abs(dx) < 1e-6 && Math.abs(dy) < 1e-6) continue;
      const j = P.idx[k];
      if (u.cls[j] === CLSR) {
        // тело комнаты: мировой центр его логической коробки = центр рамки + запомненный сдвиг; размер — текущий
        const b4 = this._b4; this._factWorldBox(j, b4);
        u.instant_set_node_place(j, P.cx[k] + P.tx[k], P.cy[k] + P.ty[k], b4[2], b4[3]);
      } else {
        u.instant_set_node_place(j, P.cx[k], P.cy[k], P.ex[k] * 2, P.ey[k] * 2);
      }
      this.stats.instantЗаписей++; moved++;
    }
    this.stats.толчков += moved; this.stats.физИтераций += it;
    return moved;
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
      if (b.confirm && b.resize) this.onResizeEnd?.(...b.resize);
    }
  };

  Director.prototype._relayout = function (b) {
    if (!this._alive(b) || (!b.resize && this.cfg.relayoutOnContentClick === false)) return;
    this._reorderRootsIfNeeded(b.i);
    this.d.aligner.resized(b.i);
    this.stats.перекладокЗапрошено++;
  };

  // Освобождаем только вышедших из общего расчёта. Переход между
  // управляемым телом и соседом не выключает instant даже на один такт.
  Director.prototype._release = function (i, gen) {
    if (this.u.gen[i] !== gen || this.bodyFor(i)) return;
    const group = this.rooms.get(this.u.roomIdx[i]);
    if (group?.participants.get(i) !== gen) this.u.instant_reset_node_place(i);
  };

  Director.prototype._finish = function () {
    const bodies = this.bodies, rooms = this.rooms;
    this.grabs.clear();
    this.bodies = new Map();
    this.rooms = new Map();
    for (const b of bodies.values()) {
      this._release(b.i, b.gen);
      this._relayout(b);
    }
    for (const group of rooms.values()) for (const [i, gen] of group.participants) {
      if (!bodies.has(i)) this._release(i, gen);
    }
  };

  Director.prototype._applyGrabs = function () {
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
    this.rooms = new Map();
    for (const [room, held] of groups) {
      if (!held.some(b => b.resize)) continue;
      let group = previous.get(room);
      const rebuild = !group || group.held.length !== held.length || held.some((b, k) => group.held[k] !== b);
      if (rebuild) {
        group = { room, held, participants: new Map() };
        this._physOpen(group);
      } else if (cameraChanged) this._physFill(group);
      this.rooms.set(room, group);
      if (rebuild || cameraChanged || held.some(b => b.changed)) this._physStep(group);
    }
    for (const [r, group] of previous) {
      if (this.rooms.get(r) === group) continue;
      for (const [i, gen] of group.participants) this._release(i, gen);
    }
    for (const b of finished) {
      if (!previous.get(u.roomIdx[b.i])?.participants.has(b.i)) this._release(b.i, b.gen);
      this._relayout(b);
    }
  };

  // ПЕРЕСТАНОВКА КОРНЕВЫХ ПО МЕСТУ. Порядок стопки — явное состояние (u.rootOrder), меняется СОБЫТИЕМ, не каждый кадр:
  // после жеста над нодой, если целевой верх рамки её корневой комнаты оказался выше/ниже соседей по стопке, комната
  // переставляется в списке; перекладка следом кладёт стопку по новому порядку. Ключ — целевой верх (anchor + frame_ly):
  // где комната БУДЕТ, а не где факт-рамка сейчас (она едет пружиной). В момент up рамка ещё старая (reframe — в кадре
  // перекладки), поэтому верх берём как min(целевой верх рамки, целевой верх самой ноды).
  Director.prototype._reorderRootsIfNeeded = function (i) {
    const u = this.u, d = this.d, M = Graph.math;
    if (!u.root_order_move || !d.rootRoomsOrdered) return false;
    let r = u.roomIdx[i], g = 0; while (r >= 0 && u.roomIdx[r] >= 0 && g++ < 32) r = u.roomIdx[r];
    if (r < 0) return false;
    const ord = d.rootRoomsOrdered().slice();
    const V = this.cfg.layoutOrientation === 'v';   // П-5: ключ — начало рамки по ГЛАВНОЙ оси стопки
    const top = V ? (x) => u.get_target_anchor_x(x) + u.get_target_frame_lx(x) : (x) => u.get_target_anchor_y(x) + u.get_target_frame_ly(x);
    const a = this._s2; M.localTargetToWorld(u, i, a);
    const s = this._w2; M.localToWorldSize(u, i, u.get_target_size_w(i), u.get_target_size_h(i), s);
    const myTop = Math.min(top(r), V ? a[0] - s[0] / 2 : a[1] - s[1] / 2);
    let pos = 0;
    for (let q = 0; q < ord.length; q++) { if (ord[q] === r) continue; if (top(ord[q]) < myTop) pos++; }
    if (u.get_root_order().length !== ord.length) u.set_root_order(ord);
    const moved = u.root_order_move(r, pos);
    if (moved) this.stats.перестановокКомнат = (this.stats.перестановокКомнат | 0) + 1;
    return moved;
  };

  // ═══════════════════════════ TICK ═══════════════════════════
  // До применения команд и расчёта целей. Автопины стоят на время жеста.
  Director.prototype.tick = function (dt) {
    const CFG = this.cfg;
    if (this.grabs.size || this.bodies.size || this.rooms.size) {
      this._applyGrabs();
      this._rememberCamera();
      return;
    }
    if (CFG.directorAutoPins === false) { this._rememberCamera(); return; }   // П15: ручной режим отладки
    const t0 = performance.now();
    this._pinsAndRates(dt);
    this.stats.tickMs = performance.now() - t0;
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
    let prioRoot = -1;
    const pbI = u.get_priority_body ? u.get_priority_body() : -1;
    { if (pbI >= 0) { let r = u.roomIdx[pbI], g = 0; while (r >= 0 && u.roomIdx[r] >= 0 && g++ < 32) r = u.roomIdx[r]; prioRoot = r; } }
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
    // ФОКУС В СОДЕРЖИМОМ (решение автора): нода, в которой работает пользователь, не стравливается —
    // запрос этого тика снимается той же дверью, что в down (Р19). Приоритет ставит слой ввода (set_priority_body).
    if (this.focusBody >= 0 && (u.flags[this.focusBody] & 1)) u.set_relax_request(this.focusBody, 0);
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
