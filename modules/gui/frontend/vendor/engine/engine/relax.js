// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · relax.js — СТРАВЛИВАНИЕ НАПРЯЖЕНИЯ (укладочные координаты).

   ЧТО ЭТО. Стабилизация (фазы 1–3) сдвигает цели относительно того, что положил укладчик. Разница —
   НАПРЯЖЕНИЕ. Здесь два дела:
     СНИМОК   — сразу после укладчика скопировать цели в укладочные ленты (в этот момент они тождественны).
                Копируется РОВНО то, что укладчик переписал (крючок (а) выравнивателя) — иначе телам вне
                переложенных островов записались бы уже застабилизированные цели, и их напряжение молча
                обнулилось бы.
     ТЯГА     — по ЗАПРОСУ (set_relax_request) пододвинуть мировую цель тела к мировой укладочной на долю f.
                Запросы формирует Director. Без запросов нет обхода тел и записи целей.

   ЗАКОНЫ: вся кухня тяги — в МИРОВЫХ; доля — точкой назначения, не множителем шага; укладочные
   пишет снимок, штатный сдвиг якорей и rebase. Начало и конец движения проверяются
   в системе комнаты. На выходе публикуются только изменённые якоря и слоты.

   Все предложения проходят проверку до публикации. Корневые комнаты разводит фаза 3.  */
