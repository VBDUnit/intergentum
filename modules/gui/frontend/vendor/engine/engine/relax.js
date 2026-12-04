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
                Само ничего не решает: ни камеры, ни времени, ни поля зрения здесь нет (решение автора —
                решает демиург, которого ещё нет). Нет запросов → ни одной записи.

   ЗАКОНЫ: вся кухня тяги — в МИРОВЫХ; доля — точкой назначения, не множителем шага; укладочные
   пишет только снимок (и rebase); читает только тяга. Греп-признаки нарушения в тяге: slotDX, rscale, roomIdx
   в арифметике сдвига.

   ПОДЭТАП: снимок + прямая тяга. Физики ящиков и разводки корневых ещё нет (шаги 5–6).  */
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
      const st = snapshot._st || (snapshot._st = new Int32Array(65536));
      const isl = laid.islands;
      for (let z = 0; z < isl.length; z++) {
        const r = isl[z];
        if (!(u.flags[r] & 1)) continue;
        let sp = 0;
        for (let c = u.firstChild[r]; c >= 0; c = u.nextSibling[c]) st[sp++] = c;
        let guard = 0;
        while (sp > 0 && guard++ < 1e6) {
          const v = st[--sp];
          if (!(u.flags[v] & 1)) continue;
          u.set_layout_slot(v, u.get_target_slot_x(v), u.get_target_slot_y(v)); bodies++;
          if (u.cls[v] === CLSR) continue;                       // нутро вложенной — не члены этого острова
          for (let cc = u.firstChild[v]; cc >= 0 && sp < 65530; cc = u.nextSibling[cc]) st[sp++] = cc;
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
    return Math.sqrt(dx * dx + dy * dy);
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
      const d = Math.hypot(_a[0] - _b[0], _a[1] - _b[1]);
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
  const B = { cap: 0, idx: null, f: null, dX: null, dY: null, mark: null, n: 0 };   // dX/dY — СДВИГ слота (новый − текущий), плоские
  function ensure(cap) {
    if (B.cap >= cap) return;
    const c = Math.max(cap, 1024);
    B.idx = new Int32Array(c); B.f = new Float64Array(c);
    B.dX = new Float64Array(c); B.dY = new Float64Array(c);
    B.mark = new Uint8Array(c);
    B.cap = c;
  }

  // ── ФИЗИКА ЯЩИКОВ ДЛЯ ТЯГИ (семантика Б) ────────────────────────────────────────────
  // В буфер — ТОЛЬКО комнаты, где есть ведомые, члены целиком (внутри комнаты толкаются все со всеми — Б-1;
  // вложенная комната-член — один ящик). Решатель — box-physics.js без правок. Центр = мировая цель,
  // полуэкстенты = мировая коробка (как stabilizer2.gather).
  // РОЛИ: ведомый → 1 (цель = текущее место + свой сдвиг слота); пин без запроса / instant → 3 (упёртый);
  // комната-член с ведомым внутри, сама не ведомый → 3; остальные → 0. Корневые комнаты — не участники (фаза 3).
  // ПЕРЕНОС ЗА РОДИТЕЛЕМ: после каждого шага поддерево (по parentIdx) любого сдвинувшегося тела едет на его
  // сдвиг — это и есть (Б) в буфере: дети ходят с родителем. Комнаты в буфере переносят членов тем же кодом:
  // члены комнаты — поддерево её тела по parentIdx.
  // РЕЗУЛЬТАТ: сдвиг слота тела = (его сдвиг в буфере) − (сдвиг его родителя в буфере). Тела, чей слот не
  // изменился (ехали ровно с родителем), не пишутся.
  const P = { n: 0, cap: 0, cx: null, cy: null, ex: null, ey: null, role: null, tx: null, ty: null, room: null, idx: null,
              isRoom: null, snapX: null, snapY: null, bestX: null, bestY: null, origX: null, origY: null, slot: null, stuck: null,
              kidHead: null, kidNext: null, order: null, depth: null };
  function growP(cap) {
    if (P.cap >= cap) return;
    const c = Math.max(cap, 1024);
    P.cx = new Float64Array(c); P.cy = new Float64Array(c); P.ex = new Float64Array(c); P.ey = new Float64Array(c);
    P.tx = new Float64Array(c); P.ty = new Float64Array(c); P.role = new Int8Array(c); P.room = new Int32Array(c);
    P.idx = new Int32Array(c); P.isRoom = new Uint8Array(c); P.depth = new Int32Array(c);
    P.snapX = new Float64Array(c); P.snapY = new Float64Array(c); P.bestX = new Float64Array(c); P.bestY = new Float64Array(c);
    P.origX = new Float64Array(c); P.origY = new Float64Array(c); P.slot = new Int32Array(c); P.stuck = new Int8Array(c);
    P.kidHead = new Int32Array(c); P.kidNext = new Int32Array(c); P.order = new Int32Array(c);
    P.junk = new Int8Array(c);   // П-4б: мусор отдельно от роли 2 («для физики тела нет»)
    P.cap = c;
  }
  P.skipPair = (a, b) => P.room[a] < 0 || P.room[b] < 0 || P.room[a] !== P.room[b];
  // ═══ ТЕСТИРУЕМОЕ · ВЕДОМЫЙ ПИН ↔ ВЕДОМЫЙ ПИН — НЕ КОЛЛИЗИЯ ═══
  // СИМПТОМ (director_check П-11): комната, все 6 нод крупные → запинены; после ресайза средней у всех собственное
  // напряжение 32…356 px; Director при пане каждый кадр просит стравливание (ведомых 13) — записей 0, влипло 5,
  // за 120 кадров ни одна не сдвинулась ни на пиксель.
  // ПРИЧИНА: ведомые ящики едут к совместимым финишам (укладка — валидная раскладка), по дороге пересекаются →
  // решатель: «два ведомых лоб в лоб — замок» → откат → влипание. Та же дыра, что закрыта в фазе 2
  // (stabilizer2 «пин сквозь пин»). Отличие: шаг — доля пути, промежуточное пересечение возможно, но каждый кадр
  // доля сокращает путь, и оба дойдут. Незапиненных соседей ведомые толкают как прежде.
  // ПРАВКА: пара роль1↔роль1 исключена из кандидатов. ОТКАТ: CFG.relaxDrivenPassDriven = false.
  {
    const base = P.skipPair;
    // флаг кладёт physics(u) из конфига своего мира перед решением (P — рабочий буфер вызова, не состояние)
    P.skipPair = (a, b) => (P.passDriven && P.role[a] === 1 && P.role[b] === 1) || base(a, b);
  }
  function measureP() { let s = 0; for (let k = 0; k < P.n; k++) { if (P.role[k] !== 1) continue; s += Math.hypot(P.cx[k] - P.tx[k], P.cy[k] - P.ty[k]); } return s; }
  // поддерево тела k в буфере (по parentIdx, через kidHead) сдвинуть на (dx,dy)
  function translateKids(k, dx, dy) {
    const st = translateKids._st || (translateKids._st = new Int32Array(65536));
    let sp = 0;
    for (let c = P.kidHead[k]; c >= 0; c = P.kidNext[c]) st[sp++] = c;
    let g = 0;
    while (sp > 0 && g++ < 1e6) { const v = st[--sp]; P.cx[v] += dx; P.cy[v] += dy; for (let c2 = P.kidHead[v]; c2 >= 0 && sp < 65530; c2 = P.kidNext[c2]) st[sp++] = c2; }
  }

  function physics(u, nDriven) {
    const CFG = u.cfg, BP = window.Intergentum.graph.Boxes, CLSR = Graph.Universe.CLS.ROOM, stats = statsOf(u);
    P.passDriven = CFG.relaxDrivenPassDriven !== false;
    stats.физика = 0; stats.внешних = 0; stats.толчков = 0; stats.подвинутоСоседей = 0; stats.телВБуфере = 0; stats.влипло = 0; stats.мераДо = 0; stats.мераПосле = 0; stats.отсечка = 0;
    if (!BP || CFG.relaxPhysics === false) return nDriven;
    const mark = B.mark;
    let drivenIn = 0;
    for (let k = 0; k < nDriven; k++) { const r = u.roomIdx[B.idx[k]]; if (r >= 0 && (u.flags[r] & 1)) { drivenIn++; mark[r] |= 2; } }
    if (!drivenIn) return nDriven;
    if (drivenIn > (CFG.relaxPhysicsMaxDriven || 16)) { for (let i = 0; i < u.count; i++) mark[i] &= 1; stats.отсечка = drivenIn; return nDriven; }
    growP(u.count);
    const slot = P.slot; slot.fill(-1, 0, u.count);
    let m = 0;
    for (let i = 0; i < u.count; i++) {
      if (!(u.flags[i] & 1)) continue;
      const r = u.roomIdx[i];
      if (r < 0 || !(mark[r] & 2)) continue;
      const k = m++;
      P.idx[k] = i; slot[i] = k; P.room[k] = r; P.isRoom[k] = u.cls[i] === CLSR ? 1 : 0;
      M.localTargetToWorld(u, i, _a); P.cx[k] = _a[0]; P.cy[k] = _a[1];
      let bw = u.get_target_box_w(i), bh = u.get_target_box_h(i);
      if (P.isRoom[k]) { const ms = (u.rscale[i] > 0 ? u.rscale[i] : 1) * 0.5; const FP = Graph.framePads(CFG); bw += (FP.L + FP.R) * ms; bh += (FP.T + FP.B) * ms; }
      else { M.localToWorldSize(u, i, bw, bh, _b); bw = _b[0]; bh = _b[1]; }
      P.ex[k] = bw / 2; P.ey[k] = bh / 2;
      P.role[k] = (P.cx[k] === P.cx[k] && P.cy[k] === P.cy[k] && P.ex[k] > 0 && P.ey[k] > 0) ? 0 : 2;
      P.junk[k] = P.role[k] === 2 ? 1 : 0;
      // УЗЕЛКИ ПРОЗРАЧНЫ: роль 2 — физика их не видит, перенос поддерева несёт, запись
      // слота их пропускает. Ведомыми узелки не бывают (директор узелку пин и ставку не даёт, П14).
      if (P.role[k] === 0 && !P.isRoom[k] && u.get_target_morph(i) < 0.5) P.role[k] = 2;
      P.tx[k] = P.cx[k]; P.ty[k] = P.cy[k];
      if (P.role[k] === 0 && (u.get_pin_weight(i) > 0 || u.instant_get_node_place(i))) P.role[k] = 3;
    }
    P.n = m; stats.телВБуфере = m;
    // дерево по parentIdx внутри буфера (CSR) + порядок по глубине для переноса поддеревьев (родители раньше). П-4б: построено ДО ведомых — узелку нужен перенос детей
    P.kidHead.fill(-1, 0, m);
    for (let k = m - 1; k >= 0; k--) { const p = u.parentIdx[P.idx[k]]; const ps = p >= 0 ? slot[p] : -1; if (ps < 0) { P.kidNext[k] = -1; continue; } P.kidNext[k] = P.kidHead[ps]; P.kidHead[ps] = k; }
    for (let k = 0; k < m; k++) { let d = 0, q = u.parentIdx[P.idx[k]], g = 0; while (q >= 0 && g++ < 256) { d++; q = u.parentIdx[q]; } P.depth[k] = d; }
    const ord = []; for (let k = 0; k < m; k++) ord.push(k);
    ord.sort((a, b) => (P.depth[a] - P.depth[b]) || (a - b));
    // П-4б (разрешение автора 17.10.2026): стравливаемый УЗЕЛОК — без коллайдера, решение известно: встаёт на своё место сразу,
    // его поддерево в буфере едет с ним (ведомые-потомки ниже считают цель уже от нового места). В физику не идёт (роль 2),
    // его сдвиг слота B.dX — решение как есть (результат ниже роль 2 пропускает).
    for (let k = 0; k < nDriven; k++) {
      const s = slot[B.idx[k]];
      if (s < 0 || P.junk[s] || P.role[s] !== 2) continue;
      P.cx[s] += B.dX[k]; P.cy[s] += B.dY[k]; translateKids(s, B.dX[k], B.dY[k]);
    }
    // ведомые: цель = текущее место + свой сдвиг слота (Б)
    for (let k = 0; k < nDriven; k++) {
      const i = B.idx[k], s = slot[i];
      if (s < 0 || P.role[s] === 2) continue;
      P.role[s] = 1; P.tx[s] = P.cx[s] + B.dX[k]; P.ty[s] = P.cy[s] + B.dY[k];
    }
    // ПРИОРИТЕТНОЕ ТЕЛО (решение автора 05.10.2026): в стравливании тоже — его сосед-ведомый уступает.
    if (!P.prio || P.prio.length < P.cx.length) P.prio = new Int8Array(P.cx.length);
    P.prio.fill(0, 0, m);
    { const pb = u.get_priority_body ? u.get_priority_body() : -1; if (pb >= 0 && slot[pb] >= 0) P.prio[slot[pb]] = 1; }
    for (let k = 0; k < nDriven; k++) {                  // комнаты-предки ведомого (в буфере), сами не ведомые → упёртые
      { const sb = slot[B.idx[k]]; if (sb >= 0 && P.role[sb] === 2 && !P.junk[sb]) continue; }   // П-4б: узелок без коллайдера комнату не держит
      let r = u.roomIdx[B.idx[k]], g = 0;
      while (r >= 0 && g++ < 32) { const s = slot[r]; if (s >= 0 && P.role[s] === 0) P.role[s] = 3; r = u.roomIdx[r]; }
    }
    for (let k = 0; k < m; k++) { P.origX[k] = P.cx[k]; P.origY[k] = P.cy[k]; }
    P.stuck.fill(0, 0, m);
    let best = measureP(); stats.мераДо = best;
    P.bestX.set(P.cx.subarray(0, m)); P.bestY.set(P.cy.subarray(0, m));
    const OUTER = CFG.relaxOuter || 64;
    let outer = 0, pushes = 0;
    for (outer = 1; outer <= OUTER; outer++) {
      for (let k = 0; k < m; k++) { P.snapX[k] = P.cx[k]; P.snapY[k] = P.cy[k]; }
      const r = BP.step(P, { settleOnSplit: true, drivenPairSplit: CFG.boxDrivenPairSplit !== false, stuckPushesDriven: CFG.boxStuckPushesDriven !== false });   // стравливание: цели промежуточные — столкнулись → цель шага = где развели (без этого качели)
      pushes += r.journal.length;
      // (Б) в буфере: сдвинулся — поддерево едет с ним. Родители раньше детей: у ребёнка его собственный сдвиг
      // берётся ПОСЛЕ переноса за родителем (иначе перенос удвоится).
      for (let z = 0; z < m; z++) {
        const k = ord[z], dx = P.cx[k] - P.snapX[k], dy = P.cy[k] - P.snapY[k];
        if (!dx && !dy) continue;
        // сдвиг РОДИТЕЛЯ уже перенёс k (если родитель в буфере); собственный сдвиг k = полный − родительский
        const p = u.parentIdx[P.idx[k]], ps = p >= 0 ? slot[p] : -1;
        const pdx = ps >= 0 ? P.cx[ps] - P.snapX[ps] : 0, pdy = ps >= 0 ? P.cy[ps] - P.snapY[ps] : 0;
        const ox = dx - pdx, oy = dy - pdy;
        if (ox || oy) translateKids(k, ox, oy);
      }
      const mm = measureP();
      if (mm < best - 1e-12) { best = mm; P.bestX.set(P.cx.subarray(0, m)); P.bestY.set(P.cy.subarray(0, m)); }
      if (mm <= 1e-3) break;
      if (r.advanced === 0 && r.journal.length === 0) break;
    }
    P.cx.set(P.bestX.subarray(0, m)); P.cy.set(P.bestY.subarray(0, m));
    stats.физика = 1; stats.внешних = outer; stats.толчков = pushes; stats.мераПосле = best;
    for (let k = 0; k < m; k++) if (P.stuck[k]) stats.влипло++;
    // результат: сдвиг слота = свой сдвиг в буфере − сдвиг родителя в буфере
    let n = nDriven;
    for (let k = 0; k < m; k++) {
      if (P.role[k] === 2) continue;
      const i = P.idx[k], p = u.parentIdx[i], ps = p >= 0 ? slot[p] : -1;
      const dx = (P.cx[k] - P.origX[k]) - (ps >= 0 ? P.cx[ps] - P.origX[ps] : 0);
      const dy = (P.cy[k] - P.origY[k]) - (ps >= 0 ? P.cy[ps] - P.origY[ps] : 0);
      if (mark[i] & 1) {                                   // ведомый: его сдвиг слота уточнён физикой
        for (let q = 0; q < nDriven; q++) if (B.idx[q] === i) { B.dX[q] = dx; B.dY[q] = dy; break; }
        continue;
      }
      if (Math.abs(dx) < 1e-9 && Math.abs(dy) < 1e-9) continue;   // ехал ровно с родителем или стоял — слот тот же
      B.idx[n] = i; B.f[n] = 0; B.dX[n] = dx; B.dY[n] = dy; mark[i] |= 1; n++; stats.подвинутоСоседей++;
    }
    for (let i = 0; i < u.count; i++) mark[i] &= 1;
    return n;
  }

  function tick(u, demiurge, dt) {
    const stats = statsOf(u);
    stats.кадры++;
    const L = u.relaxList;
    stats.запросов = L.length;
    stats.ведомых = 0; stats.записей = 0; stats.физика = 0; stats.напряжениеВедомыхДо = 0; stats.ограниченоСкоростью = 0;
    if (!L.length) return 0;
    const CFG = u.cfg, EPS = CFG.relaxTensionEps || 0;
    // ПОТОЛОК СКОРОСТИ. Вектор смещения цели за тик не длиннее relaxMaxSpeedPx·dt
    // (мировые px/с × с), направление сохраняется. Без dt (старые стенды) или потолок 0 — не ограничиваем.
    // Сдвиг считается в ЛОКАЛЬНЫХ тела (слот/якорь), потолок — в мировых: делим на масштаб цепочки тела.
    const maxStepWorld = (dt > 0 && CFG.relaxMaxSpeedPx > 0) ? CFG.relaxMaxSpeedPx * dt : 0;
    ensure(u.count);
    const mark = B.mark; mark.fill(0, 0, u.count);
    let n = 0;
    // (а) ведомые: свой сдвиг слота (Б) → сдвиг на долю → потолок скорости
    for (let k = 0; k < L.length; k++) {
      const i = L[k];
      if (!(u.flags[i] & 1) || mark[i]) continue;
      const f = u.get_relax_request(i);
      if (!(f > 0)) continue;
      if (u.detached && u.detached[i]) continue;              // оторванная: её цель не тянет никто
      if (u.instant_get_node_place(i)) continue;            // под ручным местом — не трогаем
      const d = ownTension(u, i);                           // _a = (слот − укладочный слот)
      if (!(d === d) || d <= EPS) continue;
      stats.напряжениеВедомыхДо += d;
      let dx = -_a[0] * f, dy = -_a[1] * f;
      if (maxStepWorld > 0) {
        const sc = M.getWorldScale(u, i) || 1, maxLocal = maxStepWorld / sc, len = Math.sqrt(dx * dx + dy * dy);
        if (len > maxLocal) { const q = maxLocal / len; dx *= q; dy *= q; stats.ограниченоСкоростью++; }
      }
      B.idx[n] = i; B.f[n] = f; B.dX[n] = dx; B.dY[n] = dy;
      mark[i] = 1; n++;
    }
    const nDriven = n;
    stats.ведомых = nDriven;
    if (!nDriven) { u.clear_relax_requests(); return 0; }
    // (б) физика (при ведомых ≤ N) — уточняет сдвиги ведомых, добавляет подвинутых соседей
    n = physics(u, nDriven);
    // (в) запись: слот/якорь += сдвиг. Порядок не важен — сдвиг уже относительный (Б).
    let written = 0, compensated = 0, maxStep = 0;
    for (let k = 0; k < n; k++) {
      const i = B.idx[k], dx = B.dX[k], dy = B.dY[k];
      if (!dx && !dy) continue;
      { const sc = M.getWorldScale(u, i) || 1, st = Math.sqrt(dx * dx + dy * dy) * sc; if (st > maxStep) maxStep = st; }   // мировой шаг (для порога пересчёта рамок)
      const p = u.parentIdx[i];
      if (p < 0 || !(u.flags[p] & 1)) u.set_target_anchor(i, u.get_target_anchor_x(i) + dx, u.get_target_anchor_y(i) + dy);
      else u.set_target_slot(i, u.get_target_slot_x(i) + dx, u.get_target_slot_y(i) + dy);
      if (u.wake) u.wake(i);
      written++;
      // ═══════════════════════════════════════════════════════════════════════════════════════════════════════
      // КОМПЕНСАЦИЯ ЗАПИНЕННЫМ ДЕТЯМ СДВИНУТОГО ТЕЛА (решение автора 05.10.2026)
      // ═══════════════════════════════════════════════════════════════════════════════════════════════════════
      // ЧТО ЭТО. Слот ребёнка хранится ОТНОСИТЕЛЬНО родителя (закон укладки). Когда стравливание двигает родителя
      // на (dx, dy) к его укладке, ВСЕ его потомки едут в мире на столько же — бесплатно, по построению. Для
      // незапиненных потомков это правильно: их укладка относительна родителю, они едут вместе с ней. Для
      // ЗАПИНЕННОГО потомка это неверно: пин означает «стою в мире, где стоял», а не «стою относительно родителя».
      //
      // СИМПТОМ (Canvas, автор): увеличил тул в sandbox до 810 px и отпустил. Укладчик положил корень комнаты по
      // центру высокой комнаты (укладочный слот 402), фаза 1 удержала корень-пин на 93 → у корня напряжение 309 вниз.
      // Тул (приоритетный, крупный → Director его не стравливает) сидел на корне со слотом 322; корень мелкий →
      // стравливается → каждый кадр едет вниз к 402 и ТАЩИТ ТУЛ ЗА СОБОЙ: цель тула 879 → 918 → 982 → 1068 при
      // укладке 866 — ОТ укладки, при стоящей камере. Факт-рамка sandbox росла вниз и накрывала review на 177 px,
      // хотя по целям наложения не было. Фаза 2 чинит такое только в кадре перекладки; между перекладками — некому.
      //
      // КАК. Сразу после записи сдвига родителя — каждому его ПРЯМОМУ ребёнку-пину слот −= (dx, dy): мировая
      // позиция пина не меняется. Его собственное напряжение при этом честно растёт на величину сдвига родителя
      // (укладка пина относительна родителю и тоже уехала) — и будет стравлено ЕГО СОБСТВЕННЫМ запросом, когда
      // Director его выдаст (камера двинулась / нода стала мельче). Тот же приём, что в reframe_rooms_after_stab:
      // комната сдвинулась — слоты детей на −Δ, члены в мире на месте.
      //
      // ПОЧЕМУ ТОЛЬКО ПРЯМЫЕ ДЕТИ. Компенсация прямого ребёнка-пина автоматически удерживает всё его поддерево
      // (оно относительно него). Незапиненный прямой ребёнок едет с родителем — и его поддерево тоже; если глубже
      // есть пин, он получит компенсацию тогда, когда стравливание сдвинет ЕГО родителя (а не деда) — дед же сдвинул
      // ребёнка, и это сдвиг «вместе с укладкой», законный.
      //
      // ПОЧЕМУ НЕ В ФИЗИКЕ (б) И НЕ ЧЕРЕЗ translateKids. Буфер физики работает в мировых и переносит поддерево за
      // родителем как раз чтобы столкновения считались по актуальным местам — это про геометрию шага. Здесь же —
      // про смысл записи: что означает «пин» при движении предка. Запись одна, читается в одном месте, ОТКАТ:
      // CFG.relaxCompensatePinnedKids = false.
      if (CFG.relaxCompensatePinnedKids !== false) {
        for (let c = u.firstChild[i]; c >= 0; c = u.nextSibling[c]) {
          if (!(u.flags[c] & 1) || !(u.get_pin_weight(c) > 0)) continue;
          if (mark[c] & 1) continue;                        // ребёнок сам ведомый в этом кадре — его сдвиг уже посчитан физикой относительно родителя
          u.set_target_slot(c, u.get_target_slot_x(c) - dx, u.get_target_slot_y(c) - dy);
          if (u.wake) u.wake(c);
          compensated++;
        }
      }
    }
    stats.записей = written; stats.компенсированоДетей = compensated; stats.максШаг = maxStep;
    // РАЗВОДКА КОРНЕВЫХ ПОСЛЕ ТЯГИ. Опорная — корневая комната, которую тяга не трогала.
    stats.разводкаСдвинуто = 0; stats.наложеноДо = 0; stats.наложеноПосле = 0;
    if (written && demiurge && demiurge.stabilize_third_tact_rooms_calculation) {
      const touched = B.mark;
      demiurge.stabilize_third_tact_rooms_calculation(false, { force: true, noRequest: (r) => !touched[r] });
      const s3 = u.stats.stab3;
      if (s3 && s3.источник === 'relax') { stats.разводкаСдвинуто = s3.сдвинуто; stats.наложеноДо = s3.наложеноДо; stats.наложеноПосле = s3.наложеноПосле; stats.опорная = s3.опорная; }
    }
    u.clear_relax_requests();
    return written;
  }

  // ПРОБА ОДНОГО ТЕЛА для консоли (узелки — бусины без тултипа): Graph.Relax.probe(engine.universe, i).
  // Скоуп чтения открывает сама — прибор. Мир передаётся явно: модуль не знает, какой движок «главный».
  function probe(u, i) {
    if (!u) return null;
    const S = u.scope; S.layoutRead++;
    let own, absA, absB;
    try { own = ownTension(u, i); M.localTargetToWorld(u, i, _a); M.localLayoutToWorld(u, i, _b); absA = _a.slice(); absB = _b.slice(); } finally { S.layoutRead--; }
    const kids = []; for (let c = u.firstChild[i]; c >= 0; c = u.nextSibling[c]) kids.push(c);
    return { тело: i, цель: absA.map(v => +v.toFixed(2)), укладка: absB.map(v => +v.toFixed(2)),
             напряжениеСвоё: +own.toFixed(3), напряжениеАбс: +Math.hypot(absA[0] - absB[0], absA[1] - absB[1]).toFixed(3),
             пин: u.get_pin_weight(i), запрос: u.get_relax_request(i),
             узелок: u.get_target_morph(i) < 0.5, комната: u.cls[i] === Graph.Universe.CLS.ROOM, родитель: u.parentIdx[i], вКомнате: u.roomIdx[i], дети: kids };
  }

  Graph.Relax = { snapshot: snapshot, shiftLayoutAnchor: shiftLayoutAnchor, measure: measure, measureAbs: measureAbs, ownTension: ownTension, tick: tick, probe: probe, statsOf: statsOf };
})(window.Intergentum.graph);
