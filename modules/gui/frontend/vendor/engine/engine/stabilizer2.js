// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · stabilizer2.js — ВТОРОЙ ТАКТ СТАБИЛИЗАЦИИ (расталкивание). ПОДЭТАП «а»: СБОРКА/РАЗБОРКА.

   ЧТО ЭТО. Первый такт двигает ЯКОРЬ корневой комнаты, чтобы центр тяжести её запиненных нод
   остался на месте в мировых. При одном пине это идеально; при двух и больше пины разъезжаются
   друг относительно друга, потому что их взаимное расположение назначает укладчик, а у
   стабилизатора одна ручка на много точек. Второй такт занимается уже САМИМИ нодами: тянет их
   ЦЕЛЕВЫЕ мировые координаты к их ФАКТИЧЕСКИМ мировым — к тому, что уже нарисовано на экране.

   ЧТО В ЭТОМ ФАЙЛЕ СЕЙЧАС (подэтап «а»). Только ГРАНИЦЫ такта:
       СБОРКА    цели+габариты всех тел → плоские МИРОВЫЕ прямоугольники
       РАЗБОРКА  мировые центры → целевые слоты/якоря
       ПРИБОР    тождество «собрал → разобрал → ничего не изменилось» до 1e-9
   Физики здесь ПОКА НЕТ ВОВСЕ: расталкивание живёт в engine/box-physics.js и подключается
   следующим подэтапом. Поэтому tick() сейчас — тождественная операция: мир после него обязан быть
   ПОБИТОВО тем же. Это и проверяет прибор.

   ПОЧЕМУ СБОРКА И РАЗБОРКА — ОТДЕЛЬНЫЕ ФУНКЦИИ НА ГРАНИЦАХ, А НЕ «ПО ХОДУ ДЕЛА».
   Закон автора: вся кухня в МИРОВЫХ координатах, всегда. Не «шаг считается от мирового габарита» —
   а просто шаг, потому что другого габарита внутри алгоритма НЕ СУЩЕСТВУЕТ. Первую стабилизацию
   удалось написать только с пятого раза, и два-три провала были ровно из-за того, что то
   координаты, то размеры, то шаг считались не в мировых. Здесь локальное появляется дважды —
   на сборке и на разборке — и внутри решателя его негде взять.

   ГРЕП-ПРИЗНАКИ НАРУШЕНИЯ (проверять по этому файлу до приёмки; любое вхождение внутри решателя
   означает возврат к снесённой форме): slotDX/slotDY, rscale, чтение posX/posY без перехода,
   roomIdx в арифметике смещения, переменные local/rel/inRoom.

   СКОУПЫ. Пишу ТОЛЬКО цели и только обёртками (set_target_slot / set_target_anchor). Факт —
   исключительно ЧТЕНИЕ: он в скоупе целей прибит гвоздями, поэтому снимок факта не нужен
   (лишняя копия величины — лишний источник расхождения). Ни одной записи факта здесь нет. */
