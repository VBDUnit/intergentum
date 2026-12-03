// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · contour.js — КОНТУРНЫЙ УКЛАДЧИК (подэтап 1.6).

   Заменяет уровневый tidy (engine/layout.js) как сердце выравнивателя. Конструкция задана
   отдельной спецификацией укладчика и исполнена как есть; отклонений нет.

   ЧТО ЗДЕСЬ НЕТ И БОЛЬШЕ НИКОГДА НЕ БУДЕТ: понятий «уровень» и «глубина» в разведении.
   В уровневом укладчике гарантия «без наложений» держалась на однородном шаге по X — тела
   разных глубин наезжали, когда шаг переставал быть однородным (узелок 40 против ноды 260,
   а с этапом 2 — ресайз мышью). Разведение идёт по НАСТОЯЩИМ занятым интервалам, через контуры.

   КОНТУР — кусочно-постоянная функция «занятая граница по Y как функция X»: массив пар
   (xEnd, y), отсортированный по xEnd. У каждого поддерева ДВА контура: верхний (минимальный
   занятый y) и нижний (максимальный). Контур листа с коробкой (L,T,W,H):
   верхний = [(L+W, T)], нижний = [(L+W, T+H)].

   ОСИ: глубина растёт по X (ребёнок правее родителя), сиблинги стопкой по Y. Всё в локали
   корневой комнаты, от нуля; масштабы вложенных уже впечены в коробки (1.4/1.5).

   X РВАНЫЙ: left(ci) = right(v) + hGap — ребёнок начинается сразу за СВОИМ родителем, а не
   в общей колонке уровня. Коллизии ловит Y-разведение по контурам, которым до X-выравнивания
   дела нет.

   СЛОЖНОСТЬ: плоские массивы-контуры со слиянием, O(N · средняя длина контура) ≈ O(N log N)
   на реальных деревьях. Нити (строгая линейность из литературы) НЕ делаются намеренно —
   простота отладки дороже асимптотики; арбитр — перф-приёмка (бюджет ≤ 3× от 4.9мс@10k).  */