(function (Graph) {
  'use strict';
  if (Graph.__loaded_relax) { console.warn('[Intergentum] модуль relax: повторное исполнение подавлено (П-1)'); return; }
  Graph.__loaded_relax = 1;
  const M = Graph.math;
  const _a = [0, 0], _b = [0, 0];

  // ПРИБОР — у МИРА (u.stats.relax), не у модуля (06.10.2026, движок-компонент): два движка — два прибора.
  // Счётчики копятся между вызовами, поэтому модульный объект здесь был бы общим состоянием двух миров.
  function statsOf(u) {
    return u.stats.relax || (u.stats.relax = { снимков: 0, снимковПолных: 0, телСнято: 0, якорейСнято: 0, последнийСнимок: null,
                                               кадры: 0, запросов: 0, ведомых: 0, записей: 0, физика: 0 });
  }

  // ── СНИМОК (скоуп записи укладочных открыт вызывающим — демиургом, внутри скоупа целей) ──────────
  // laid = { islands: [комнаты], place: 0|1, forest: 0|1 } — что переписал укладчик в этом flush().
  //   forest  → слоты всех живых + якоря всех корневых;
  //   islands → слоты ЧЛЕНОВ каждой комнаты: прямые дети тела комнаты и их поддеревья по firstChild/nextSibling,
  //             БЕЗ спуска внутрь вложенных комнат (сама вложенная входит — её слот пишет этот остров; нутро — нет).
  //             Обход тот же, что в _updateRoomFrameFor;
  //   place   → якоря всех корневых (стопка переписывает их все).
  function snapshot(u, laid) {
    const stats = statsOf(u);
    const CLSR = Graph.Universe.CLS.ROOM;
    let bodies = 0, anchors = 0;
    if (!laid || laid.forest) {
      for (let i = 0; i < u.count; i++) {
        if (!(u.flags[i] & 1)) continue;
        if (u.parentIdx[i] < 0) { u.set_layout_anchor(i, u.get_target_anchor_x(i), u.get_target_anchor_y(i)); anchors++; }
        // слот копируется у ВСЕХ (у корней он не участвует в цели, но обязан быть равен — иначе ложное напряжение при переродительстве, класс Б-5)
        u.set_layout_slot(i, u.get_target_slot_x(i), u.get_target_slot_y(i)); bodies++;
      }
      stats.снимковПолных++;
    } else {
      const st = u._layoutStack && u._layoutStack.length >= u.count ? u._layoutStack : (u._layoutStack = new Int32Array(u.cap));
      const isl = laid.islands;
      for (let z = 0; z < isl.length; z++) {
        const r = isl[z];
        if (!(u.flags[r] & 1)) continue;
        let sp = 0;
        for (let c = u.firstChild[r]; c >= 0; c = u.nextSibling[c]) st[sp++] = c;
        let guard = 0;
        while (sp > 0 && guard++ < u.count) {
          const v = st[--sp];
          if (!(u.flags[v] & 1)) continue;
          u.set_layout_slot(v, u.get_target_slot_x(v), u.get_target_slot_y(v)); bodies++;
          if (u.cls[v] === CLSR) continue;                       // нутро вложенной — не члены этого острова
          for (let cc = u.firstChild[v]; cc >= 0 && sp < st.length; cc = u.nextSibling[cc]) st[sp++] = cc;
        }
      }
      if (laid.place) {
        for (let r = 0; r < u.count; r++) {
          if (!(u.flags[r] & 1) || u.cls[r] !== CLSR || u.roomIdx[r] >= 0) continue;
          u.set_layout_anchor(r, u.get_target_anchor_x(r), u.get_target_anchor_y(r)); anchors++;
        }
      }
    }
    stats.снимков++; stats.телСнято = bodies; stats.якорейСнято = anchors;
    stats.последнийСнимок = laid ? { islands: Array.prototype.slice.call(laid.islands), place: laid.place | 0, forest: laid.forest | 0 } : { forest: 1 };
    return bodies;
  }

  // СДВИГ УКЛАДОЧНОГО ЯКОРЯ вслед за фазой 1 (решение автора 30.09). Единственный вызывающий — stabilizer.js, в скоупе целей.
  // Скоупы чтения и записи укладочных не вкладываются — открываются поочерёдно. Переносится только d, не копия якоря.
  function shiftLayoutAnchor(u, i, dx, dy) {
    if (!dx && !dy) return;
    const S = u.scope, stats = statsOf(u);
    S.layoutRead++;
    let lx, ly;
    try { lx = u.get_layout_anchor_x(i); ly = u.get_layout_anchor_y(i); } finally { S.layoutRead--; }
    S.layoutWrite++;
    try { u.set_layout_anchor(i, lx + dx, ly + dy); } finally { S.layoutWrite--; }
    stats.сдвиговФазы1 = (stats.сдвиговФазы1 | 0) + 1;
  }

  // ── МЕРА НАПРЯЖЕНИЯ (для приборов; скоуп чтения открывает вызывающий) ────────────────────────
  // СЕМАНТИКА (Б), решение автора 30.09.2026: напряжение тела = СВОЙ сдвиг относительно родителя —
  // |текущий слот − укладочный слот| (у корня леса — |якорь − укладочный якорь|). Плоские = мировые px.
  // Сдвиг предков в напряжение тела НЕ входит: его стравливает предок по своему запросу. Поэтому мелкая нода
  // с большой долей ползёт на своё место ВНУТРИ комнаты и из рамки выйти не может по построению.
  // measureAbs — прежняя абсолютная мера (|мировая цель − мировая укладочная|), оставлена как справка.
  function ownTension(u, i) {
    let dx, dy;
    const p = u.parentIdx[i];
    if (p < 0 || !(u.flags[p] & 1)) { dx = u.get_target_anchor_x(i) - u.get_layout_anchor_x(i); dy = u.get_target_anchor_y(i) - u.get_layout_anchor_y(i); }
    else { dx = u.get_target_slot_x(i) - u.get_layout_slot_x(i); dy = u.get_target_slot_y(i) - u.get_layout_slot_y(i); }
    _a[0] = dx; _a[1] = dy;
    return BP.length2D(dx, dy);
  }
  function measure(u, eps, filter) {
    eps = eps || 0;
    let sum = 0, worst = 0, who = -1, n = 0, over = 0;
    for (let i = 0; i < u.count; i++) {
      if (!(u.flags[i] & 1)) continue;
      if (filter && !filter(i)) continue;
      const d = ownTension(u, i);
      if (d !== d) continue;
      n++; sum += d;
      if (d > eps) over++;
      if (d > worst) { worst = d; who = i; }
    }
    return { сумма: sum, макс: worst, кто: who, тел: n, вНапряжении: over };
  }
  function measureAbs(u, eps, filter) {
    eps = eps || 0;
    let sum = 0, worst = 0, who = -1, n = 0, over = 0;
    for (let i = 0; i < u.count; i++) {
      if (!(u.flags[i] & 1)) continue;
      if (filter && !filter(i)) continue;
      M.localTargetToWorld(u, i, _a); M.localLayoutToWorld(u, i, _b);
      const d = BP.length2D(_a[0] - _b[0], _a[1] - _b[1]);
      if (d !== d) continue;
      n++; sum += d; if (d > eps) over++; if (d > worst) { worst = d; who = i; }
    }
    return { сумма: sum, макс: worst, кто: who, тел: n, вНапряжении: over };
  }

  // ── ТЯГА (скоупы целей и чтения укладочных открыты вызывающим) ────────────────────────────────
  // СЕМАНТИКА (Б): стравить тело = подвинуть ЕГО СЛОТ к укладочному слоту на долю f (якорь — у корня леса).
  //   точка назначения в мировых = новое место родителя + (слот + f·(укладочный слот − слот));
  //   доля — точка назначения, не множитель шага; непрошенные дети едут с родителем (слот не тронут).
  // Порядок: (а) множество ведомых; (б) физика ящиков в комнатах ведомых — корректирует точки назначения,
  // подвинутые соседи добавляются; (в) запись: слот = точка − место родителя (родитель уже там, где он сейчас).
  // Без физики (а)→(в) сводится к прямой записи слота: перевод «в мировые и обратно» тождественен.
  const BP = Graph.Boxes, R = Graph.RoomPhysics;
  function resetStats(u) {
    const s = statsOf(u);
    s.запросов = s.ведомых = s.записей = s.физика = s.напряжениеВедомыхДо = s.ограниченоСкоростью = 0;
    s.внешних = s.толчков = s.подвинутоСоседей = s.телВБуфере = s.влипло = s.отсечка = s.отложено = 0;
    s.мераДо = s.мераПосле = s.компенсированоДетей = s.максШаг = s.комнат = 0;
    s.разводкаСдвинуто = s.наложеноДо = s.наложеноПосле = s.площадьПосле = 0;
    s.посещений = s.сеток = s.проверок = s.остаток = s.блокировок = s.откатов = 0;
    s.причина = 'empty'; s.режим = 'idle'; s.проверено = false;
    return s;
  }
  function workspace(u) {
    let b = u._relaxWork;
    if (!b || b.cap < u.count) {
      const cap = BP.capacity(u.count), I = Int32Array, B = Uint8Array;
      b = u._relaxWork = {
        cap, n: 0, nr: 0, inside: 0, level: b && b.level,
        idx: new I(cap), pos: new I(cap), slot: new I(cap), head: new I(cap),
        next: new I(cap), rooms: new I(cap), count: new I(cap),
        dx: new Float64Array(cap), dy: new Float64Array(cap),
        touched: new B(cap), protected: new B(cap), written: new B(cap),
        roots: { force: true, noRequest: r => !b.written[r] }
      };
    }
    b.pos.fill(-1, 0, u.count); b.touched.fill(0, 0, u.count);
    b.protected.fill(0, 0, u.count); b.written.fill(0, 0, u.count);
    b.n = b.nr = b.inside = 0;
    return b;
  }
  function touch(b, r) {
    if (b.touched[r]) return;
    b.touched[r] = 1;
    b.rooms[b.nr++] = r; b.head[r] = -1; b.count[r] = 0;
  }
  function requests(u, b, st, dt) {
    const cfg = u.cfg, list = u.relaxList;
    const max = dt > 0 && cfg.relaxMaxSpeedPx > 0 ? cfg.relaxMaxSpeedPx * dt : 0;
    for (let k = 0; k < list.length; k++) {
      const i = list[k];
      if (!(u.flags[i] & 1) || b.pos[i] >= 0 || u.detached[i] || u.instant_get_node_place(i)) continue;
      const f = u.get_relax_request(i);
      if (!(f > 0)) continue;
      const d = ownTension(u, i);
      if (!Number.isFinite(d) || d <= cfg.relaxTensionEps) continue;
      let fraction = f;
      if (max && d * f > max) { fraction = max / d; st.ограниченоСкоростью++; }
      const j = b.n++;
      b.idx[j] = i; b.pos[i] = j; b.dx[j] = -_a[0] * fraction; b.dy[j] = -_a[1] * fraction;
      st.напряжениеВедомыхДо += d;
      const r = u.roomIdx[i];
      if (r >= 0 && (u.flags[r] & 1)) { touch(b, r); b.inside++; }
      else if (u.cls[i] === Graph.Universe.CLS.ROOM) touch(b, i);
    }
    st.ведомых = b.n;
  }

  // Одна группировка на все комнаты. Распространяем защиту от подвижного
  // содержимого вверх, не создавая физические буферы остальных уровней.
  function group(u, b) {
    const order = u.parentOrder();
    for (let z = u._orderN - 1; z >= 0; z--) {
      const i = order[z], r = u.roomIdx[i];
      if (r < 0) continue;
      if (b.protected[i] || b.pos[i] >= 0 || u.detached[i] || u.get_pin_weight(i) > 0 || u.instant_get_node_place(i))
        b.protected[r] = 1;
      if (!b.touched[r]) continue;
      b.next[i] = b.head[r]; b.head[r] = i; b.count[r]++;
    }
  }

  function prepare(u, b, r, work) {
    const p = R.level(b, b.count[r]), cfg = u.cfg;
    if (!p.group || p.group.length < p.n) {
      R.fields(p, Int32Array, 'group');
      R.fields(p, Uint8Array, 'blocked');
    }
    R.configure(p, cfg, work);
    p.opts.settleOnSplit = true;
    const pb = u.get_priority_body(), root = u.roomIdx[r] < 0 ? b.pos[r] : -1;
    M.localTargetToWorld(u, r, _a);
    p.rx = _a[0]; p.ry = _a[1];
    p.mx = root < 0 ? 0 : Math.fround(p.rx + b.dx[root]) - p.rx;
    p.my = root < 0 ? 0 : Math.fround(p.ry + b.dy[root]) - p.ry;
    p.root = root;
    let j = 0;
    for (let i = b.head[r]; i >= 0; i = b.next[i], j++) {
      const par = u.parentIdx[i], parent = par >= 0 && u.roomIdx[par] === r ? b.slot[par] : -1;
      p.idx[j] = i; b.slot[i] = j; p.parent[j] = parent;
      M.localTargetToWorld(u, i, _a, parent < 0 ? p.rx : p.x0[parent], parent < 0 ? p.ry : p.y0[parent]);
      const x = p.x0[j] = p.snapX[j] = _a[0], y = p.y0[j] = p.snapY[j] = _a[1];
      const skip = R.box(u, i, _b);
      p.ex[j] = _b[0] * .5; p.ey[j] = _b[1] * .5;
      const k = b.pos[i], pin = u.get_pin_weight(i) > 0 && k < 0;
      const locked = u.detached[i] || u.instant_get_node_place(i) || b.protected[i];
      const fixed = locked || (pin && cfg.relaxCompensatePinnedKids !== false);
      p.role[j] = skip || (pin || locked ? 3 : k >= 0 ? 1 : 0);
      p.prio[j] = i === pb ? 1 : 0; p.fixed[j] = fixed ? 1 : 0; p.hold[j] = 0;
      const rootShift = (!fixed && parent < 0) || u.detached[i];
      p.cx[j] = p.tx[j] = x + (k < 0 || locked ? 0 : b.dx[k]) + (rootShift ? p.mx : 0);
      p.cy[j] = p.ty[j] = y + (k < 0 || locked ? 0 : b.dy[k]) + (rootShift ? p.my : 0);
      // Зависимость перемещения передаётся по ветви до следующей компенсации.
      const owner = !fixed && parent >= 0 ? p.group[parent] : -1;
      p.group[j] = owner >= 0 ? owner : (k >= 0 || (rootShift && (p.mx || p.my))) ? j : -1;
      p.blocked[j] = 0;
    }
    R.inherit(p, true);
    R.copy(p, p.cx, p.cy, p.refX, p.refY);
    p.skipPair = null;
    return p;
  }
  // Доводим до представимого положения. При переносе вложенной комнаты
  // её рамка уже включает поля. Движение за её границу требует проверки
  // родителя, поэтому отдельно такую попытку не публикуем.
  function project(u, r, p) {
    const nested = u.roomIdx[r] >= 0, pads = Graph.framePads(u.cfg), scale = R.scale(u, r);
    const ex = u.get_target_box_w(r) / 2, ey = u.get_target_box_h(r) / 2;
    const left = p.rx - ex + pads.L * scale, right = p.rx + ex - pads.R * scale;
    const top = p.ry - ey + pads.T * scale, bottom = p.ry + ey - pads.B * scale;
    let changed = false;
    for (let j = 0; j < p.n; j++) {
      const parent = p.parent[j];
      const px = parent < 0 ? p.rx + p.mx : p.cx[parent], py = parent < 0 ? p.ry + p.my : p.cy[parent];
      const x = p.cx[j], y = p.cy[j];
      M.worldTargetToLocal(u, p.idx[j], x, y, _a, px, py);
      p.slotX[j] = Math.fround(_a[0]); p.slotY[j] = Math.fround(_a[1]);
      p.cx[j] = px + p.slotX[j]; p.cy[j] = py + p.slotY[j];
      if (!Number.isFinite(p.cx[j]) || !Number.isFinite(p.cy[j])) return -1;
      if (p.cx[j] !== x || p.cy[j] !== y) changed = true;
      if (nested && p.role[j] !== 2 &&
          (p.cx[j] < Math.min(p.x0[j], left + p.ex[j]) - 1e-6 ||
           p.cx[j] > Math.max(p.x0[j], right - p.ex[j]) + 1e-6 ||
           p.cy[j] < Math.min(p.y0[j], top + p.ey[j]) - 1e-6 ||
           p.cy[j] > Math.max(p.y0[j], bottom - p.ey[j]) + 1e-6)) return -1;
    }
    return changed ? 1 : 0;
  }
  function distance(p) {
    let d = 0;
    for (let j = 0; j < p.n; j++) if (p.role[j] === 1)
      d += BP.length2D(p.cx[j] - p.refX[j], p.cy[j] - p.refY[j]);
    return d;
  }
  function passDriven(a, b) { return this.role[a] === 1 && this.role[b] === 1; }

  // Малое число ведомых. Первый шаг физики выполняется до наследования.
  // Все последующие коррекции работают прямо с полученными мировыми
  // местами, не прибавляя повторно движение предков.
  function small(u, r, p, work, st, max) {
    const cfg = u.cfg;
    // Если прямоугольники по всей полосе движения свободны, полный
    // шаг Boxes закончен за один поиск. Полоса включает исходную и
    // округлённую конечную коробки, защиту потомков и перенос узелков.
    if (!BP.spend(work, p.n * 4)) return 'budget';
    if (project(u, r, p) >= 0) {
      let d = 0;
      for (let j = 0; j < p.n; j++) {
        p.bestX[j] = p.ex[j]; p.bestY[j] = p.ey[j];
        const dx = p.cx[j] - p.x0[j], dy = p.cy[j] - p.y0[j];
        p.ex[j] += Math.abs(dx); p.ey[j] += Math.abs(dy);
        if (p.role[j] === 1) d += BP.length2D(p.refX[j] - p.x0[j], p.refY[j] - p.y0[j]);
      }
      const sweep = BP.inspect(p, work);
      R.copy(p, p.bestX, p.bestY, p.ex, p.ey);
      if (!sweep.complete) return sweep.stop;
      if (!sweep.overlapping) {
        st.мераДо += d; st.мераПосле += distance(p);
        return '';
      }
    }
    R.copy(p, p.x0, p.y0, p.cx, p.cy);
    const initial = distance(p);
    let inputArea, area, best = initial, saved = false, rolled = false, stop = '';
    st.мераДо += initial;
    // Обычный шаг уже строит сетку входа. Отдельная проверка нужна
    // только при экспериментальном пропуске пар на первом шаге.
    if (cfg.relaxDrivenPassDriven) {
      const start = BP.inspect(p, work);
      if (!start.complete) return start.stop;
      inputArea = area = start.area;
      for (let j = 0; j < p.n; j++) p.sourceContact[j] = p._contact[j];
    }
    for (let it = 0; st.внешних < max; it++) {
      if (!BP.spend(work, p.n * 7)) { stop = 'budget'; break; }
      p.skipPair = !it && cfg.relaxDrivenPassDriven ? passDriven : null;
      p.opts.inputContacts = !it && !p.skipPair ? p.sourceContact : null;
      const res = BP.step(p, p.opts);
      st.внешних++; st.толчков += res.pushes; st.блокировок += res.locks;
      if (res.rolled !== 'нет') { rolled = true; st.откатов++; }
      if (!res.complete) { stop = res.stop; break; }
      let changed = false;
      if (!it) {
        if (!p.skipPair) inputArea = area = res.inputArea;
        for (let j = 0; j < p.n; j++) {
          if (p.role[j] === 2 || p.role[j] === 0 || (p.role[j] === 3 && !p.fixed[j])) {
            p.cx[j] += p.tx[j] - p.x0[j]; p.cy[j] += p.ty[j] - p.y0[j];
            if (p.tx[j] !== p.x0[j] || p.ty[j] !== p.y0[j]) changed = true;
          }
        }
        changed = R.inherit(p, true) || changed || p.skipPair !== null;
        p.skipPair = null;
        // Точка назначения родителя уже учтена. Ведомый добирает лишь
        // оставшуюся часть собственного шага. Разводку двух пинов не отменяем.
        for (let j = 0; j < p.n; j++) if (p.role[j] === 1) {
          const par = p.parent[j];
          if (par >= 0 && !p.fixed[j]) {
            p.tx[j] += p.cx[par] - p.x0[par]; p.ty[j] += p.cy[par] - p.y0[par];
          }
        }
      }
      const rounded = project(u, r, p);
      if (rounded < 0) { stop = 'frame'; break; }
      const s = changed || rounded ? BP.inspect(p, work) : res;
      if (!s.complete) { stop = s.stop; break; }
      const d = distance(p);
      let foreign = false;
      if (s.overlapping) for (let j = 0; j < p.n; j++)
        if (p._contact[j] && !p.sourceContact[j]) { foreign = true; break; }
      if (!foreign && (s.area < area || s.area === area && (d < best || !saved && d === best))) {
        area = s.area; best = d; saved = true;
        R.copy(p, p.slotX, p.slotY, p.bestX, p.bestY);
      }
      if (!s.overlapping && (d < .001 || !res.moved || res.pushes)) break;
      if (it && !res.moved) break;
    }
    // Откат Boxes может захватить дальние ветви той же комнаты.
    // Держим исходное предложение отдельно от скорректированных точек
    // тяги и проверяем комбинацию свободных движений общим проходом.
    if (!stop && rolled && area === inputArea && best === initial && !p.mx && !p.my && work.left > 0) {
      R.copy(p, p.refX, p.refY, p.cx, p.cy);
      const reason = bulk(u, r, p, work, st);
      st.мераПосле += reason ? initial : distance(p);
      return reason;
    }
    st.мераПосле += best;
    if (!saved) return stop || 'deferred';
    if (stop && st.причина !== 'budget') st.причина = stop;
    R.copy(p, p.bestX, p.bestY, p.slotX, p.slotY);
    st.площадьПосле += area;
    return '';
  }

  // Выше порога нет итерационной тяги. Сначала одно совместное
  // предложение. При конфликте отзываем зависимые ветви и обязательно
  // проверяем сочетание оставленных и отозванных движений.
  function bulk(u, r, p, work, st) {
    for (let pass = 0; pass <= p.n; pass++) {
      if (!BP.spend(work, p.n * 3)) return 'budget';
      if (project(u, r, p) < 0) return 'frame';
      const s = BP.inspect(p, work);
      if (!s.complete) return s.stop;
      if (!s.overlapping) return '';
      // Якорь и компенсации составляют одну группу.
      if (p.mx || p.my) return 'root';
      let moved = false;
      for (let j = 0; j < p.n; j++) {
        const owner = p.group[j];
        if (p._contact[j] && owner >= 0 && !p.blocked[owner]) { p.blocked[owner] = 1; moved = true; }
      }
      if (!moved) {
        // Остались только исходные, неподвижные пары.
        st.площадьПосле += s.area;
        return '';
      }
      for (let j = 0; j < p.n; j++) if (p.group[j] >= 0 && p.blocked[p.group[j]]) {
        p.cx[j] = p.x0[j]; p.cy[j] = p.y0[j];
      }
    }
    return 'limit';
  }
  function write(u, b, st, i, x, y, root) {
    const dx = x - (root ? u.get_target_anchor_x(i) : u.get_target_slot_x(i));
    const dy = y - (root ? u.get_target_anchor_y(i) : u.get_target_slot_y(i));
    if (!dx && !dy) return;
    if (root) u.set_target_anchor(i, x, y);
    else u.set_target_slot(i, x, y);
    u.wake(i); b.written[i] = 1; st.записей++;
    st.максШаг = Math.max(st.максШаг, BP.length2D(dx, dy));
    if (b.pos[i] < 0) {
      if (u.get_pin_weight(i)) st.компенсированоДетей++;
      else st.подвинутоСоседей++;
    }
  }
  function applyRoom(u, b, r, work, st, fast, max) {
    // Группы, не помещающиеся в оставшийся бюджет, не начинают публикацию.
    if (!BP.spend(work, 12 * b.count[r] + 1)) return 'budget';
    const p = prepare(u, b, r, work);
    st.телВБуфере += p.n; st.комнат++;
    const why = fast ? bulk(u, r, p, work, st) : small(u, r, p, work, st, max);
    if (why) return why;
    if (p.root >= 0) write(u, b, st, r, p.rx + p.mx, p.ry + p.my, true);
    for (let j = 0; j < p.n; j++) {
      const i = p.idx[j];
      write(u, b, st, i, p.slotX[j], p.slotY[j], false);
      if (p.stuck[j]) st.влипло++;
      if (b.pos[i] >= 0 && !b.written[i]) st.отложено++;
    }
    return '';
  }
  function tick(u, demiurge, dt, budget) {
    const st = budget ? statsOf(u) : resetStats(u);
    st.кадры++;
    st.запросов = u.relaxList.length;
    if (!st.запросов) return 0;
    u.check_target_scope(); u.check_layout_read_scope();
    const b = workspace(u), cfg = u.cfg;
    const work = budget || BP.begin(u, cfg), left = work.left, scans = work.scans, grids = work.grids;
    try {
      requests(u, b, st, dt);
      if (!b.n) return 0;
      const raw = cfg.relaxPhysics === false;
      const fast = b.inside > BP.limit(cfg.relaxPhysicsMaxDriven, 16, 512);
      const max = BP.limit(cfg.relaxOuter, 64);
      st.режим = raw ? 'raw' : fast ? 'bulk' : 'physics';
      st.отсечка = fast && !raw ? b.inside : 0;
      st.физика = !raw && !fast && b.inside ? 1 : 0;
      if (!raw && b.nr) {
        group(u, b);
        const first = u.relaxCursor >= 0 && u.gen[u.relaxCursor] === u.relaxGeneration
          ? u.relaxCursor : -1;
        let start = 0;
        if (first >= 0) for (let k = 0; k < b.nr; k++) if (b.rooms[k] === first) { start = k; break; }
        u.relaxCursor = -1;
        st.проверено = true;
        for (let k = 0; k < b.nr; k++) {
          const r = b.rooms[(start + k) % b.nr];
          const reason = !fast && st.внешних >= max ? 'limit' : applyRoom(u, b, r, work, st, fast, max);
          if (!reason) continue;
          if (st.причина !== 'budget') st.причина = reason;
          st.проверено = false;
          if ((reason === 'budget' || reason === 'limit') && u.relaxCursor < 0) {
            // Следующая подача тех же запросов не должна голодать за первой комнатой.
            const next = b.rooms[(start + (k || 1)) % b.nr];
            u.relaxCursor = next; u.relaxGeneration = u.gen[next];
          }
          for (let i = b.head[r]; i >= 0; i = b.next[i]) if (b.pos[i] >= 0) st.отложено++;
        }
        if (st.проверено && st.причина === 'empty') st.причина = st.площадьПосле ? 'residual' : 'clear';
      }
      // Явное упорядочивание и тела вне комнат сохраняют штатную прямую тягу.
      for (let j = 0; j < b.n; j++) {
        const i = b.idx[j];
        if (!raw && (u.roomIdx[i] >= 0 || b.touched[i])) continue;
        const root = u.parentIdx[i] < 0;
        write(u, b, st, i, Math.fround((root ? u.get_target_anchor_x(i) : u.get_target_slot_x(i)) + b.dx[j]),
          Math.fround((root ? u.get_target_anchor_y(i) : u.get_target_slot_y(i)) + b.dy[j]), root);
        if (raw && cfg.relaxCompensatePinnedKids !== false) {
          for (let c = u.firstChild[i]; c >= 0; c = u.nextSibling[c]) {
            if (!(u.flags[c] & 1) || !u.get_pin_weight(c) || b.pos[c] >= 0) continue;
            write(u, b, st, c, Math.fround(u.get_target_slot_x(c) - b.dx[j]), Math.fround(u.get_target_slot_y(c) - b.dy[j]), false);
          }
        }
      }
      if (st.записей && demiurge && demiurge.stabilize_third_tact_rooms_calculation) {
        demiurge.stabilize_third_tact_rooms_calculation(false, b.roots);
        const s3 = u.stats.stab3;
        if (s3 && s3.источник === 'relax') {
          st.разводкаСдвинуто = s3.сдвинуто; st.наложеноДо = s3.наложеноДо;
          st.наложеноПосле = s3.наложеноПосле; st.опорная = s3.опорная;
        }
      }
      return st.записей;
    } finally {
      u.clear_relax_requests();
      st.посещений = left - work.left; st.остаток = work.left;
      st.проверок = work.scans - scans; st.сеток = work.grids - grids;
    }
  }

  function probe(u, i) {
    if (!u) return null;
    const S = u.scope; S.layoutRead++;
    let own, absA, absB;
    try { own = ownTension(u, i); M.localTargetToWorld(u, i, _a); M.localLayoutToWorld(u, i, _b); absA = _a.slice(); absB = _b.slice(); } finally { S.layoutRead--; }
    const kids = []; for (let c = u.firstChild[i]; c >= 0; c = u.nextSibling[c]) kids.push(c);
    return { тело: i, цель: absA.map(v => +v.toFixed(2)), укладка: absB.map(v => +v.toFixed(2)),
             напряжениеСвоё: +own.toFixed(3), напряжениеАбс: +BP.length2D(absA[0] - absB[0], absA[1] - absB[1]).toFixed(3),
             пин: u.get_pin_weight(i), запрос: u.get_relax_request(i),
             узелок: u.get_target_morph(i) < 0.5, комната: u.cls[i] === Graph.Universe.CLS.ROOM, родитель: u.parentIdx[i], вКомнате: u.roomIdx[i], дети: kids };
  }

  Graph.Relax = { snapshot: snapshot, shiftLayoutAnchor: shiftLayoutAnchor, measure: measure, measureAbs: measureAbs, ownTension: ownTension, tick: tick, probe: probe, statsOf, resetStats };
})(window.Intergentum.graph);
