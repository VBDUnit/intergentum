// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Вторая стабилизация. W хранит мировые цели и отдельные смещения центров
   рамок. L — проба одного уровня в мире. Демиург владеет скоупами и рамками,
   Boxes — контактами. До scatter вселенная доступна только для чтения. */
(function (Graph) {
  'use strict';
  const M = Graph.math, BP = Graph.Boxes, U = Graph.Universe, ROOM = U.CLS.ROOM;
  const point = [0, 0], size = [0, 0], frame = [0, 0, 0, 0];

  // Общая часть потребителей Boxes. Поле на ленту, рост только по ёмкости.
  function fields(t, Type, names) {
    for (const name of names.split(' ')) t[name] = new Type(t.cap);
  }
  // Задаём поля рабочих наборов сразу. Динамическое добавление десятков
  // свойств превращает частые обращения к лентам в поиск по словарю.
  function level(owner, n) {
    const prev = owner.level;
    if (prev && prev.cap >= n) { prev.n = n; return prev; }
    const cap = BP.capacity(n), D = Float64Array, I = Int32Array, B = Uint8Array;
    const t = owner.level = {
      n, cap, opts: {}, cx: new D(cap), cy: new D(cap), ex: new D(cap), ey: new D(cap),
      tx: new D(cap), ty: new D(cap), x0: new D(cap), y0: new D(cap),
      snapX: new D(cap), snapY: new D(cap), bestX: new D(cap), bestY: new D(cap),
      refX: new D(cap), refY: new D(cap), slotX: new D(cap), slotY: new D(cap),
      idx: new I(cap), parent: new I(cap), role: new B(cap), prio: new B(cap),
      hold: new B(cap), fixed: new B(cap), stuck: new B(cap), sourceContact: new B(cap),
      skipPair: null, strict: null, scale: 1, weight: 0, distance: 0, moved: false,
      _grid: null, _scan: null, _pairs: null, _contact: null, _result: null,
      _sx: null, _sy: null, _tx: null, _ty: null, _active: null, _touch: null, _jam: null
    };
    return t;
  }
  function configure(t, cfg, budget, independent = false) {
    const o = t.opts;
    o.drivenPairSplit = cfg.boxDrivenPairSplit !== false;
    o.stuckPushesDriven = cfg.boxStuckPushesDriven !== false;
    o.budget = budget;
    // Автоматические фазы оценивают цель, пины и всю ветвь у себя.
    o.independent = independent;
    o.emergency = o.axis = o.settleOnSplit = false;
    t.stuck.fill(0, 0, t.n);
  }
  function box(u, i, out) {
    const w = u.get_target_box_w(i), h = u.get_target_box_h(i);
    if (u.cls[i] === ROOM) { out[0] = w; out[1] = h; }
    else M.localToWorldSize(u, i, w, h, out);
    if ((u.flags[i] & U.F_FLOAT) || u.is_bead(i) || w === 0 || h === 0) return 2;
    return 0; // Некорректные числа физического тела обнаружит Boxes.
  }
  function scale(u, r) { return u.roomIdx[r] < 0 ? 1 : M.getWorldScale(u, r) * .5; }
  function copy(t, x, y, toX, toY) {
    for (let j = 0; j < t.n; j++) { toX[j] = x[j]; toY[j] = y[j]; }
  }
  // cx до прохода = начало + собственный сдвиг. Родитель уже получил
  // полное смещение. Абсолютное удержание разрывает цепочку, дети видят
  // действительное движение удерживаемого тела. Порядок задаёт parentOrder.
  function inherit(t, carry) {
    let changed = false;
    for (let j = 0; j < t.n; j++) {
      const p = t.parent[j];
      const x = t.cx[j], y = t.cy[j];
      if (t.hold[j]) { t.cx[j] = t.refX[j]; t.cy[j] = t.refY[j]; }
      else if (carry && p >= 0 && !t.fixed[j]) {
        t.cx[j] += t.cx[p] - t.snapX[p]; t.cy[j] += t.cy[p] - t.snapY[p];
      }
      if (x !== t.cx[j] || y !== t.cy[j]) changed = true;
    }
    return changed;
  }
  function weight(cfg) {
    const k = cfg.stab2AreaWeight;
    return Number.isFinite(k) && k >= 0 ? k : .01;
  }
  function quality(distance, area, scale, k) { return distance + k * (area / scale); }
  Graph.RoomPhysics = { fields, level, configure, box, scale, copy, inherit, weight, quality };

  function world(u) {
    const prev = u._stabWorld;
    if (prev && prev.cap >= u.count) return prev;
    const cap = BP.capacity(u.count), D = Float64Array, I = Int32Array, B = Uint8Array;
    return u._stabWorld = {
      cap, n: 0, before: {}, after: {}, level: prev && prev.level,
      cx: new D(cap), cy: new D(cap), ex: new D(cap), ey: new D(cap),
      tx: new D(cap), ty: new D(cap), origX: new D(cap), origY: new D(cap),
      ox: new D(cap), oy: new D(cap), slotX: new D(cap), slotY: new D(cap),
      weight: new D(cap), pullX: new D(cap), pullY: new D(cap),
      idx: new I(cap), parent: new I(cap), depth: new I(cap), room: new I(cap), slot: new I(cap),
      rooms: new I(cap), head: new I(cap), next: new I(cap), count: new I(cap), lslot: new I(cap), end: new I(cap),
      role: new B(cap), hold: new B(cap), prio: new B(cap), isRoom: new B(cap),
      active: new B(cap), pinned: new B(cap), rigid: new B(cap), changed: new B(cap),
      sourceContact: new B(cap), lstuck: new B(cap), lrole: new Int8Array(cap),
      moved: false, nRooms: 0, pins: 0, held: 0, cards: 0, beads: 0, maxDepth: 0
    };
  }
  function gather(u, laid) {
    const w = world(u);
    const order = u.parentOrder(), n = w.n = u._orderN;
    w.nRooms = w.pins = w.held = w.cards = w.beads = w.maxDepth = 0;
    w.slot.fill(-1, 0, u.count);
    w.head.fill(-1, 0, n); w.count.fill(0, 0, n);
    w.active.fill(0, 0, n); w.pinned.fill(0, 0, n); w.changed.fill(0, 0, n);
    w.lrole.fill(-1, 0, n); w.lstuck.fill(0, 0, n);
    const pb = u.get_priority_body();
    for (let k = 0; k < n; k++) {
      const i = order[k], p = u.parentIdx[i], r = u.roomIdx[i], room = u.cls[i] === ROOM;
      w.idx[k] = i; w.slot[i] = k; w.end[k] = k + 1;
      w.parent[k] = p >= 0 ? w.slot[p] : -1;
      w.depth[k] = w.parent[k] < 0 ? 0 : w.depth[w.parent[k]] + 1;
      w.maxDepth = Math.max(w.maxDepth, w.depth[k]);
      w.room[k] = r >= 0 ? w.slot[r] : -1;
      w.isRoom[k] = room ? 1 : 0;
      w.ox[k] = w.oy[k] = 0;
      const parent = w.parent[k];
      if (parent >= 0) M.localTargetToWorld(u, i, point, w.cx[parent], w.cy[parent]);
      else M.localTargetToWorld(u, i, point);
      w.origX[k] = w.cx[k] = point[0]; w.origY[k] = w.cy[k] = point[1];
      const skip = box(u, i, size);
      w.ex[k] = size[0] * .5; w.ey[k] = size[1] * .5;
      const pin = u.get_pin_weight(i), fixed = u.detached[i] || u.instant_get_node_place(i);
      w.rigid[k] = fixed ? 1 : 0;
      w.role[k] = skip || (fixed ? 3 : pin > 0 ? 1 : 0);
      w.prio[k] = i === pb ? 1 : 0;
      w.hold[k] = pin > 0 && !fixed && u.is_bead(i) && !(u.flags[i] & U.F_FLOAT) ? 1 : 0;
      w.held += w.hold[k];
      if (room) {
        w.rooms[w.nRooms++] = k;
        if (!laid || laid.forest) w.active[k] = 1;
      } else if (u.is_bead(i)) w.beads++;
      else w.cards++;
      const realPin = !skip && !room && pin > 0;
      if (realPin) w.pins++;
      if (realPin || w.hold[k]) M.getWorldPos(u, i, point);
      w.tx[k] = point[0]; w.ty[k] = point[1];
      w.weight[k] = realPin ? pin : 0;
      w.pullX[k] = realPin ? pin * (point[0] - w.cx[k]) : 0;
      w.pullY[k] = realPin ? pin * (point[1] - w.cy[k]) : 0;
    }
    if (laid && !laid.forest) for (let z = 0; z < laid.islands.length; z++) {
      const k = w.slot[laid.islands[z]];
      if (k >= 0 && k < n) w.active[k] = 1;
    }
    // Обратный обход одновременно строит списки прямых членов и суммирует
    // голос каждого пина в каждой охватывающей комнате ровно один раз.
    for (let k = n - 1; k >= 0; k--) {
      const r = w.room[k];
      if (w.parent[k] >= 0) w.end[w.parent[k]] = Math.max(w.end[w.parent[k]], w.end[k]);
      if (r < 0) continue;
      w.next[k] = w.head[r]; w.head[r] = k; w.count[r]++;
      w.weight[r] += w.weight[k]; w.pullX[r] += w.pullX[k]; w.pullY[r] += w.pullY[k];
      if (w.weight[k] || w.hold[k] || w.pinned[k]) w.pinned[r] = 1;
      // Отрыв и ручное место защищают весь путь до корня комнаты.
      // Иначе перенос внешней рамки сместит точку после проверки.
      if (w.rigid[k]) w.rigid[r] = 1;
      if (w.pinned[r] || w.active[k] || w.rigid[r]) w.active[r] = 1;
    }
    return w;
  }

  function bounds(u, r, left, top, right, bottom, out) {
    const pads = Graph.framePads(u.cfg), s = scale(u, r);
    out[0] = left - pads.L * s; out[1] = top - pads.T * s;
    out[2] = right - left + pads.L * s + pads.R * s;
    out[3] = bottom - top + pads.T * s + pads.B * s;
    return out;
  }
  // Пересчёт рамки меняет её центр относительно текущего начала координат.
  // В этой операции ни одно тело в комнате не едет вместе с её центром.
  function reframe(u, w, r) {
    if (u.cfg.reframeAfterStab === false || w.room[r] < 0) return false;
    let left = Infinity, top = Infinity, right = -Infinity, bottom = -Infinity;
    for (let k = w.head[r]; k >= 0; k = w.next[k]) {
      if (w.role[k] === 2) continue;
      const x = w.cx[k] + w.ox[k], y = w.cy[k] + w.oy[k];
      left = Math.min(left, x - w.ex[k]); top = Math.min(top, y - w.ey[k]);
      right = Math.max(right, x + w.ex[k]); bottom = Math.max(bottom, y + w.ey[k]);
    }
    if (left === Infinity) return false;
    bounds(u, w.idx[r], left, top, right, bottom, frame);
    const ex = Math.fround(frame[2]) / 2, ey = Math.fround(frame[3]) / 2;
    const dx = frame[0] + frame[2] / 2 - w.cx[r], dy = frame[1] + frame[3] / 2 - w.cy[r];
    const change = Math.max(Math.abs(ex - w.ex[r]), Math.abs(ey - w.ey[r]),
      Math.abs(dx - w.ox[r]), Math.abs(dy - w.oy[r]));
    w.ox[r] = dx; w.oy[r] = dy; w.ex[r] = ex; w.ey[r] = ey;
    return change;
  }
  function parentOnly(i, j) { return this.family[i] !== this.family[j]; }
  function passPins(i, j) {
    return (this.role[i] === 1 && this.role[j] === 1 && !(this.prio[i] || this.prio[j])) ||
           (this.strict && this.strict(i, j));
  }
  function buildLevel(u, w, r, up) {
    const n = w.count[r], l = level(w, n);
    if (!l.w || l.w.length < n) {
      fields(l, Int32Array, 'w family');
      fields(l, Float64Array, 'searchX searchY conflictX conflictY');
    }
    l.scale = scale(u, w.idx[r]);
    l.strict = u.cfg.stab2PairScope === 'parent' ? parentOnly : null;
    l.skipPair = l.strict;
    let j = 0;
    for (let k = w.head[r]; k >= 0; k = w.next[k], j++) {
      l.idx[j] = w.idx[k]; l.w[j] = k; w.lslot[k] = j;
      const p = l.family[j] = w.parent[k];
      l.parent[j] = p >= 0 && w.room[p] === r ? w.lslot[p] : -1;
      l.cx[j] = l.x0[j] = w.cx[k] + w.ox[k]; l.cy[j] = l.y0[j] = w.cy[k] + w.oy[k];
      l.ex[j] = w.ex[k]; l.ey[j] = w.ey[k];
      l.hold[j] = w.hold[k]; l.prio[j] = w.prio[k];
      let role = w.role[k], x = w.tx[k], y = w.ty[k];
      if (w.isRoom[k] && role !== 2 && role !== 3) {
        role = w.rigid[k] || (up && w.pinned[k]) ? 3 : w.pinned[k] ? 1 : 0;
        const mass = w.weight[k];
        x = l.cx[j] + (mass ? w.pullX[k] / mass : 0);
        y = l.cy[j] + (mass ? w.pullY[k] / mass : 0);
      }
      l.tx[j] = l.refX[j] = x; l.ty[j] = l.refY[j] = y;
      l.role[j] = role;
      l.fixed[j] = role === 3 || w.rigid[k] || (u.flags[l.idx[j]] & U.F_FLOAT) ? 1 : 0;
    }
    return l;
  }

  // У поиска и у результата разные критерии. Поиск может подойти к пину
  // через занятую область. Публиковать такой слепок поверх чистого нельзя.
  function remember(l, s, initial) {
    let d = 0, held = 0, correction = 0, changed = false, foreign = false;
    for (let j = 0; j < l.n; j++) {
      const dx = l.cx[j] - l.refX[j], dy = l.cy[j] - l.refY[j];
      if (l.role[j] === 1) d += BP.length2D(dx, dy);
      if (l.hold[j]) held += BP.length2D(dx, dy);
      const p = l.parent[j];
      if (p >= 0 && !l.fixed[j] && !l.hold[j]) {
        correction += Math.abs(l.cx[j] - l.x0[j] - (l.cx[p] - l.x0[p])) +
                      Math.abs(l.cy[j] - l.y0[j] - (l.cy[p] - l.y0[p]));
      }
      if (!initial && (l.cx[j] !== l.snapX[j] || l.cy[j] !== l.snapY[j])) changed = true;
      if (initial) l.sourceContact[j] = l._contact[j];
      else if (l._contact[j] && !l.sourceContact[j]) foreign = true;
    }
    const q = quality(d, s.area, l.scale, l.weight);
    if (!Number.isFinite(q + held + correction)) return false;
    l.distance = d; l.moved = changed;
    if (initial || q < l.searchQ || (q === l.searchQ && held < l.searchHeld)) {
      l.searchQ = q; l.searchHeld = held;
      copy(l, l.cx, l.cy, l.searchX, l.searchY);
    }
    // Поиск затора идёт по Q. Лучшее принимаемое положение ниже
    // хранится независимо, с приоритетом минимальной площади.
    if (s.overlapping && (q < l.conflictQ || (q === l.conflictQ && s.depth < l.conflictDepth))) {
      l.conflictQ = q; l.conflictDepth = s.depth;
      copy(l, l.cx, l.cy, l.conflictX, l.conflictY);
    }
    if (initial || (!foreign && (s.area < l.bestArea || (s.area === l.bestArea &&
        (q < l.bestQ || (q === l.bestQ && (held < l.bestHeld ||
          (held === l.bestHeld && correction < l.bestCorrection)))))))) {
      l.bestArea = s.area; l.bestQ = q; l.bestHeld = held; l.bestCorrection = correction;
      copy(l, l.cx, l.cy, l.bestX, l.bestY);
    }
    return true;
  }
  function note(st, r) {
    st.активноеМножество = Math.max(st.активноеМножество, r.active);
    st.итераций += r.iters; st.толчков += r.pushes; st.блокировок += r.locks;
    st.знакНеверен += r.signFlips;
    if (r.rolled !== 'нет') st.откатов++;
  }
  function runLevel(l, cfg, b, st, fin, max) {
    const o = l.opts, plateau = BP.limit(cfg.stab2PlateauSteps, 16, 256);
    const eps = Math.max(0, cfg.stab2PlateauEps), ideal = Math.max(0, cfg.stab2Ideal);
    let ref = l.searchQ, noGain = 0;
    o.settleOnSplit = fin;
    l.stuck.fill(0, 0, l.n);
    l.skipPair = !fin && cfg.stab2PinsPassPins ? passPins : l.strict;
    for (let it = 0; it < max; it++) {
      if (!BP.spend(b, 7 * l.n)) return 'budget';
      copy(l, l.cx, l.cy, l.snapX, l.snapY);
      const r = BP.step(l, o);
      st.внешних++; if (fin) st.шаговФинал++;
      note(st, r);
      if (!r.complete) return r.stop;
      // Полный шаг. После первичного переноса окончательная коррекция
      // меняет относительные слоты в мире, в том числе у детей узелка.
      const inherited = inherit(l, !fin && cfg.stab2CarryKids !== false);
      let s = r;
      if (inherited || l.skipPair !== l.strict) {
        const previous = l.skipPair;
        l.skipPair = l.strict;
        s = BP.inspect(l, b);
        l.skipPair = previous;
      }
      if (!s.complete) return s.stop;
      if (!remember(l, s, false)) return 'geometry';
      if (inherited) st.площадьПереноса = Math.max(st.площадьПереноса, s.area);
      if (s.overlapping && (r.rolled !== 'нет' || !l.moved)) return 'blocked';
      if (!s.overlapping && (fin || l.distance <= ideal)) return fin ? 'clear' : 'ideal';
      if (!l.moved) return 'quiet';
      if (l.searchQ < ref - eps) { ref = l.searchQ; noGain = 0; }
      else if (++noGain >= plateau) { st.плато++; return 'plateau'; }
    }
    return 'limit';
  }
  function emergency(l, b, st, max) {
    const o = l.opts;
    o.emergency = true; o.settleOnSplit = false; o.axis = false;
    l.skipPair = l.strict;
    copy(l, l.conflictX, l.conflictY, l.cx, l.cy);
    let area = Infinity, depth = Infinity;
    for (let it = 0; it < max; it++) {
      if (!BP.spend(b, 6 * l.n)) return 'budget';
      copy(l, l.cx, l.cy, l.snapX, l.snapY);
      const r = BP.step(l, o);
      st.внешних++; st.шаговФинал++; st.аварийных++;
      note(st, r);
      if (!r.complete) return r.stop;
      if (!remember(l, r, false)) return 'geometry';
      if (!r.overlapping) return 'clear';
      if (!r.moved || r.area > area || (r.area === area && r.depth >= depth)) {
        if (o.axis || (!r.pushes && !l.bestArea)) return 'blocked';
        o.axis = true;
        if (l.bestArea) copy(l, l.bestX, l.bestY, l.cx, l.cy);
        else copy(l, l.conflictX, l.conflictY, l.cx, l.cy);
      }
      area = r.area; depth = r.depth;
    }
    return 'limit';
  }
  function limited(why) {
    return why === 'budget' || why === 'geometry' || why === 'cap' || why === 'pairs';
  }
  function solveLevel(u, w, r, up, b, st) {
    const cfg = u.cfg, n = w.count[r];
    if (!n) return true;
    if (!BP.spend(b, 11 * n)) { st.причина = 'budget'; return false; }
    const l = buildLevel(u, w, r, up);
    configure(l, cfg, b);
    l.weight = weight(cfg); l.conflictQ = Infinity;
    const input = BP.inspect(l, b);
    if (!input.complete || !remember(l, input, true)) { st.причина = input.complete ? 'geometry' : input.stop; return false; }
    const start = input.area;
    if (up) st.уровнейПодъём++; else st.уровнейСпуск++;
    st.телВУровнеМакс = Math.max(st.телВУровнеМакс, n);
    if (!input.overlapping && !l.distance && !l.bestHeld) return true;
    const finalMax = BP.limit(cfg.stab2FinalOuter, 64);
    const reserve = Math.min(BP.limit(cfg.stab2Emergency, 16, 64), finalMax);
    const floor = b.floor;
    b.floor = Math.max(floor, b.reserve);
    let why = runLevel(l, cfg, b, st, false, BP.limit(cfg.stab2Outer, 256));
    if (why !== 'blocked' && !limited(why) && (l.bestArea || l.bestHeld || l.searchQ < l.bestQ)) {
      // При удержании узелков чистый вход — резерв. Сам перенос мог
      // образовать конфликт при D=0, его ещё нужно разрешить.
      const hold = l.bestHeld > 0 && l.conflictQ < Infinity;
      copy(l, hold ? l.conflictX : l.searchX, hold ? l.conflictY : l.searchY, l.cx, l.cy);
      copy(l, l.cx, l.cy, l.tx, l.ty);
      why = runLevel(l, cfg, b, st, true, finalMax - reserve);
    }
    b.floor = floor;
    if (l.conflictQ < Infinity && (l.bestArea || l.bestHeld || why === 'blocked') && reserve) {
      why = emergency(l, b, st, reserve);
    }
    if (limited(why) || st.причина === 'empty' || l.bestArea) st.причина = why;
    if (cfg.stab2DebugLevels && st.уровни.length < 64) {
      st.уровни.push({ комната: w.idx[r], вверх: up, тел: n, выход: why, площадьДо: start,
        площадьПосле: l.bestArea, оценка: l.bestQ });
    }
    // Уровень публикуется в W целиком. Зарезервировать все переносы комнат
    // до первой записи. Поддерево в DFS непрерывно.
    let moved = 0;
    for (let j = 0; j < n; j++) {
      const k = l.w[j];
      if (w.isRoom[k] && (l.bestX[j] !== l.x0[j] || l.bestY[j] !== l.y0[j])) moved += w.end[k] - k - 1;
    }
    if (!BP.spend(b, moved)) { st.причина = 'budget'; return false; }
    for (let j = 0; j < n; j++) {
      const k = l.w[j], dx = l.bestX[j] - l.x0[j], dy = l.bestY[j] - l.y0[j];
      w.lrole[k] = l.role[j]; w.lstuck[k] = l.stuck[j]; st.влипло += l.stuck[j];
      if (!dx && !dy) continue;
      w.cx[k] += dx; w.cy[k] += dy; w.moved = true;
      if (!w.isRoom[k]) continue;
      for (let c = k + 1; c < w.end[k]; c++) {
        w.cx[c] += dx; w.cy[c] += dy;
        if (w.isRoom[c]) { w.pullX[c] -= w.weight[c] * dx; w.pullY[c] -= w.weight[c] * dy; }
      }
    }
    return true;
  }

  // Число, которое реально останется в Float32-слоте после изменения родителя.
  // Округление происходит до последней проверки, без пробных записей в мир.
  function project(u, w) {
    for (let k = 0; k < w.n; k++) {
      const i = w.idx[k], p = w.parent[k];
      const px = p < 0 ? 0 : w.cx[p], py = p < 0 ? 0 : w.cy[p];
      M.worldTargetToLocal(u, i, w.cx[k], w.cy[k], point, px, py);
      w.slotX[k] = Math.fround(point[0]); w.slotY[k] = Math.fround(point[1]);
      w.cx[k] = px + w.slotX[k]; w.cy[k] = py + w.slotY[k];
      if (!Number.isFinite(w.cx[k]) || !Number.isFinite(w.cy[k])) return false;
    }
    return true;
  }
  function scatter(u, force) {
    u.check_target_scope();
    const w = u._stabWorld, st = statsOf(u);
    if (!w || !project(u, w)) return false;
    return publish(u, w, st, force);
  }
  function publish(u, w, st, force) {
    for (let k = 0; k < w.n; k++) {
      const i = w.idx[k], root = w.parent[k] < 0;
      const x = w.slotX[k], y = w.slotY[k];
      const dx = x - (root ? u.get_target_anchor_x(i) : u.get_target_slot_x(i));
      const dy = y - (root ? u.get_target_anchor_y(i) : u.get_target_slot_y(i));
      if (!dx && !dy && !force) continue;
      if (root) u.set_target_anchor(i, x, y);
      else u.set_target_slot(i, x, y);
      st.записей++;
      const delta = Math.max(Math.abs(dx), Math.abs(dy));
      if (delta > st.невязкаСлот) { st.невязкаСлот = delta; st.ктоСлот = i; }
    }
    return true;
  }
  function measure(u) {
    let sum = 0, worst = 0, who = -1, count = 0;
    for (let i = 0; i < u.count; i++) {
      if (!(u.flags[i] & 1) || !u.get_pin_weight(i) || u.is_bead(i) || u.cls[i] === ROOM) continue;
      M.localTargetToWorld(u, i, point); M.getWorldPos(u, i, size);
      const d = BP.length2D(point[0] - size[0], point[1] - size[1]);
      sum += d; count++;
      if (d > worst) { worst = d; who = i; }
    }
    return { сумма: sum, пинов: count, худший: worst, кто: who };
  }
  function evaluate(u, w, b, result, input) {
    result.d = result.area = result.p = result.depth = result.worst = result.hold = 0;
    result.who = result.a = result.b = -1;
    result.foreign = false;
    if (!BP.spend(b, w.n * 4)) return 'budget';
    for (let k = 0; k < w.n; k++) {
      if (!w.hold[k] && !(w.weight[k] && !w.isRoom[k])) continue;
      const d = BP.length2D(w.cx[k] - w.tx[k], w.cy[k] - w.ty[k]);
      if (w.hold[k]) result.hold += d;
      else {
        result.d += d;
        if (d > result.worst) { result.worst = d; result.who = w.idx[k]; }
      }
    }
    for (let z = w.nRooms - 1; z >= 0; z--) {
      const r = w.rooms[z];
      reframe(u, w, r);
      if (!w.active[r] || w.count[r] < 1) continue;
      const l = buildLevel(u, w, r, false), s = BP.inspect(l, b);
      if (!s.complete) return s.stop;
      result.area += s.area; result.p += s.area / l.scale;
      if (s.depth > result.depth) {
        result.depth = s.depth; result.a = l.idx[s.first]; result.b = l.idx[s.second];
      }
      for (let j = 0; j < l.n; j++) {
        const k = l.w[j];
        if (input) w.sourceContact[k] = l._contact[j];
        else if (l._contact[j] && !w.sourceContact[k]) result.foreign = true;
      }
    }
    result.q = result.d + weight(u.cfg) * result.p;
    return Number.isFinite(result.q + result.hold) ? '' : 'geometry';
  }
  function statsOf(u) {
    return u.stats.stab2 || (u.stats.stab2 = { такты: 0, откатПоМере: 0, пустых: 0, мсМакс: 0 });
  }
  function resetStats(u) {
    const s = statsOf(u);
    s.тел = s.карточек = s.узелков = s.комнат = s.пинов = s.удержано = s.ведомых = 0;
    s.внешних = s.итераций = s.толчков = s.знакНеверен = s.влипло = s.откатов = s.блокировок = 0;
    s.уровнейСпуск = s.уровнейПодъём = s.плато = s.активноеМножество = s.активныхКомнат = 0;
    s.шаговФинал = s.аварийных = s.телВУровнеМакс = s.шаговВсего = s.максГлубина = 0;
    s.записей = s.сдвинулоСлот = s.невязкаСлот = s.невязкаМир = s.максСдвигЦели = 0;
    s.ктоСлот = s.ктоМир = s.ктоХудший = s.параА = s.параБ = -1;
    s.мераДо = s.мераПосле = s.худшийПинДо = s.худшийПинПосле = 0;
    s.площадьДо = s.площадьПосле = s.площадьПереноса = s.глубина = s.штраф = s.оценка = 0;
    s.проверено = false; s.причина = 'empty'; s.выбор = 'input'; s.уровни = null;
    s.мсТакта = s.посещений = s.сеток = s.проверок = s.крупных = s.пул = s.остаток = 0;
    return s;
  }
  function solve(u, w, b, st) {
    const cfg = u.cfg, before = w.before, after = w.after;
    w.moved = false;
    for (let z = 0; z < w.nRooms; z++) if (w.active[w.rooms[z]]) st.активныхКомнат++;
    const fail = evaluate(u, w, b, before, true);
    if (fail) { st.причина = fail; st.площадьДо = st.площадьПосле = null; return; }
    st.мераДо = before.d; st.худшийПинДо = before.worst; st.площадьДо = before.area;
    st.проверено = true;
    // Зарезервировать последнюю проекцию и контроль. Исчерпание резерва
    // при более плотном результате также безопасно: вход ещё не тронут.
    const check = b.total - b.left + w.n * 4;
    b.floor = Math.min(b.left, check);
    let ok = true;
    if (st.удержано || before.area || before.d) {
      for (let z = 0; z < w.nRooms; z++) {
        const r = w.rooms[z];
        if (w.active[r] && !solveLevel(u, w, r, false, b, st)) { ok = false; break; }
      }
      // Один подъём. Даже малое изменение любой границы требует измерения.
      for (let z = w.nRooms - 1; ok && z >= 0; z--) {
        const r = w.rooms[z];
        if (!w.active[r]) continue;
        if (w.changed[r] && !solveLevel(u, w, r, true, b, st)) { ok = false; break; }
        if (reframe(u, w, r)) w.changed[w.room[r]] = 1;
      }
    }
    b.floor = 0;
    let chosen = before;
    if (w.moved) {
      const incomplete = !project(u, w) ? 'geometry' : evaluate(u, w, b, after, false);
      if (incomplete) st.причина = incomplete;
      if (!incomplete && !after.foreign && (after.p < before.p ||
          (after.p === before.p && (after.q < before.q || (after.q === before.q && after.hold <= before.hold))))) {
        chosen = after; st.выбор = 'candidate';
        publish(u, w, st, false);
        // Слоты уже записаны. Их рабочие ленты теперь хранят прочитанные
        // обратно мировые точки. Родитель проверяется один раз на всё поддерево.
        for (let k = 0; k < w.n; k++) {
          const i = w.idx[k], p = w.parent[k];
          if (p < 0) M.localTargetToWorld(u, i, point);
          else M.localTargetToWorld(u, i, point, w.slotX[p], w.slotY[p]);
          w.slotX[k] = point[0]; w.slotY[k] = point[1];
          const d = Math.max(Math.abs(point[0] - w.cx[k]), Math.abs(point[1] - w.cy[k]));
          if (d > st.невязкаМир) { st.невязкаМир = d; st.ктоМир = i; }
          st.максСдвигЦели = Math.max(st.максСдвигЦели, BP.length2D(w.cx[k] - w.origX[k], w.cy[k] - w.origY[k]));
        }
      } else {
        st.откатПоМере++;
        copy(w, w.origX, w.origY, w.cx, w.cy);
        for (let z = w.nRooms - 1; z >= 0; z--) reframe(u, w, w.rooms[z]);
      }
    }
    st.мераПосле = chosen.d; st.площадьПосле = chosen.area;
    st.оценка = chosen.q; st.штраф = chosen.p * weight(cfg);
    st.глубина = chosen.depth; st.параА = chosen.a; st.параБ = chosen.b;
    st.худшийПинПосле = chosen.worst; st.ктоХудший = chosen.who;
    if (st.причина === 'empty') st.причина = chosen.area ? 'residual' : 'clear';
    if (chosen.area && (st.причина === 'quiet' || st.причина === 'ideal' || st.причина === 'clear')) st.причина = 'residual';
  }
  function tick(u, budget, laid) {
    u.check_target_scope();
    const t0 = performance.now(), st = budget ? statsOf(u) : resetStats(u), b = budget || BP.begin(u, u.cfg);
    st.такты++;
    if (u.cfg.stab2DebugLevels) st.уровни = [];
    const w = gather(u, laid);
    st.тел = w.n; st.карточек = w.cards; st.узелков = w.beads; st.комнат = w.nRooms;
    st.пинов = st.ведомых = w.pins; st.удержано = w.held; st.максГлубина = w.maxDepth;
    if (w.n && u.cfg.stab2Physics !== false) solve(u, w, b, st);
    else st.пустых++;
    st.посещений = b.total - b.left; st.остаток = b.left;
    st.сеток = b.grids; st.проверок = b.scans; st.крупных = b.large; st.пул = b.maxPool;
    st.сдвинулоСлот = st.невязкаСлот; st.шаговВсего = st.внешних;
    st.мсТакта = performance.now() - t0; st.мсМакс = Math.max(st.мсМакс, st.мсТакта);
    return true;
  }
  function roomFrameWorld(u, r, out4) {
    const CLSR = Graph.Universe.CLS.ROOM;
    if (u.cls[r] !== CLSR) return null;
    let minX = 0, minY = 0, maxX = 0, maxY = 0, has = 0;
    const stack = u._frameStack && u._frameStack.length >= u.count ? u._frameStack : (u._frameStack = new Int32Array(u.cap));
    let sp = 0;
    for (let c = u.firstChild[r]; c >= 0; c = u.nextSibling[c]) stack[sp++] = c;
    let guard = 0;
    while (sp > 0 && guard++ < u.count) {
      const v = stack[--sp];
      if (!(u.flags[v] & 1)) continue;
      const isRoom = u.cls[v] === CLSR;
      // УЗЕЛКИ РАМКЕ НЕ НУЖНЫ: охват дают ноды и
      // вложенные комнаты, дети узелка в обход идут. То же правило, что у укладчика (_updateRoomFrameFor) и фактической
      // рамки. Было: охват ловил и парящих — слот 0 у парящей с родителем-комнатой = угол рамки, переподгонка его не
      // компенсирует, точка уезжает с углом → рамка росла ступенькой на каждой переподгонке (Д-33 §1.2).
      if (box(u, v, size) !== 2) {
        M.localTargetToWorld(u, v, point);
        const hx = size[0] / 2, hy = size[1] / 2;
        if (!has) { minX = point[0] - hx; maxX = point[0] + hx; minY = point[1] - hy; maxY = point[1] + hy; has = 1; }
        else {
          if (point[0] - hx < minX) minX = point[0] - hx;
          if (point[0] + hx > maxX) maxX = point[0] + hx;
          if (point[1] - hy < minY) minY = point[1] - hy;
          if (point[1] + hy > maxY) maxY = point[1] + hy;
        }
      }
      if (isRoom) continue;                      // нутро вложенной комнаты — не члены этой
      for (let cc = u.firstChild[v]; cc >= 0 && sp < stack.length; cc = u.nextSibling[cc]) stack[sp++] = cc;
    }
    if (!has) return null;
    return bounds(u, r, minX, minY, maxX, maxY, out4);
  }

  Graph.PhysStab2 = { gather, scatter, tick, statsOf, resetStats, roomFrameWorld, measure };
})(window.Intergentum.graph);