(function () {
  const Graph = window.Intergentum.graph;
  if (Graph.__loaded_contour) return;
  Graph.__loaded_contour = 1;

  // Реестр скрэтча на Вселенную: ни одной аллокации в горячем пути перекладки.
  const REG = new WeakMap();

  // СЧЁТЧИК РАБОТЫ вместо секундомера. Приёмка сложности не может опираться на performance.now():
  // в песочнице таймер округляется до нуля (замер: 200 полных перекладок 10k тел → 0мс). Работа
  // же считается точно и не зависит от машины: nodes — посещённые узлы, mergeSteps — элементарные
  // шаги слияния контуров. Линейность видна как ограниченность mergeSteps/nodes, квадратичность —
  // как рост этого отношения с размером сцены.
  // ПРИБОР-ИНСТРУМЕНТ (как WorldGuard), не состояние мира: «работа с последнего resetStats()» — стенд сбрасывает
  // и читает в одном синхронном куске, другой движок вклиниться не может. Поэтому остаётся модульным (06.10.2026).
  const STAT = { nodes: 0, mergeSteps: 0 };

  function ensure(u) {
    let s = REG.get(u);
    const cap = u.cap;
    if (s && s.cap >= cap) return s;
    s = {
      cap: cap,
      // локальные результаты обхода
      lx: new Float64Array(cap), ly: new Float64Array(cap),   // локаль узла в системе ЕГО РОДИТЕЛЯ
      // контуры поддерева: индекс начала/длина в общем пуле пар
      topAt: new Int32Array(cap), topN: new Int32Array(cap),
      botAt: new Int32Array(cap), botN: new Int32Array(cap),
      // пул пар контуров (xEnd, y). Растёт по мере надобности, не переиспользуется между узлами
      // в пределах одного прохода: контур родителя — новая запись поверх (детские уже влиты).
      poolX: new Float64Array(cap * 4), poolY: new Float64Array(cap * 4), poolN: 0,
      // рабочие буферы слияния
      mAX: new Float64Array(cap * 2), mAY: new Float64Array(cap * 2), mAN: 0,
      mBX: new Float64Array(cap * 2), mBY: new Float64Array(cap * 2), mBN: 0,
      // стек обхода
      stV: new Int32Array(cap + 8), stPh: new Int32Array(cap + 8), stCur: new Int32Array(cap + 8),
      // дети узла (для центровки и префиксных сумм)
      kids: new Int32Array(cap), kidsN: 0,
      absAt: new Int32Array(cap)
    };
    REG.set(u, s);
    return s;
  }

  function growPool(s, need) {
    if (s.poolN + need <= s.poolX.length) return;
    let n = s.poolX.length * 2;
    while (s.poolN + need > n) n *= 2;
    const nx = new Float64Array(n); nx.set(s.poolX); s.poolX = nx;
    const ny = new Float64Array(n); ny.set(s.poolY); s.poolY = ny;
  }

  function makeEnv(u) {
    const s = ensure(u);
    const CFG = u.cfg, CLSR = Graph.Universe.CLS.ROOM;
    const fc = u.firstChild, ns = u.nextSibling, cls = u.cls, flags = u.flags;
    const rs = u.rscale, padX = u.padX, padY = u.padY;
    // КОРОБКА читается через аксессоры (прямой доступ к лентам запрещён, §2.1)
    const box = (i) => u.get_target_box_w(i), boxH = (i) => u.get_target_box_h(i);

    // Коробка узла в ПЛОСКИХ единицах: у тела логическая × rscale, у комнаты уже плоская (1.5).
    function bwRaw(v) { return cls[v] === CLSR ? box(v) : box(v) * rs[v]; }
    function bhRaw(v) { return cls[v] === CLSR ? boxH(v) : boxH(v) * rs[v]; }
    // ОРИЕНТАЦИЯ. Алгоритм симметричен по осям: в 'v' он работает в ТРАНСПОНИРОВАННОЙ
    // системе — «X» укладчика есть ось глубины (мировой Y), «Y» укладчика — ось сиблингов (мировой X). Транспонирование
    // только на границах: коробка на входе (bw ↔ bh) и слот на выходе (slotOut). Пады НЕ меняются местами: hGap — зазор
    // вдоль глубины, vGap — между сиблингами, в обеих ориентациях. Выбор — ссылками один раз, в обходе ветвлений нет.
    const V = CFG.layoutOrientation === 'v';
    const bw = V ? bhRaw : bwRaw, bh = V ? bwRaw : bhRaw;
    const slotOut = V ? function (c, a, b) { u.set_target_slot(c, b, a); } : function (c, a, b) { u.set_target_slot(c, a, b); };

    // Зазор пары — сумма личных падов (тот же смысл, что в уровневом укладчике).
    function hGap(a, b) { return padX[a] + padX[b]; }
    function vGap(a, b) { return padY[a] + padY[b]; }

    // ── слияние контуров ──────────────────────────────────────────────────────
    // Оба входа — кусочно-постоянные по X массивы (xEnd, y), отсортированные по xEnd.
    // merge-scan двумя указателями; op = +1 → поточечный max (нижние контуры),
    // op = −1 → поточечный min (верхние). Результат в буфер out{X,Y,N}.
    function mergeInto(aX, aY, aN, bX, bY, bN, outX, outY, op) {
      let i = 0, j = 0, n = 0;
      STAT.mergeSteps += aN + bN;
      let lastY = NaN;
      while (i < aN || j < bN) {
        const ax = i < aN ? aX[i] : Infinity;
        const bx = j < bN ? bX[j] : Infinity;
        const x = ax < bx ? ax : bx;
        // значение на этом интервале: если один из контуров закончился — берём другой
        let y;
        if (i >= aN) y = bY[j];
        else if (j >= bN) y = aY[i];
        else y = op > 0 ? (aY[i] > bY[j] ? aY[i] : bY[j]) : (aY[i] < bY[j] ? aY[i] : bY[j]);
        // склейка равных значений — контур не пухнет на однородных участках
        if (n > 0 && y === lastY) outX[n - 1] = x;
        else { outX[n] = x; outY[n] = y; n++; lastY = y; }
        if (ax <= bx) i++;
        if (bx <= ax) j++;
      }
      return n;
    }

    // Требуемый сдвиг ci вниз: max по ПЕРЕСЕКАЮЩИМСЯ X-интервалам (merged.bottom + vGap − ci.top).
    // Сравнение идёт с контуром ВСЕЙ уложенной группы, а не с последним соседом — этим ловятся
    // «длинные» поддеревья, нависающие через несколько сиблингов (приёмка «нода 20× в середине»).
    function requiredShift(mX, mY, mN, tX, tY, tN, gap) {
      if (!mN || !tN) return 0;
      let i = 0, j = 0, best = -Infinity, prevX = -Infinity;
      while (i < mN && j < tN) {
        const x0 = prevX, x1 = Math.min(mX[i], tX[j]);
        if (x1 > x0) {                       // непустой общий интервал
          const d = mY[i] + gap - tY[j];
          if (d > best) best = d;
        }
        prevX = x1;
        if (mX[i] <= tX[j]) i++; else j++;
      }
      return best === -Infinity ? 0 : best;
    }

    // ── ОСНОВНОЙ ПРОХОД: post-order, снизу вверх ─────────────────────────────
    // Узел «свой» для острова r: то же правило, что у уровневого укладчика —
    // комната-лист в чужом острове не раскрывается (её коробка уже посчитана).
    // ПАРЯЩИЕ (F_FLOAT = 128) — не участники укладки: обход детей их пропускает, как будто
    // их нет в списке. Детей-участников у парящей не бывает (инвариант членства) — поддерево уходит целиком.
    const F_FLOAT = 128;
    function firstM(v) { let c = fc[v]; while (c >= 0 && (flags[c] & F_FLOAT)) c = ns[c]; return c; }
    function nextM(c) { c = ns[c]; while (c >= 0 && (flags[c] & F_FLOAT)) c = ns[c]; return c; }
    // СНИЗУ ВВЕРХ (решение автора 13.10.2026): стопка сиблингов собирается от ПОСЛЕДНЕГО рождённого к первому — новый
    // ребёнок встаёт сверху, старые съезжают вниз (было наоборот: под стабилизацией новые «уныло скатывались вниз»).
    // Меняется только направление обхода в сборке группы; центровка родителя симметрична, пост-порядок и запись слотов
    // от порядка не зависят. Ленты lastChild / prevSibling ведутся рождением и реапом.
    const lc = u.lastChild, ps = u.prevSibling;
    function lastM(v) { let c = lc[v]; while (c >= 0 && (flags[c] & F_FLOAT)) c = ps[c]; return c; }
    function prevM(c) { c = ps[c]; while (c >= 0 && (flags[c] & F_FLOAT)) c = ps[c]; return c; }
    // порядок сборки группы сиблингов: 'h' — от нового к старому (новый сверху); 'v' — от старого к новому (новый СПРАВА,
    // решение автора). Центровка родителя и запись слотов от порядка не зависят.
    const kidFirst = V ? firstM : lastM, kidNext = V ? nextM : prevM;
    function isLeafFor(v, islandRoot) {
      if (firstM(v) < 0) return true;
      if (cls[v] === CLSR && v !== islandRoot) return true;   // вложенная комната — габаритный лист
      return false;
    }

    function runIsland(islandRoot) {
      if (!(flags[islandRoot] & 1)) return;
      s.poolN = 0;
      // Д-42 · ТАКТ 1: порядок сиблингов по связям (linkforce.order). Нет связей в комнате — ord = null, обход как был.
      const ord = Graph.LinkForce ? Graph.LinkForce.order(u, islandRoot, kidFirst, kidNext) : null;
      const KF = ord ? function (v) { return ord.stamp[v] === ord.cur ? ord.head[v] : kidFirst(v); } : kidFirst;
      const KN = ord ? function (v, c) { return ord.stamp[v] === ord.cur ? ord.next[c] : kidNext(c); } : function (v, c) { return kidNext(c); };
      const stV = s.stV, stPh = s.stPh, stCur = s.stCur;
      let sp = 0;
      stV[0] = islandRoot; stPh[0] = 0; stCur[0] = -1; sp = 1;

      while (sp > 0) {
        const top = sp - 1, v = stV[top];

        if (stPh[top] === 0) {
          if (isLeafFor(v, islandRoot)) {
            // ЛИСТ: контуры — его коробка от локального нуля (нуль = левый-верх коробки).
            const w = bw(v), h = bh(v);
            growPool(s, 2);
            s.topAt[v] = s.poolN; s.topN[v] = 1;
            s.poolX[s.poolN] = w; s.poolY[s.poolN] = 0; s.poolN++;
            s.botAt[v] = s.poolN; s.botN[v] = 1;
            s.poolX[s.poolN] = w; s.poolY[s.poolN] = h; s.poolN++;
            sp--;
            continue;
          }
          const f0 = firstM(v);
          stPh[top] = 1; stCur[top] = f0;
          stV[sp] = f0; stPh[sp] = 0; stCur[sp] = -1; sp++;
          continue;
        }

        if (stPh[top] === 1) {
          const c = stCur[top], nx = nextM(c);
          if (nx >= 0 && (flags[nx] & 1)) {
            stCur[top] = nx;
            stV[sp] = nx; stPh[sp] = 0; stCur[sp] = -1; sp++;
            continue;
          }
          stPh[top] = 2;
        }

        // ── ФАЗА 2: дети уложены, собираем узел v ──────────────────────────────
        {
          STAT.nodes++;
          const vw = bw(v), vh = bh(v);
          // группа детей: X сразу за родителем (РВАНЫЙ X), Y — стопка по контурам
          let mAN = 0;                       // merged НИЖНИЙ контур группы
          let mTN = 0;                       // merged ВЕРХНИЙ контур группы
          const mAX = s.mAX, mAY = s.mAY, mBX = s.mBX, mBY = s.mBY;
          // верхний контур группы держим во втором буфере пары (poolT/poolB через mB)
          let gTopX = s.gTopX || (s.gTopX = new Float64Array(s.cap * 2));
          let gTopY = s.gTopY || (s.gTopY = new Float64Array(s.cap * 2));
          let tmpX = s.tmpX || (s.tmpX = new Float64Array(s.cap * 2));
          let tmpY = s.tmpY || (s.tmpY = new Float64Array(s.cap * 2));

          let kn = 0, firstKid = -1, lastKid = -1;
          for (let c = KF(v); c >= 0; c = KN(v, c)) {
            if (!(flags[c] & 1)) continue;
            const dx = vw + hGap(v, c);
            s.lx[c] = dx;
            // контур ребёнка в системе v: сдвиг по X на dx, по Y — на dy (считаем ниже)
            const tAt = s.topAt[c], tN = s.topN[c], bAt = s.botAt[c], bN = s.botN[c];
            // переносим контуры ребёнка в tmp со сдвигом X (Y пока без сдвига)
            let cTN = 0;
            for (let k = 0; k < tN; k++) { tmpX[cTN] = s.poolX[tAt + k] + dx; tmpY[cTN] = s.poolY[tAt + k]; cTN++; }
            let cBN = 0;
            for (let k = 0; k < bN; k++) { mBX[cBN] = s.poolX[bAt + k] + dx; mBY[cBN] = s.poolY[bAt + k]; cBN++; }

            let dy = 0;
            if (kn > 0) dy = requiredShift(mAX, mAY, mAN, tmpX, tmpY, cTN, vGap(v, c));
            s.ly[c] = dy;
            if (dy !== 0) {
              for (let k = 0; k < cTN; k++) tmpY[k] += dy;
              for (let k = 0; k < cBN; k++) mBY[k] += dy;
            }

            if (kn === 0) {
              mAN = cBN; for (let k = 0; k < cBN; k++) { mAX[k] = mBX[k]; mAY[k] = mBY[k]; }
              mTN = cTN; for (let k = 0; k < cTN; k++) { gTopX[k] = tmpX[k]; gTopY[k] = tmpY[k]; }
            } else {
              const nN = mergeInto(mAX, mAY, mAN, mBX, mBY, cBN, s.mAX2 || (s.mAX2 = new Float64Array(s.cap * 2)), s.mAY2 || (s.mAY2 = new Float64Array(s.cap * 2)), +1);
              mAN = nN; const ax2 = s.mAX2, ay2 = s.mAY2;
              for (let k = 0; k < nN; k++) { mAX[k] = ax2[k]; mAY[k] = ay2[k]; }
              const tNn = mergeInto(gTopX, gTopY, mTN, tmpX, tmpY, cTN, s.mBX2 || (s.mBX2 = new Float64Array(s.cap * 2)), s.mBY2 || (s.mBY2 = new Float64Array(s.cap * 2)), -1);
              mTN = tNn; const bx2 = s.mBX2, by2 = s.mBY2;
              for (let k = 0; k < tNn; k++) { gTopX[k] = bx2[k]; gTopY[k] = by2[k]; }
            }

            if (firstKid < 0) firstKid = c;
            lastKid = c;
            kn++;
          }

          // ЦЕНТРОВКА РОДИТЕЛЯ (сохранена как есть): середина между центрами первого и последнего
          // ребёнка встаёт на центр коробки родителя. Сдвигаем ДЕТЕЙ, а не родителя — локальный
          // нуль узла обязан оставаться его левым-верхом (закон автора Left/Top).
          let shift = 0;
          if (kn > 0) {
            const c1 = s.ly[firstKid] + bh(firstKid) * 0.5;
            const ck = s.ly[lastKid] + bh(lastKid) * 0.5;
            shift = vh * 0.5 - (c1 + ck) * 0.5;
            if (shift !== 0) {
              for (let c = firstM(v); c >= 0; c = nextM(c)) if (flags[c] & 1) s.ly[c] += shift;
              for (let k = 0; k < mAN; k++) mAY[k] += shift;
              for (let k = 0; k < mTN; k++) gTopY[k] += shift;
            }
          }

          // КОНТУРЫ ПОДДЕРЕВА v = коробка v, слитая с контурами группы детей
          growPool(s, (mTN + 1) * 2 + (mAN + 1) * 2 + 4);
          // верх: min(коробка, группа-верх)
          tmpX[0] = vw; tmpY[0] = 0;
          const upN = kn ? mergeInto(tmpX, tmpY, 1, gTopX, gTopY, mTN, s.mBX2 || (s.mBX2 = new Float64Array(s.cap * 2)), s.mBY2 || (s.mBY2 = new Float64Array(s.cap * 2)), -1) : 1;
          const upX = kn ? s.mBX2 : tmpX, upY = kn ? s.mBY2 : tmpY;
          s.topAt[v] = s.poolN; s.topN[v] = upN;
          for (let k = 0; k < upN; k++) { s.poolX[s.poolN] = upX[k]; s.poolY[s.poolN] = upY[k]; s.poolN++; }
          // низ: max(коробка, группа-низ)
          tmpX[0] = vw; tmpY[0] = vh;
          const dnN = kn ? mergeInto(tmpX, tmpY, 1, mAX, mAY, mAN, s.mAX2 || (s.mAX2 = new Float64Array(s.cap * 2)), s.mAY2 || (s.mAY2 = new Float64Array(s.cap * 2)), +1) : 1;
          const dnX = kn ? s.mAX2 : tmpX, dnY = kn ? s.mAY2 : tmpY;
          s.botAt[v] = s.poolN; s.botN[v] = dnN;
          for (let k = 0; k < dnN; k++) { s.poolX[s.poolN] = dnX[k]; s.poolY[s.poolN] = dnY[k]; s.poolN++; }
        }
        sp--;
      }

      // ── ВЫХОД: локали ребёнка относительно родителя → слоты SoA ─────────────
      // slotDX/slotDY — смещение ЦЕНТРА тела от центра родителя (контракт Фазы A не меняется).
      // Контуры считались от левого-верха коробок, поэтому переводим: центр = локаль + полгабарита.
      let sp2 = 0;
      const stack = s.stV;
      stack[0] = islandRoot; sp2 = 1;
      while (sp2 > 0) {
        const v = stack[--sp2];
        if (isLeafFor(v, islandRoot)) continue;
        const vw = bw(v), vh = bh(v);
        for (let c = firstM(v); c >= 0; c = nextM(c)) {
          if (!(flags[c] & 1)) continue;
          const cw = bw(c), ch = bh(c);
          slotOut(c, (s.lx[c] + cw * 0.5) - vw * 0.5, (s.ly[c] + ch * 0.5) - vh * 0.5);   // в 'v' — транспонированный
          if (u.wake) u.wake(c);
          stack[sp2++] = c;
        }
      }
      // interior root острова: его слот — в Local комнаты, начало от нуля (2D₁)
      if (cls[islandRoot] === CLSR) {
        const ir = firstM(islandRoot);
        if (ir >= 0 && (flags[ir] & 1)) { u.set_target_slot(ir, 0, 0); }
      }
      void CFG;
    }

    return { runIsland: runIsland };
  }

  // Д-42 · ТАКТ 2: пружины по связям — сразу после дерева острова, тот же скоуп целей и такт; без связей — выход на входе
  function relayoutIsland(u, r) { makeEnv(u).runIsland(r); if (Graph.LinkForce) Graph.LinkForce.island(u, r); }
  function relayout(u) {
    const CLSR = Graph.Universe.CLS.ROOM;
    const env = makeEnv(u);
    for (let r = 0; r < u.count; r++) if ((u.flags[r] & 1) && u.cls[r] === CLSR) env.runIsland(r);
  }

  Graph.Contour = {
    relayout: relayout, relayoutIsland: relayoutIsland,
    stats: STAT,
    resetStats: function () { STAT.nodes = 0; STAT.mergeSteps = 0; }
  };
})();