(function (Graph) {
  'use strict';
  // конфиг — у мира (u.cfg), модульного нет (06.10.2026, движок-компонент)
  const M = Graph.math;

  const W = {                       // единственный рабочий буфер: аллокаций в такте ноль
    n: 0, cap: 0,
    cx: null, cy: null, ex: null, ey: null,
    role: null, tx: null, ty: null, parent: null, idx: null, slot: null, depth: null, order: null,
    isRoom: null, bestX: null, bestY: null, snapX: null, snapY: null, rooms: null, nRooms: 0
  };

  // ═══ РЕФОРМА «ПО УРОВНЯМ» ═══
  // Физика решается ОТДЕЛЬНО в каждой АКТИВНОЙ комнате (в ней или глубже есть пин) — только её прямые члены. Сверху вниз
  // (спуск), затем один подъём. L — буфер ОДНОГО уровня: те же поля, что читает box-physics (n, cx, cy, ex, ey, role, tx, ty,
  // prio, skipPair; stuck и служебные _* box-physics заводит сам) + поля такта. Всё в МИРОВЫХ, как W.
  const L = { n: 0, cap: 0, skipPair: null };
  const AL = { k: null, n: 0 };     // активные комнаты (номера в W) по возрастанию глубины вложенности
  const PL = { k: null, n: 0 };     // ноды-пины такта (номера в W) — для выведенной цели комнаты
  const ACC = { outer: 0, iters: 0, pushes: 0, signFlips: 0, rolled: 0, stuck: 0, activeMax: 0,
                down: 0, up: 0, plateau: 0, maxN: 0, finalSteps: 0 };
  function growL(m) {
    if (L.cap >= m && L.cap > 0) return;
    const c = Math.max(m, 256);
    L.cx = new Float64Array(c); L.cy = new Float64Array(c); L.ex = new Float64Array(c); L.ey = new Float64Array(c);
    L.tx = new Float64Array(c); L.ty = new Float64Array(c); L.x0 = new Float64Array(c); L.y0 = new Float64Array(c);
    L.bestX = new Float64Array(c); L.bestY = new Float64Array(c); L.snapX = new Float64Array(c); L.snapY = new Float64Array(c);
    L.key = new Float64Array(c);
    L.role = new Int8Array(c); L.prio = new Int8Array(c); L.hold = new Int8Array(c); L.junk = new Int8Array(c);
    L.isRoom = new Uint8Array(c);
    L.w = new Int32Array(c); L.parent = new Int32Array(c); L.kidHead = new Int32Array(c); L.kidNext = new Int32Array(c);
    L.order = new Int32Array(c);
    L.cap = c;
  }

  function grow(cap) {
    if (W.cap >= cap && W.cap > 0) return;   // Д-5 (11.10.2026, разрешение автора): на пустом мире буферы тоже выделяются
    const c = Math.max(cap, 1024);
    W.cx = new Float64Array(c); W.cy = new Float64Array(c);
    W.ex = new Float64Array(c); W.ey = new Float64Array(c);
    W.tx = new Float64Array(c); W.ty = new Float64Array(c);
    W.role = new Int8Array(c); W.parent = new Int32Array(c);
    // П-4б (разрешение автора 17.10.2026): роль 2 — «для физики тела нет» (box-physics: sane). Свой смысл стабилизации — отдельно:
    // junk — мусор (не пишем, не держим, не откатываем); hold — запиненный узелок: коллайдера нет, решение известно — цель = факт.
    W.junk = new Int8Array(c); W.hold = new Int8Array(c);
    // реформа по уровням: члены по комнатам (CSR), метка активной комнаты и её «изменилась» (штамп такта), глубина
    // вложенности комнаты, коробки комнат до спуска, номер в буфере уровня, роль и влип из уровня (для рекордера)
    W.memHead = new Int32Array(c); W.memNext = new Int32Array(c);
    W.act = new Int32Array(c); W.chg = new Int32Array(c); W.rdepth = new Int32Array(c);
    W.box0x = new Float64Array(c); W.box0y = new Float64Array(c);
    W.lslot = new Int32Array(c); W.lrole = new Int8Array(c); W.lstuck = new Int8Array(c);
    AL.k = new Int32Array(c); PL.k = new Int32Array(c);
    W.idx = new Int32Array(c); W.slot = new Int32Array(c);
    W.depth = new Int32Array(c); W.order = new Int32Array(c);
    W.isRoom = new Uint8Array(c); W.rooms = new Int32Array(c);
    W.room = new Int32Array(c);            // Б-1 · ГРУППА СТОЛКНОВЕНИЙ: индекс комнаты тела (−1 = вне комнат)
    // Б-2 · РАМОЧНЫЕ ОТСТУПЫ КОМНАТЫ, УЖЕ В ПЛОСКИХ ЕДИНИЦАХ (сумма левого+правого и верхнего+нижнего).
    // Считаются на сборке, чтобы пересчёт внутри цикла не лез в движок.
    W.framePadW = new Float64Array(c); W.framePadH = new Float64Array(c);
    W.kidHead = new Int32Array(c); W.kidNext = new Int32Array(c);
    W.bestX = new Float64Array(c); W.bestY = new Float64Array(c);
    W.snapX = new Float64Array(c); W.snapY = new Float64Array(c);
    W.origX = new Float64Array(c); W.origY = new Float64Array(c);
    W.cap = c;
  }

  const _w2 = [0, 0], _s2 = [0, 0];

  // ── СБОРКА ────────────────────────────────────────────────────────────────────────────
  // Каждое живое тело → мировой прямоугольник: центр из АБСОЛЮТНОЙ мировой цели, полуэкстенты из
  // мировой КОРОБКИ (габарит для укладчика, не рисуемый размер: рамка комнаты собирается по
  // коробкам, и толкаться рисуемым значило бы мерить не то, чем упаковано).
  //
  // ЕДИНСТВЕННОЕ место, где живёт различие «нода / комната» по габариту:
  //   нода    — коробка ЛОГИЧЕСКАЯ → умножить на масштаб вложенности (ось РАЗМЕРА);
  //   комната — коробка УЖЕ ПЛОСКАЯ (её AABB собран из плоских членов) → умножать нельзя,
  //             иначе двойной масштаб.
  function gather(u) {
    const CFG = u.cfg;
    grow(u.count);
    const CLSR = Graph.Universe.CLS.ROOM;
    let n = 0;
    for (let i = 0; i < u.count; i++) {
      if (!(u.flags[i] & 1)) continue;
      const k = n++;
      W.idx[k] = i; W.slot[i] = k;

      M.localTargetToWorld(u, i, _w2);        // абсолютная мировая цель центра (с якорем корня внутри)
      W.cx[k] = _w2[0]; W.cy[k] = _w2[1];

      let bw = u.get_target_box_w(i), bh = u.get_target_box_h(i);
      W.isRoom[k] = (u.cls[i] === CLSR) ? 1 : 0;
      if (u.cls[i] === CLSR) {
        // Б-2 · пады в масштабе СОДЕРЖИМОГО комнаты — та же формула, что в _updateRoomFrameFor
        // и в roomFrameWorld, иначе у габарита комнаты появится третий источник.
        const ms = u.roomIdx[i] >= 0 ? (u.rscale[i] > 0 ? u.rscale[i] : 1) * 0.5 : 1;
        const FP = Graph.framePads(CFG);   // ориентация укладки: отступы активной ориентации
        W.framePadW[k] = (FP.L + FP.R) * ms;
        W.framePadH[k] = (FP.T + FP.B) * ms;
      } else { W.framePadW[k] = 0; W.framePadH[k] = 0; }
      if (u.cls[i] !== CLSR) { M.localToWorldSize(u, i, bw, bh, _s2); bw = _s2[0]; bh = _s2[1]; }
      W.ex[k] = bw / 2; W.ey[k] = bh / 2;

      // Цель ведомого — его МИРОВОЙ ФАКТ (то, что уже на экране). Факт только читается.
      M.getWorldPos(u, i, _w2);
      W.tx[k] = _w2[0]; W.ty[k] = _w2[1];

      // САНИТИЗАЦИЯ ДО ЛЮБОГО ЦИКЛА: мусор не участвует ни в детекции, ни в разводке —
      // тогда NaN не может появиться на выходе из ниоткуда.
      const ok = W.cx[k] === W.cx[k] && W.cy[k] === W.cy[k] &&
                 W.tx[k] === W.tx[k] && W.ty[k] === W.ty[k] &&
                 W.ex[k] > 0 && W.ey[k] > 0 && W.ex[k] !== Infinity && W.ey[k] !== Infinity;
      // УЗЕЛКИ ПРОЗРАЧНЫ ДЛЯ ФИЗИКИ: узелок (целевой морф
      // < 0.5, правило П-1) — роль 2: в буфере остаётся звеном цепочки (едет за предком, дети — от его места), box-physics
      // его не видит (sane), scatter ему не пишет. Было: роль 0 — мелкий толкаемый ящик, с поддеревом «снаряд».
      W.role[k] = ok && (W.isRoom[k] || !(u.get_target_morph(i) < 0.5)) ? 0 : 2;
      W.junk[k] = ok ? 0 : 1;
      W.hold[k] = (ok && W.role[k] === 2 && u.get_pin_weight(i) > 0) ? 1 : 0;   // П-4б
    }
    W.n = n;
    // orig = состояние на входе (для scatter'а: писать только тех, кто реально сдвинулся). tick ниже переписывает
    // то же самое; здесь — чтобы gather→scatter без tick (приборы стендов) тоже было тождеством.
    for (let k0 = 0; k0 < n; k0++) { W.origX[k0] = W.cx[k0]; W.origY[k0] = W.cy[k0]; }

    // Родитель — по parentIdx (цепочка ЦЕЛИ), а не по комнатам: у факта цепочка другая, и путать
    // их запрещено. Расталкиваются только СИБЛИНГИ, поэтому родитель — это всё, что нужно физике.
    for (let k = 0; k < n; k++) {
      const i = W.idx[k], p = u.parentIdx[i];
      W.parent[k] = (p >= 0 && (u.flags[p] & 1)) ? W.slot[p] : -1;
      // Б-1 · КОМНАТА ТЕЛА — ГРУППА СТОЛКНОВЕНИЙ. Храним индекс движка, не буферный: это ключ
      // группы, он сравнивается только на равенство. Мёртвая комната → −1, как и мёртвый родитель.
      const rm = u.roomIdx[i];
      W.room[k] = (rm >= 0 && (u.flags[rm] & 1)) ? rm : -1;
    }
    for (let k = 0; k < n; k++) {
      let d = 0, q = W.parent[k], g = 0;
      while (q >= 0 && g++ < 256) { d++; q = W.parent[q]; }
      W.depth[k] = d;
    }
    // Порядок разборки — по возрастанию глубины (родитель раньше ребёнка): слот ребёнка считается
    // от УЖЕ НОВОЙ мировой цели родителя. Сортировка устойчивая — детерминизм без рандомизации.
    for (let k = 0; k < n; k++) W.order[k] = k;
    const ord = Array.prototype.slice.call(W.order.subarray(0, n));
    ord.sort((a, b) => (W.depth[a] - W.depth[b]) || (a - b));
    for (let k = 0; k < n; k++) W.order[k] = ord[k];

    // РОЛИ. Пин — ведомый (кинематический: двигается только к своей цели, реакцией не смещается,
    // иначе никогда не доедет). ПРАВКА №1 (наследование роли, решение автора): каждый предок пина
    // получает роль 3 — толкает, но его не толкают и сам никуда не едет. Без этого комната
    // отъезжала ОТ того, к чему её тянет собственное содержимое, и увозила содержимое с собой
    // (замер в песочнице: верх комнаты −115 px за 60 кадров, ящики внутри — ровно на столько же).
    for (let k = 0; k < n; k++) {
      if (W.role[k] === 2) continue;
      if (u.get_pin_weight(W.idx[k]) > 0) W.role[k] = 1;
    }
    // ОТОРВАННЫЕ НОДЫ (вариант автора «(а)», 15.10.2026) — роль 3: препятствие на своём месте.
    // Замер зондом в сцене автора: запиненный сосед, которого перекладка поставила целью на место оторванной (цель
    // от факта 371 px), возвращаясь к факту, выталкивал её — единственную свободную — на (−214, +297); толчок становился
    // её новым местом. Роль 3: её не двигает никто; ведомый сосед её обходит (stuckPushesDriven), свободных она толкает.
    // Роль 1 (ведомая к своей цели) не годится: пара ведомых делит развод пополам — сдвигало бы наполовину.
    // Только тела с u.detached; остальные роли — как были. Пин у оторванной всегда 0 — с ролью 1 не пересекается.
    { const det = u.detached;
      if (det) for (let k = 0; k < n; k++) if (W.role[k] !== 2 && det[W.idx[k]]) W.role[k] = 3; }
    // ПРИОРИТЕТНОЕ ТЕЛО (решение автора 05.10.2026): флаг буфера для box-physics — в паре двух ведомых уступает не оно.
    if (!W.prio || W.prio.length < W.cap) W.prio = new Int8Array(W.cap);
    W.prio.fill(0, 0, n);
    { const pb = u.get_priority_body ? u.get_priority_body() : -1; if (pb >= 0 && W.slot[pb] >= 0) W.prio[W.slot[pb]] = 1; }
    // Б-1 · НАСЛЕДОВАНИЕ УПЁРТОСТИ КОМНАТАМИ-ПРЕДКАМИ ПИНОВ — СНЯТО реформой по уровням (решение автора 19.10.2026: на своём
    // уровне вложенная комната — равноправное твёрдое тело). Роль комнаты теперь задаёт buildLevel: активная — ведома к
    // выведенной цели (спуск) или упёрта (подъём), неактивная — толкаема.
    // Б-1 · ГРУППА СТОЛКНОВЕНИЙ — КОМНАТА, А НЕ ТИДИ-РОДИТЕЛЬ (решение автора).
    //
    // БЫЛО: `W.parent[a] !== W.parent[b]` — в разводку попадали только тела С ОДНИМ ТИДИ-РОДИТЕЛЕМ.
    // Правило приехало из песочницы, где «группа» и «родитель» были ОДНИМ И ТЕМ ЖЕ (все члены
    // группы имели одного родителя). В движке эти понятия разъехались: единица метрики и
    // вложенности — КОМНАТА, а дерево укладки — разбиение на порядок мельче.
    //
    // ЦЕНА ПРЕЖНЕГО ФИЛЬТРА, замер на плотной сцене (`stab2_dense.html`: 46 тел в комнате,
    // 4 пина в разных поддеревьях): в комнате 1051 пара, фильтр допускал 41 — 3.9%.
    // А наложения жили ровно в выброшенной части: сиблинги 0.0 px, двоюродные 92.0 px
    // (пара 43↔49). Закономерно: укладчик tidy сам ставит сиблингов с зазором, а тесно становится
    // МЕЖДУ ПОДДЕРЕВЬЯМИ разных родителей — то есть фильтр пропускал ровно то, где ничего
    // не происходит. И по критерию автора это не качество, а тупик: мышью ноды не таскаются,
    // значит наехавшие друг на друга ноды пользователь разрулить не может вообще.
    //
    // СТАЛО: одна комната = одна группа, внутри толкаются ВСЕ со ВСЕМИ, безотносительно родства,
    // а вложенная комната участвует как один большой ящик (её тело лежит в группе внешней
    // комнаты, а её содержимое — уже другая группа и снаружи не видно — герметичность бесплатно).
    //
    // ЗАПРЕТ «ПРЕДОК↔ПОТОМОК» НЕ НУЖЕН И НЕ СТАВИТСЯ. Он защищал ОДИН случай —
    // «нода всегда пересекается по AABB со СВОЕЙ комнатой, это вложенность, а не коллизия», —
    // а правило по комнате закрывает его ПО ПОСТРОЕНИЮ: у ноды комната R, а у самой R комната —
    // уровнем выше, значит группы разные и пара не рассматривается. А родитель и ребёнок
    // ВНУТРИ одной комнаты друг в друга НЕ вложены — укладчик ставит их рядом по горизонтали,
    // и это законная пара. Лишний предикат глушил бы настоящие столкновения.
    //
    // ТЕЛА БЕЗ КОМНАТЫ ИСКЛЮЧЕНЫ ЦЕЛИКОМ. Это корневые комнаты, и ими владеет ФАЗА 3
    // (разводка стопки по вертикали): двух хозяев у одной величины быть не должно.
    // Побочный эффект: Б-3 (у корневой комнаты позиция — ТОП-ЛЕВЫЙ угол рамки, а прямоугольник
    // ей строился как центр ± коробка/2, замерено 653/110/1258 px мимо) больше НИ НА ЧТО не
    // влияет во второй фазе — этот прямоугольник больше негде употребить.
    //
    // ТУМБЛЕР СТЕНДА `CFG.stab2PairScope`: 'room' (штатно) | 'parent' (прежняя форма, только для
    // замера «до/после» в одном прогоне, тот же приём, что `stab2Enabled`).
    // ОТКАТ ПРАВКИ: поставить тумблер в 'parent'.
    // РЕФОРМА ПО УРОВНЯМ: пары задаёт буфер уровня (setPairs) — все его тела члены одной комнаты, фильтр по комнате
    // выполнен построением. Тумблеры stab2PairScope и stab2PinsPassPins — с тем же смыслом, внутри уровня.
    W.skipPair = null;
    // СПИСКИ ДЕТЕЙ ОДНИМ ПРОХОДОМ (CSR-подобно, без аллокаций).
    // Без них перенос поддерева и пересчёт рамок искали детей линейным сканом всего буфера,
    // то есть O(n²) на итерацию: на 10 000 тел это сотни миллионов операций и виснувшая вкладка.
    W.kidHead.fill(-1, 0, n);
    for (let k = n - 1; k >= 0; k--) {
      const p = W.parent[k];
      if (p < 0) { W.kidNext[k] = -1; continue; }
      W.kidNext[k] = W.kidHead[p]; W.kidHead[p] = k;
    }
    // Комнаты СНИЗУ ВВЕРХ (глубокие раньше): в этом порядке идёт и перенос содержимого,
    // и пересчёт габаритов: уровень выше обязан видеть уже НОВЫЕ коробки вложенных.
    let nr = 0;
    for (let k = 0; k < n; k++) if (W.isRoom[k]) W.rooms[nr++] = k;
    const rr = Array.prototype.slice.call(W.rooms.subarray(0, nr));
    rr.sort((a, b) => (W.depth[b] - W.depth[a]) || (a - b));
    for (let k = 0; k < nr; k++) W.rooms[k] = rr[k];
    W.nRooms = nr;
    return W;
  }

  // ── РАЗБОРКА ──────────────────────────────────────────────────────────────────────────
  // Мировые центры → целевые слоты (для тела без живого родителя это ЯКОРЬ: у корня цепочки
  // «слот» и есть якорь). Обход сверху вниз по глубине.
  function scatter(u, force) {
    // УТЕЧКА 2 (найдена автором 05.10.2026 как «метание при кликах», замер: слот незапиненного ребёнка пина полз 64 → 66.7 →
    // 71.7 → 78.9 за три перекладки без изменения топологии, толчков 0). БЫЛО: слот/якорь писались ВСЕМ телам буфера из
    // мировых центров. Ребёнок пина в буфере едет за родителем (translateSubtree), а в движке его слот ОТНОСИТЕЛЬНЫЙ —
    // worldTargetToLocal честно вычитает родителя… но у float32-слотов и у тел, которых физика не трогала, запись
    // «мир → локаль» каждую перекладку добавляет остаток. СТАЛО: пишем ТОЛЬКО тем, чей СОБСТВЕННЫЙ сдвиг в буфере
    // (полный минус сдвиг родителя) ненулевой. Нетронутые — остаются на укладочных слотах ровно.
    for (let z = 0; z < W.n; z++) {
      const k = W.order[z];
      if (W.junk[k]) continue;                   // мусор не пишем: он и не участвовал (П-4б: узелок — пишем, роль 2 у него «нет в физике»)
      const dx = W.cx[k] - W.origX[k], dy = W.cy[k] - W.origY[k];
      const p = W.parent[k];
      const pdx = p >= 0 ? W.cx[p] - W.origX[p] : 0, pdy = p >= 0 ? W.cy[p] - W.origY[p] : 0;
      if (!force && Math.abs(dx - pdx) < 1e-9 && Math.abs(dy - pdy) < 1e-9) continue;   // собственного сдвига нет — слот не трогаем (force — для приборов стендов: писать всех)
      const i = W.idx[k];
      M.worldTargetToLocal(u, i, W.cx[k], W.cy[k], _s2);
      if (W.parent[k] < 0) u.set_target_anchor(i, _s2[0], _s2[1]);
      else                 u.set_target_slot(i, _s2[0], _s2[1]);
    }
  }

  // ── ТАКТ ──────────────────────────────────────────────────────────────────────────────
  // Подэтап «а»: сборка → (физики пока нет) → разборка. Тождественная операция.
  // Прибор считает НЕВЯЗКУ: насколько цели изменились после круга «в мировые и обратно».
  // Обязан быть ноль до 1e-9 — иначе конвертация не обратна себе, и всё дальнейшее бессмысленно.
  // ── МЕРА КАЧЕСТВА (подэтап «з») ────────────────────────────────────────────────────────
  // Решение автора, определяющее всю приёмку: задача В ОБЩЕМ СЛУЧАЕ РЕШЕНИЯ НЕ ИМЕЕТ. Нет
  // «получилось / не получилось» — есть МЕРА:
  //
  //     МЕРА = Σ по всем пинам  расстояние(мировая ЦЕЛЬ пина, мировой ФАКТ пина)
  //
  // Меньше — лучше решено. Ноль — идеал (цели совпали с фактами, на экране никто не пополз).
  // Только по ПИНАМ и только по ЦЕНТРАМ: стабилизация не управляет размерами, поэтому габариты
  // в оценку качества не входят вовсе. Незапиненные в меру не входят («на них пофиг, но в целом
  // они не обязаны вырасти — двигаешь только если на пути становятся»).
  //
  // ЧЕГО ЗДЕСЬ НЕТ И ПОЧЕМУ:
  //   • МАКСИМУМА вместо суммы — автор сказал «сумма». Прибор первого такта берёт максимум, это
  //     его дело; здесь мера иная величина.
  //   • ОБРАТНОЙ величины (1/d) — в идеале d = 0 и она обращается в бесконечность.
  //   • ЯКОРЯ корневой комнаты слагаемым — он внутри localTargetToWorld, забыть его негде. Именно
  //     потерянное слагаемое позиции комнаты убило четвёртую попытку.
  function measure(u) {
    let sum = 0, worst = 0, who = -1, cnt = 0;
    for (let i = 0; i < u.count; i++) {
      // П-4 (разрешение автора 16.10.2026): пин узелка в мере не участвует — физика узелок не двигает (роль 2)
      if (!(u.flags[i] & 1) || !(u.get_pin_weight(i) > 0) || u.is_bead(i)) continue;
      M.localTargetToWorld(u, i, _w2);
      const tx = _w2[0], ty = _w2[1];
      M.getWorldPos(u, i, _w2);
      const dx = tx - _w2[0], dy = ty - _w2[1];
      const d = Math.sqrt(dx * dx + dy * dy);
      if (d === d) { sum += d; cnt++; if (d > worst) { worst = d; who = i; } }
    }
    return { сумма: sum, пинов: cnt, худший: worst, кто: who };
  }

  // ── ПЕРЕНОС СОДЕРЖИМОГО ЗА ТОЛКНУТОЙ ГРУППОЙ ───────────────────────────────
  // Комната снаружи — цельный ящик; толкнули её — содержимое едет ВМЕСТЕ С НЕЙ. В движке
  // это бесплатно на записи (члены хранят слоты относительно родителя), но В МОЁМ БУФЕРЕ мир
  // плоский — значит переношу руками, иначе физика следующего шага увидит содержимое там, где
  // его уже нет.
  // det — лента u.detached (только перенос «утечки 2», см. ниже): ОТОРВАННАЯ нода за родителем
  // не едет — её и её поддерево обход пропускает. Без det (перенос за толкнутой комнатой) — как было: едет всё.
  function translateSubtree(k, dx, dy, det) {
    const st = translateSubtree._st || (translateSubtree._st = new Int32Array(16384));
    let sp = 0;
    for (let c = W.kidHead[k]; c >= 0; c = W.kidNext[c]) st[sp++] = c;
    let guard = 0;
    while (sp > 0 && guard++ < 1e7) {
      const v = st[--sp];
      if (det && det[W.idx[v]]) continue;
      W.cx[v] += dx; W.cy[v] += dy;
      for (let c2 = W.kidHead[v]; c2 >= 0 && sp < 16380; c2 = W.kidNext[c2]) st[sp++] = c2;
    }
  }

  // ПЕРЕСЧЁТ КОРОБКИ КОМНАТЫ В БУФЕРЕ (не в движке!). Разошлись внутренние — комната
  // стала другим ящиком для своего уровня. В движок габарит НЕ пишется: размер — не юрисдикция
  // стабилизации (закон автора: она работает только со смещением), а собственный источник
  // габарита рядом с укладчиковым — отдельный класс беды в этом проекте.
  function reframeRoomsInBuffer() { for (let z = 0; z < W.nRooms; z++) reframeOne(W.rooms[z]); }
  // реформа по уровням: тело прежнего цикла по одной комнате, арифметика без изменений (нужна подъёму)
  function reframeOne(g) {
    const st = reframeOne._st || (reframeOne._st = new Int32Array(65536));
    {
      let minX = 0, minY = 0, maxX = 0, maxY = 0, has = 0;
      // Б-2 · AABB ПО ВСЕМ ЧЛЕНАМ КОМНАТЫ, А НЕ ПО ПРЯМЫМ ДЕТЯМ.
      //
      // БЫЛО: `for (let c = W.kidHead[g]; c >= 0; c = W.kidNext[c])` — обход ТОЛЬКО прямых детей
      // по дереву укладки. А прямой ребёнок у комнаты ОДИН — её внутренний корень; все остальные
      // члены висят под ним. Плюс не добавлялись рамочные отступы.
      //
      // Цена: на входе в такт прямоугольник комнаты честный (коробка от укладчика, размером с
      // настоящую рамку), а СО ВТОРОЙ внешней итерации он усыхал до размера ОДНОГО тела без
      // отступов. Комната переставала толкаться по своему настоящему габариту, и сосед залезал
      // в её поля — симптом автора «нода налезла на вложенную субкомнату» (оба дети одной ноды).
      // По его же критерию это не качество, а тупик: мышью ноды не растаскиваются.
      //
      // СТАЛО: обход всего поддерева членов со СТОПОМ на вложенных комнатах — вложенная входит
      // своим прямоугольником как один большой ящик, но её нутро членами этой комнаты не является.
      // Правило один в один как в roomFrameWorld и в укладчиковом _updateRoomFrameFor: три места
      // считают одну величину, и расходиться им теперь негде.
      //
      // ОТКАТ ПРАВКИ: вернуть обход одним уровнем и убрать добавление W.framePad*.
      let sp = 0;
      for (let c = W.kidHead[g]; c >= 0; c = W.kidNext[c]) st[sp++] = c;
      let guard = 0;
      while (sp > 0 && guard++ < 1e6) {
        const v = st[--sp];
        // РОЛЬ 2 (мусор и узелки, П-2) в габарит не входит САМА, но её дети в обход идут — правило П-1, как в
        // roomFrameWorld и укладчиковом _updateRoomFrameFor. Было: `continue` до детей (нутро мусора выпадало) и узелки
        // (роль 0) в габарит входили — четвёртое место рамки расходилось с тремя после П-1. У мусора с NaN-местом дети
        // тоже NaN → сами роль 2 → пропускаются; комната-мусор как и было не раскрывается (isRoom ниже).
        if (W.role[v] !== 2) {
          const lx = W.cx[v] - W.ex[v], rx = W.cx[v] + W.ex[v];
          const ty = W.cy[v] - W.ey[v], by = W.cy[v] + W.ey[v];
          if (!has) { minX = lx; maxX = rx; minY = ty; maxY = by; has = 1; }
          else {
            if (lx < minX) minX = lx;
            if (rx > maxX) maxX = rx;
            if (ty < minY) minY = ty;
            if (by > maxY) maxY = by;
          }
        }
        if (W.isRoom[v]) continue;                     // нутро вложенной — не члены этой комнаты
        for (let c2 = W.kidHead[v]; c2 >= 0 && sp < 65530; c2 = W.kidNext[c2]) st[sp++] = c2;
      }
      if (!has) return;
      // ПРАВКА №2 · РАМКА ОБНОВЛЯЕТ ТОЛЬКО ГАБАРИТ, НЕ ПОЛОЖЕНИЕ.
      // БЫЛО: записывался и центр комнаты (cx = центр AABB содержимого), как в песочнице, где
      // рамка была чистой производной. В движке это НЕВЕРНО: положение комнаты — величина,
      // которой владеет ПЕРВЫЙ такт (якорь) или штатная стопка, а не AABB содержимого.
      // Замер поймал цену ошибки: цели сдвигались за такт на 2310px — то есть выше порога
      // катастрофы автора (>2000px), тот самый класс «ноды улетают», которым умерла первая попытка.
      // СТАЛО: обновляются только полуэкстенты (чтобы уровень выше толкался по честному
      // габариту), а центр комнаты меняется ТОЛЬКО толчками физики.
      // ОТКАТ: вернуть две строки присвоения cx/cy из AABB — и сразу вернётся сдвиг на тысячи px.
      W.ex[g] = ((maxX - minX) + W.framePadW[g]) / 2;
      W.ey[g] = ((maxY - minY) + W.framePadH[g]) / 2;
    }
  }

  // Мера УРОВНЯ: цель ведомого (cx,cy) против его цели такта (tx,ty) — факт пина или выведенная цель активной комнаты.
  function measureL() {
    let s = 0;
    for (let j = 0; j < L.n; j++) {
      if (L.role[j] !== 1) continue;
      const dx = L.cx[j] - L.tx[j], dy = L.cy[j] - L.ty[j];
      s += Math.sqrt(dx * dx + dy * dy);
    }
    return s;
  }

  // РАЗМЕТКА УРОВНЕЙ: члены по комнатам; пины; активные комнаты — от каждого пина и удержанного узелка вверх по комнатам.
  function markLevels() {
    const T = (W.stamp = (W.stamp | 0) + 1), n = W.n;
    W.memHead.fill(-1, 0, n);
    for (let k = n - 1; k >= 0; k--) {
      const r = W.room[k];
      if (r < 0) { W.memNext[k] = -1; continue; }
      const rk = W.slot[r]; W.memNext[k] = W.memHead[rk]; W.memHead[rk] = k;
    }
    AL.n = 0; PL.n = 0;
    for (let k = 0; k < n; k++) {
      const pin = W.role[k] === 1 && !W.isRoom[k];
      if (pin) PL.k[PL.n++] = k;
      if (!pin && !W.hold[k]) continue;
      let r = W.room[k], g = 0;
      while (r >= 0 && g++ < 64) {
        const rk = W.slot[r];
        if (W.act[rk] === T) break;              // выше уже размечено
        W.act[rk] = T;
        let d = 0, q = W.room[rk], g2 = 0;
        while (q >= 0 && g2++ < 64) { d++; q = W.room[W.slot[q]]; }
        W.rdepth[rk] = d; W.box0x[rk] = W.ex[rk]; W.box0y[rk] = W.ey[rk];
        AL.k[AL.n++] = rk;
        r = W.room[rk];
      }
    }
    for (let a = 1; a < AL.n; a++) {           // по возрастанию глубины вставками: активных — десятки
      const v = AL.k[a], dv = W.rdepth[v]; let b = a - 1;
      while (b >= 0 && W.rdepth[AL.k[b]] > dv) { AL.k[b + 1] = AL.k[b]; b--; }
      AL.k[b + 1] = v;
    }
    return T;
  }

  // ВЫВЕДЕННАЯ ЦЕЛЬ АКТИВНОЙ КОМНАТЫ (вариант (б), предложение автора): текущий центр + взвешенное среднее (факт − цель) по
  // нодам-пинам её поддерева (узелки не голосуют). По ТЕКУЩЕМУ W: внешние уровни уже сдвинули комнату вместе с родителем.
  function levelTarget(u, Qk, out) {
    const Qe = W.idx[Qk];
    let sw = 0, sx = 0, sy = 0;
    for (let z = 0; z < PL.n; z++) {
      const p = PL.k[z];
      let r = W.room[p], g = 0, inside = false;
      while (r >= 0 && g++ < 64) { if (r === Qe) { inside = true; break; } r = W.room[W.slot[r]]; }
      if (!inside) continue;
      const w = u.get_pin_weight(W.idx[p]);
      if (!(w > 0)) continue;
      sw += w; sx += w * (W.tx[p] - W.cx[p]); sy += w * (W.ty[p] - W.cy[p]);
    }
    out[0] = W.cx[Qk] + (sw > 0 ? sx / sw : 0); out[1] = W.cy[Qk] + (sw > 0 ? sy / sw : 0);
  }

  // ПОСТРОЕНИЕ УРОВНЯ: прямые члены комнаты Rk. Роли — по позиции члена.
  function buildLevel(u, Rk, up) {
    let m = 0;
    for (let k = W.memHead[Rk]; k >= 0; k = W.memNext[k]) m++;
    growL(m);
    const T = W.stamp;
    let j = 0;
    for (let k = W.memHead[Rk]; k >= 0; k = W.memNext[k], j++) {
      L.w[j] = k; W.lslot[k] = j;
      L.cx[j] = L.x0[j] = W.cx[k]; L.cy[j] = L.y0[j] = W.cy[k];
      L.ex[j] = W.ex[k]; L.ey[j] = W.ey[k]; L.tx[j] = W.tx[k]; L.ty[j] = W.ty[k];
      L.isRoom[j] = W.isRoom[k]; L.hold[j] = W.hold[k]; L.junk[j] = W.junk[k]; L.prio[j] = W.prio[k];
      let role;
      if (W.role[k] === 2) role = 2;                       // мусор и узелки — для физики тела нет
      else if (W.role[k] === 3) role = 3;                  // оторванная — препятствие на своём месте
      else if (W.isRoom[k]) {
        if (W.act[k] === T) {
          if (up) role = 3;                                 // подъём: уже поставлена своими пинами
          else { role = 1; levelTarget(u, k, _w2); L.tx[j] = _w2[0]; L.ty[j] = _w2[1]; }
        } else role = 0;
      } else role = W.role[k] === 1 ? 1 : 0;
      L.role[j] = role;
    }
    L.n = m;
    const Re = W.idx[Rk];
    for (j = 0; j < m; j++) { const p = W.parent[L.w[j]]; L.parent[j] = (p >= 0 && W.room[p] === Re) ? W.lslot[p] : -1; }
    for (j = 0; j < m; j++) { let d = 0, q = L.parent[j], g = 0; while (q >= 0 && g++ < 256) { d++; q = L.parent[q]; } L.key[j] = d * 1048576 + j; }
    L.key.subarray(0, m).sort();
    for (j = 0; j < m; j++) L.order[j] = L.key[j] % 1048576;   // родители раньше детей, устойчиво
    L.kidHead.fill(-1, 0, m);
    for (j = m - 1; j >= 0; j--) { const p = L.parent[j]; if (p < 0) { L.kidNext[j] = -1; continue; } L.kidNext[j] = L.kidHead[p]; L.kidHead[p] = j; }
    if (m > ACC.maxN) ACC.maxN = m;
  }

  // ПАРЫ УРОВНЯ. Основной цикл: ведомые (пины и активные комнаты) проходят сквозь друг друга, кроме пары с приоритетным
  // (stab2PinsPassPins). Финальный проход — сквозного прохода нет: у всех членов уровня равные права (решение автора, Р-1).
  const _pass = (a, b) => L.role[a] === 1 && L.role[b] === 1 && !(L.prio[a] || L.prio[b]);
  const _par = (a, b) => W.parent[L.w[a]] !== W.parent[L.w[b]];
  const _passPar = (a, b) => _pass(a, b) || _par(a, b);
  function setPairs(CFG, fin) {
    const pass = !fin && CFG.stab2PinsPassPins !== false, par = CFG.stab2PairScope === 'parent';
    L.skipPair = pass ? (par ? _passPar : _pass) : (par ? _par : null);
  }

  // перенос поддерева ВНУТРИ уровня (дерево по parentIdx среди членов комнаты); det — оторванные за родителем не едут
  function translateL(j, dx, dy, det) {
    const st = translateL._st || (translateL._st = new Int32Array(16384));
    let sp = 0;
    for (let c = L.kidHead[j]; c >= 0; c = L.kidNext[c]) st[sp++] = c;
    let guard = 0;
    while (sp > 0 && guard++ < 1e7) {
      const v = st[--sp];
      if (det && det[W.idx[L.w[v]]]) continue;
      L.cx[v] += dx; L.cy[v] += dy;
      for (let c2 = L.kidHead[v]; c2 >= 0 && sp < 16380; c2 = L.kidNext[c2]) st[sp++] = c2;
    }
  }

  // ЦИКЛ УРОВНЯ — прежний внешний цикл на буфере уровня. fin — финальный проход: цель = где встали, лучшего слепка по мере нет
  // (его задача — наложения, а не мера), стоп по «нет ни движения, ни толчков» или по бюджету stab2FinalOuter.
  const OPTS_MAIN = { drivenPairSplit: true, stuckPushesDriven: true };
  const OPTS_FIN = { drivenPairSplit: true, stuckPushesDriven: true, settleOnSplit: true };
  // диагностика: наложения пар уровня по классам ролей (только при stab2DebugLevels)
  function levelOverlaps() {
    const n = L.n, o = {};
    for (let a = 0; a < n; a++) for (let b = a + 1; b < n; b++) {
      if (L.role[a] === 2 || L.role[b] === 2) continue; if (L.skipPair && L.skipPair(a, b)) continue;
      const ox = L.ex[a] + L.ex[b] - Math.abs(L.cx[a] - L.cx[b]), oy = L.ey[a] + L.ey[b] - Math.abs(L.cy[a] - L.cy[b]);
      if (ox > 0.5 && oy > 0.5) { const k = Math.min(L.role[a], L.role[b]) + '' + Math.max(L.role[a], L.role[b]) + (L.isRoom[a] || L.isRoom[b] ? 'R' : ''); o[k] = (o[k] | 0) + 1; }
    }
    return o;
  }
  function runLevel(u, CFG, BP, fin) {
    const n = L.n, det = u.detached, carry = CFG.stab2CarryKids !== false;
    const opts = fin ? OPTS_FIN : OPTS_MAIN;
    opts.drivenPairSplit = CFG.boxDrivenPairSplit !== false; opts.stuckPushesDriven = CFG.boxStuckPushesDriven !== false;
    if (L.stuck) L.stuck.fill(0, 0, n);          // Б-8: метки «влип» — на входе каждого уровня
    const OUTER = fin ? (CFG.stab2FinalOuter == null ? 64 : +CFG.stab2FinalOuter) : (CFG.stab2Outer || 256);   // 0 — финального прохода нет (стенд)
    const K = CFG.stab2PlateauSteps || 16, EPS = CFG.stab2PlateauEps == null ? 0.5 : +CFG.stab2PlateauEps;
    const IDEAL = CFG.stab2Ideal || 0.01;
    let best = 0, ref = 0, refAt = 0, outer, why = 'бюджет';
    // ДИАГНОСТИКА УРОВНЕЙ (cfg.stab2DebugLevels, по умолчанию выкл.): при выключенной — ни замеров, ни аллокаций
    const DBG = CFG.stab2DebugLevels === true;
    const mStart = DBG ? measureL() : 0, ov0 = DBG ? levelOverlaps() : null;
    if (!fin) { best = ref = measureL(); L.bestX.set(L.cx.subarray(0, n)); L.bestY.set(L.cy.subarray(0, n)); }
    for (outer = 1; outer <= OUTER; outer++) {
      for (let j = 0; j < n; j++) { L.snapX[j] = L.cx[j]; L.snapY[j] = L.cy[j]; }
      const r = BP.step(L, opts);
      if (r.active > ACC.activeMax) ACC.activeMax = r.active;
      ACC.iters += r.iters; ACC.pushes += r.journal.length; ACC.signFlips += r.signFlips;
      if (r.rolled !== 'нет') ACC.rolled++;
      if (DBG) { let sk = 0; if (L.stuck) for (let j = 0; j < n; j++) if (L.stuck[j]) sk++; (L._steps || (L._steps = [])).push(r.rolled + '/' + r.stop + '/вл' + sk + '/т' + r.journal.length + '/ит' + r.iters); }
      // УТЕЧКА 2 (прежняя арифметика, индексы уровня): поддерево едет за сдвинувшейся нодой; удержанный узелок — на факт
      if (carry) {
        for (let z = 0; z < n; z++) {
          const j = L.order[z];
          if (L.isRoom[j] || L.junk[j]) continue;
          if (L.hold[j]) { L.cx[j] = L.tx[j]; L.cy[j] = L.ty[j]; }
          const dx = L.cx[j] - L.snapX[j], dy = L.cy[j] - L.snapY[j];
          if (!dx && !dy) continue;
          const p = L.parent[j], free = !!(det && det[W.idx[L.w[j]]]);
          const pdx = p >= 0 && !free ? L.cx[p] - L.snapX[p] : 0, pdy = p >= 0 && !free ? L.cy[p] - L.snapY[p] : 0;
          const ox = dx - pdx, oy = dy - pdy;
          if (ox || oy) translateL(j, ox, oy, det);
        }
      } else { for (let j = 0; j < n; j++) if (L.hold[j]) { L.cx[j] = L.tx[j]; L.cy[j] = L.ty[j]; } }
      if (fin) { if (r.advanced === 0 && r.journal.length === 0) { why = 'тихо'; break; } continue; }
      const m = measureL();
      if (m < best - 1e-12) { best = m; L.bestX.set(L.cx.subarray(0, n)); L.bestY.set(L.cy.subarray(0, n)); }
      if (m <= IDEAL) { why = 'идеал'; break; }    // идеал: цели встали
      if (r.advanced === 0 && r.journal.length === 0) { why = 'тихо'; break; }   // движения больше нет
      if (best < ref - EPS) { ref = best; refAt = outer; }
      else if (outer - refAt >= K) { ACC.plateau++; why = 'плато'; break; }   // ПЛАТО: K шагов лучшая мера не улучшилась на ε
    }
    const used = outer > OUTER ? OUTER : outer;
    ACC.outer += used; if (fin) ACC.finalSteps += used;
    if (!fin) { L.cx.set(L.bestX.subarray(0, n)); L.cy.set(L.bestY.subarray(0, n)); }
    let stk = 0; if (L.stuck) for (let j = 0; j < n; j++) if (L.stuck[j]) stk++;
    ACC.stuck += stk;
    if (DBG) {   // диагностика стенда: что сделал каждый уровень (по умолчанию выкл.)
      let dr = 0; for (let j = 0; j < n; j++) if (L.role[j] === 1) dr++;
      (ACC.log || (ACC.log = [])).push({ комната: L.room, вверх: L.up, финал: fin, тел: n, ведомых: dr, шагов: used, выход: why, влипло: stk, мераДо: +mStart.toFixed(2), мераПосле: +measureL().toFixed(2), налож0: ov0, налож1: levelOverlaps(), шаги: L._steps ? L._steps.slice(0, 20).join(' ') : '' }); L._steps = null;
    }
  }

  // РЕШЕНИЕ ОДНОЙ КОМНАТЫ: основной цикл → финальный проход → в W → нутро сдвинутых вложенных комнат едет с ними.
  function solveLevel(u, CFG, BP, Rk, up) {
    buildLevel(u, Rk, up);
    L.room = W.idx[Rk]; L.up = up;
    if (!L.n) return;
    setPairs(CFG, false); runLevel(u, CFG, BP, false);
    for (let j = 0; j < L.n; j++) if (L.role[j] === 1) { L.tx[j] = L.cx[j]; L.ty[j] = L.cy[j]; }
    setPairs(CFG, true); runLevel(u, CFG, BP, true);
    for (let j = 0; j < L.n; j++) {
      const k = L.w[j];
      W.cx[k] = L.cx[j]; W.cy[k] = L.cy[j];
      W.lrole[k] = L.role[j]; W.lstuck[k] = (L.stuck && L.stuck[j]) ? 1 : 0;
    }
    // нутро вложенной комнаты в уровень не входит; его связь с уровнем — «едет со своей комнатой», перенос линейный
    for (let j = 0; j < L.n; j++) {
      if (!L.isRoom[j]) continue;
      const dx = L.cx[j] - L.x0[j], dy = L.cy[j] - L.y0[j];
      if (dx || dy) translateSubtree(L.w[j], dx, dy);
    }
    if (up) ACC.up++; else ACC.down++;
  }

  // ПРИБОР — у МИРА (u.stats.stab2), не у модуля (06.10.2026, движок-компонент): счётчики копятся между тактами.
  function statsOf(u) {
    return u.stats.stab2 || (u.stats.stab2 = { такты: 0, тел: 0, максГлубина: 0, невязкаСлот: 0, невязкаМир: 0, ктоСлот: -1, ктоМир: -1,
                                               мераДо: 0, мераПосле: 0, пинов: 0, худшийПинДо: 0, худшийПинПосле: 0, ктоХудший: -1 });
  }

  function tick(u) {
    const CFG = u.cfg, stats = statsOf(u);
    u.check_target_scope();                      // писать цели можно только в своём скоупе

    // МЕРА ДО второго такта — то есть СОСТОЯНИЕ ПОСЛЕ ПЕРВОГО. Именно с ним сравнивается
    // результат (решение автора: «стало лучше — это результат второго такта относительно
    // первого»), а не с идеалом и не с голым движком. Снимается В КОНЦЕ такта, в одном кадре:
    // факт запечатлён, цели только что посчитаны — никаких 300 кадров жизни мира в этой величине нет.
    // T0 · РАННИЙ ВЫХОД (реформа по уровням): нет ни одного пина — физике нечего держать. Эквивалентно прежнему пути
    // (цикл не шёл, разборка писала только собственные сдвиги — их нет), но без сборки мира.
    { let any = 0;
      for (let i = 0; i < u.count; i++) if ((u.flags[i] & 1) && u.get_pin_weight(i) > 0) { any = 1; break; }
      if (!any) { stats.такты++; stats.пустых = (stats.пустых | 0) + 1; stats.ведомых = 0; stats.внешних = 0; stats.мсТакта = 0; return true; } }

    const m0 = measure(u);

    gather(u);

    let ws = 0, wsWho = -1, deep = 0;
    const before = tick._b || (tick._b = { x: new Float64Array(0), y: new Float64Array(0) });
    if (before.x.length < W.n) { before.x = new Float64Array(W.n + 256); before.y = new Float64Array(W.n + 256); }
    for (let k = 0; k < W.n; k++) {
      const i = W.idx[k];
      before.x[k] = (W.parent[k] < 0) ? u.get_target_anchor_x(i) : u.get_target_slot_x(i);
      before.y[k] = (W.parent[k] < 0) ? u.get_target_anchor_y(i) : u.get_target_slot_y(i);
      if (W.depth[k] > deep) deep = W.depth[k];
    }

    // ── ВНЕШНИЙ ЦИКЛ · РАСТАЛКИВАНИЕ ──────────────────────────────────────
    // Одна итерация = шаг ведомых → разводка сиблингов → содержимое едет за толкнутой
    // группой → пересчёт коробок комнат СНИЗУ ВВЕРХ → мера и ЛУЧШИЙ СЛЕПОК.
    // Порядок не произволен: мера, снятая до переноса или до пересчёта габаритов, описывает
    // мир, которого нет. Лучший слепок покрывает ВСЕ тела буфера, а не только активные:
    // иначе мир соберётся из двух разных моментов времени.
    // Задача решения НЕ ИМЕЕТ в общем случае, поэтому бюджет — не аварийный обрыв, а бюджет
    // поиска: на выходе отдаём ЛУЧШЕЕ виденное состояние, а не то, где остановились.
    for (let k0 = 0; k0 < W.n; k0++) { W.origX[k0] = W.cx[k0]; W.origY[k0] = W.cy[k0]; }

    const BP = window.Intergentum.graph.Boxes;
    // Б-8 · ДЕФЕКТ 2 · МЕТКИ «ВЛИП» СНИМАЮТСЯ НА ВХОДЕ В КАЖДЫЙ ТАКТ.
    //
    // БЫЛО: не снимались вообще. `W` — постоянный буфер модуля, `W.stuck` создаётся один раз в
    // box-physics и только растёт. Значит пин, влипший ОДИН раз, больше не тянулся НИКОГДА:
    // step() пропускал его по `if (W.role[i] !== 1 || !sane(W,i) || W.stuck[i]) continue;`.
    // Симптом автора «запинен, а уехал»: роль 1, мера его считает, HUD рисует белый тумблер —
    // а физика его не касается. Замер: такты 412 · ведомых 13 · ВЛИПЛО 13 · откатов 0 (то есть
    // в этом такте откатa не было вовсе, метки приехали из прошлых).
    //
    // Внутри ОДНОГО такта «выбывание окончательно» — решение автора и остаётся как есть.
    // Между тактами — нет: «состав тянущихся пересчитывается каждую итерацию, потому что
    // он доехал, а через 17 тактов снаружи его комнаты проплыла жирная нода».
    //
    // ЗАОДНО УМИРАЕТ ДЕФЕКТ 3: метка индексируется НОМЕРОМ В БУФЕРЕ, а состав сборки меняется при
    // каждом рождении и смерти, поэтому устаревшая метка переезжала на постороннее тело. Обнуление
    // на входе делает такой переезд невыразимым.
    // РЕФОРМА ПО УРОВНЯМ: метки «влип» живут в буфере уровня и снимаются на входе каждого уровня (runLevel) — смысл Б-8 тот же.
    const t0ms = (typeof performance !== 'undefined' && performance.now) ? performance.now() : 0;
    let driven = 0, activeMax = 0, held = 0;
    for (let k = 0; k < W.n; k++) { if (W.role[k] === 1) driven++; if (W.hold[k]) held++; }

    let outer = 0, iters = 0, pushes = 0, signFlips = 0, stuckN = 0, rolled = 0, nActive = 0;
    ACC.outer = ACC.iters = ACC.pushes = ACC.signFlips = ACC.rolled = ACC.stuck = ACC.activeMax = 0;
    ACC.down = ACC.up = ACC.plateau = ACC.maxN = ACC.finalSteps = 0; ACC.log = null;
    W.lrole.fill(-1, 0, W.n); W.lstuck.fill(0, 0, W.n);
    if (BP && (driven > 0 || held > 0) && CFG.stab2Physics !== false) {   // П-4б: одни удержанные узелки — тоже такт
      // коробки комнат — по содержимому до спуска (как прежний цикл пересчитывал на каждом шаге): целевая коробка укладчика
      // отстаёт, если слоты двигали стабилизация и стравливание без перекладки, — по ней уровень видел ложные наложения
      reframeRoomsInBuffer();
      const T = markLevels();
      nActive = AL.n;
      // СПУСК — сверху вниз по вложенности: каждая активная комната решается со своими прямыми членами
      for (let z = 0; z < AL.n; z++) solveLevel(u, CFG, BP, AL.k[z], false);
      // ПОДЪЁМ (один проход, решение автора): коробка вложенной изменилась больше порога → перерешать уровень над ней
      const TH = CFG.stab2AscentPx == null ? 1 : +CFG.stab2AscentPx;
      const changed = (k) => Math.max(Math.abs(W.ex[k] - W.box0x[k]), Math.abs(W.ey[k] - W.box0y[k])) > TH;
      for (let z = AL.n - 1; z >= 0; z--) reframeOne(AL.k[z]);              // глубокие раньше
      for (let z = 0; z < AL.n; z++) { const q = AL.k[z]; if (W.room[q] >= 0 && changed(q)) W.chg[q] = T; }
      for (let z = AL.n - 1; z >= 0; z--) {
        const P = AL.k[z];
        let need = false;
        for (let k = W.memHead[P]; k >= 0; k = W.memNext[k]) if (W.isRoom[k] && W.chg[k] === T) { need = true; break; }
        if (!need) continue;
        solveLevel(u, CFG, BP, P, true);
        reframeOne(P);
        if (W.room[P] >= 0 && changed(P)) W.chg[P] = T;
      }
      outer = ACC.outer; iters = ACC.iters; pushes = ACC.pushes; signFlips = ACC.signFlips;
      stuckN = ACC.stuck; rolled = ACC.rolled; activeMax = ACC.activeMax;
      // КОРОБКИ КОМНАТ В ДВИЖОК НЕ ПИШЕМ — только ЦЕНТРЫ (слоты/якоря). Размер не юрисдикция стабилизации.
    }

    // ── ПОТОЛОК СДВИГА: НА ОДНУ ИТЕРАЦИЮ, А НЕ НА СУММУ ЗА ТАКТ (уточнение автора) ───────
    // МОЯ ОШИБКА, СНЯТА: здесь стоял кламп СУММАРНОГО смещения цели за такт в 1/3 габарита тела.
    // Автор уточнил: потолок нужен на ОДНУ итерацию микросдвига внутри физики; суммарно тело
    // обязано доезжать до своего факта — в этом и смысл второго такта.
    // Цена ошибки, поймана замером: кейс автора просел с «tool уехал 0.0px» до 89.3px, а
    // расстояние между пинами разъехалось 139.4 → 228.2px — пин не мог догнать свой факт.
    // ПОТОЛОК НА ИТЕРАЦИЮ УЖЕ СТОИТ в box-physics и СТРОЖЕ требуемого:
    //     шаг = min(0.1 × габарит ведомого, 0.5 × меньший экстент соседа в заметённой полосе)
    // то есть десятая габарита против трети. Поэтому суммарные 718px за такт — не рывок, а сумма
    // многих микросдвигов: законный доезд цели к факту.
    // Справка остаётся числом в статистике (максСдвигЦели), гейта на неё нет.
    { let ms = 0;
      for (let k = 0; k < W.n; k++) {
        if (W.junk[k]) continue;
        const dx = W.cx[k] - W.origX[k], dy = W.cy[k] - W.origY[k];
        const d = Math.sqrt(dx * dx + dy * dy);
        if (d > ms) ms = d;
      }
      stats.максСдвигЦели = ms; stats.клампов = 0; }

    scatter(u);

    for (let k = 0; k < W.n; k++) {
      if (W.junk[k]) continue;
      const i = W.idx[k];
      const ax = (W.parent[k] < 0) ? u.get_target_anchor_x(i) : u.get_target_slot_x(i);
      const ay = (W.parent[k] < 0) ? u.get_target_anchor_y(i) : u.get_target_slot_y(i);
      const d = Math.max(Math.abs(ax - before.x[k]), Math.abs(ay - before.y[k]));
      if (d > ws) { ws = d; wsWho = i; }
    }
    // Второе тождество, независимое от первого: пересобранная МИРОВАЯ цель обязана совпасть с той,
    // что собрали до разборки. Проверять только слоты недостаточно — слоты могли сойтись, а
    // цепочка собираться иначе.
    // ТАКТ ТЕПЕРЬ ДВИГАЕТ ЦЕЛИ, поэтому тождество слотов больше не гейт, а СПРАВКА:
    // «насколько сдвинулись цели за этот такт». Гейтом осталась только невязка МИРОВОЙ ЦЕЛИ:
    // то, что разборка воспроизводит именно те мировые центры, которые посчитала физика.
    let wm = 0, wmWho = -1;
    for (let k = 0; k < W.n; k++) {
      if (W.junk[k]) continue;
      const i = W.idx[k];
      M.localTargetToWorld(u, i, _w2);
      const d = Math.max(Math.abs(_w2[0] - W.cx[k]), Math.abs(_w2[1] - W.cy[k]));
      if (d > wm) { wm = d; wmWho = i; }
    }

    // ОДИН ГЛАВНЫЙ ГЕЙТ В САМОМ ТАКТЕ: мера НЕ ИМЕЕТ ПРАВА ВЫРАСТИ. Если выросла — такт
    // усиливает тряску вместо того, чтобы её снижать, и его результат ОТКАТЫВАЕТСЯ целиком: лучше
    // остаться с результатом первого такта, чем вернуть наружу более трясучий мир.
    // Лучший слепок делает такой случай признаком БАГА, а не невезения со сценой.
    const m1 = measure(u);
    if (m1.сумма > m0.сумма + 1e-9) {
      for (let z = 0; z < W.n; z++) {
        const k = W.order[z];
        if (W.junk[k]) continue;                 // П-4б: узелки откатываются вместе с нодами
        const i = W.idx[k];
        if (W.parent[k] < 0) u.set_target_anchor(i, before.x[k], before.y[k]);
        else                 u.set_target_slot(i, before.x[k], before.y[k]);
      }
      stats.откатПоМере = (stats.откатПоМере | 0) + 1;
      stats.мераПосле = m0.сумма;
    } else stats.мераПосле = m1.сумма;
    stats.такты++; stats.тел = W.n; stats.максГлубина = deep;
    stats.невязкаСлот = ws; stats.ктоСлот = wsWho;
    stats.невязкаМир = wm; stats.ктоМир = wmWho;
    stats.мераДо = m0.сумма; stats.пинов = m1.пинов;
    stats.худшийПинДо = m0.худший; stats.худшийПинПосле = m1.худший; stats.ктоХудший = m1.кто;
    stats.внешних = outer; stats.итераций = iters; stats.толчков = pushes;
    stats.знакНеверен = signFlips; stats.влипло = stuckN; stats.откатов = rolled;
    stats.ведомых = driven; stats.сдвинулоСлот = ws;
    stats.активноеМножество = activeMax;
    stats.уровнейСпуск = ACC.down; stats.уровнейПодъём = ACC.up; stats.плато = ACC.plateau; stats.шаговВсего = ACC.outer;
    stats.уровни = ACC.log; stats.шаговФинал = ACC.finalSteps; stats.телВУровнеМакс = ACC.maxN; stats.активныхКомнат = nActive;
    { const t1 = (typeof performance !== 'undefined' && performance.now) ? performance.now() : 0;
      stats.мсТакта = t1 - t0ms;
      if (stats.мсТакта > (stats.мсМакс || 0)) stats.мсМакс = stats.мсТакта; }
    return true;
  }

  // ── РАМКА КОМНАТЫ В МИРОВЫХ (подэтап «ж») ─────────────────────────────────────────────
  // Прямое указание автора: «не рассчитывать компенсации каких-то там дельт, а тупо считать рамку
  // комнаты в мировых координатах и её присваивать. Все эти дельты обычно приводят к
  // непредсказуемому поведению и багам».
  //
  // Поэтому существующую _updateRoomFrameFor внутри такта звать НЕЛЬЗЯ: она думает в локальных и,
  // посчитав AABB, НОРМАЛИЗУЕТ слоты прямых детей (у корневой сдвигает на −lx, чтобы локальный нуль
  // сел на левый-верх рамки). Для укладчика это безобидно — он и слоты ставит сам. Для второго
  // такта это капкан: я растолкал ноды, позвал пересчёт, и он сдвинул всё содержимое ровно на ту
  // величину, которую я минимизирую.
  //
  // Обход повторяет укладчиков ОДИН В ОДИН, иначе сравнивать нечего:
  //   • только ЧЛЕНЫ комнаты (её прямые дети и их поддеревья), НЕ спускаясь внутрь вложенных комнат;
  //   • AABB по КОРОБКАМ (габарит для укладчика), а не по рисуемому размеру;
  //   • коробка тела ЛОГИЧЕСКАЯ → в мировые через ось РАЗМЕРА; коробка комнаты УЖЕ мировая;
  //   • пады в масштабе СОДЕРЖИМОГО комнаты (вдвое мельче её собственного, если вложенная).
  //
  // РИСК, КОТОРЫЙ ЭТО СОЗДАЁТ, И ПРИБОР ПОД НЕГО: габарит рамки получает ВТОРОЙ ИСТОЧНИК —
  // укладчик считает своей формулой, я своей. В проекте это отдельный класс беды (этаж Э6
  // «габарит комнаты — один источник»), поэтому под сборку сразу поставлен прибор-тождество:
  // на НЕПОДВИЖНОЙ сцене моя мировая рамка обязана совпасть с укладчиковой до 0.1px. Расходится —
  // красный, и это не «допуск подкрутить», а признак того, что я считаю не то.
  function roomFrameWorld(u, r, out4) {
    const CFG = u.cfg;
    const CLSR = Graph.Universe.CLS.ROOM;
    if (u.cls[r] !== CLSR) return null;
    const ms = u.roomIdx[r] >= 0 ? u.rscale[r] * 0.5 : 1;
    const FP = Graph.framePads(CFG);   // ориентация укладки (П-2)
    const FL = FP.L * ms, FT = FP.T * ms, FR = FP.R * ms, FB = FP.B * ms;
    let minX = 0, minY = 0, maxX = 0, maxY = 0, has = 0;
    const stack = roomFrameWorld._st || (roomFrameWorld._st = new Int32Array(4096));
    let sp = 0;
    for (let c = u.firstChild[r]; c >= 0; c = u.nextSibling[c]) stack[sp++] = c;
    let guard = 0;
    while (sp > 0 && guard++ < 65536) {
      const v = stack[--sp];
      if (!(u.flags[v] & 1)) continue;
      const isRoom = u.cls[v] === CLSR;
      // УЗЕЛКИ РАМКЕ НЕ НУЖНЫ: охват дают ноды и
      // вложенные комнаты, дети узелка в обход идут. То же правило, что у укладчика (_updateRoomFrameFor) и фактической
      // рамки. Было: охват ловил и парящих — слот 0 у парящей с родителем-комнатой = угол рамки, переподгонка его не
      // компенсирует, точка уезжает с углом → рамка росла ступенькой на каждой переподгонке (Д-33 §1.2).
      if (isRoom || !(u.get_target_morph(v) < 0.5)) {
        M.localTargetToWorld(u, v, _w2);
        let bw = u.get_target_box_w(v), bh = u.get_target_box_h(v);
        if (!isRoom) { M.localToWorldSize(u, v, bw, bh, _s2); bw = _s2[0]; bh = _s2[1]; }
        const hx = bw / 2, hy = bh / 2;
        if (!has) { minX = _w2[0] - hx; maxX = _w2[0] + hx; minY = _w2[1] - hy; maxY = _w2[1] + hy; has = 1; }
        else {
          if (_w2[0] - hx < minX) minX = _w2[0] - hx;
          if (_w2[0] + hx > maxX) maxX = _w2[0] + hx;
          if (_w2[1] - hy < minY) minY = _w2[1] - hy;
          if (_w2[1] + hy > maxY) maxY = _w2[1] + hy;
        }
      }
      if (isRoom) continue;                      // нутро вложенной комнаты — не члены этой
      for (let cc = u.firstChild[v]; cc >= 0 && sp < 4090; cc = u.nextSibling[cc]) stack[sp++] = cc;
    }
    if (!has) return null;
    out4[0] = minX - FL; out4[1] = minY - FT;                    // левый-верх рамки в МИРОВЫХ
    out4[2] = (maxX - minX) + FL + FR; out4[3] = (maxY - minY) + FT + FB;   // размер в МИРОВЫХ
    return out4;
  }

  Graph.PhysStab2 = { gather: gather, scatter: scatter, tick: tick, statsOf: statsOf, world: W,
                    roomFrameWorld: roomFrameWorld, measure: measure };
})(window.Intergentum.graph);
