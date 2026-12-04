// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · box-physics.js — РЕШАТЕЛЬ РАСТАЛКИВАНИЯ ПРЯМОУГОЛЬНИКОВ БЕЗ ПОВОРОТОВ.

   ГРАНИЦА ОТВЕТСТВЕННОСТИ — ЖЁСТКАЯ:
     ЗНАЕТ:    плоские массивы cx, cy, ex, ey (центры и ПОЛУэкстенты), роль тела, цели ведомых.
     НЕ ЗНАЕТ: что такое нода, комната, слот, якорь, скоуп, rscale, parentIdx, DOM, Graph-движок.
     ОТДАЁТ:   новые позиции + журнал толчков + счётчики (итерации, активное множество, причина).

   Зачем так. Первая попытка второго такта развалилась потому, что физику ящиков и координатную
   кухню (мировые/локальные, слоты, якоря, комнаты) отлаживали ОДНОВРЕМЕННО: когда всё поехало,
   нельзя было сказать, кто виноват. Здесь координатных систем нет вообще — на входе уже готовые
   прямоугольники в ОДНОЙ метрике. Песочница и движок зовут ЭТОТ ЖЕ файл: второй копии алгоритма
   не существует (копии расходятся, и первое расхождение съедает неделю).

   Термины входа (W — «мир»):
     n                  число тел
     cx, cy             центры          (Float64Array)
     ex, ey             ПОЛУэкстенты    (Float64Array)  — половина габарита, не габарит
     role               Int8Array:  1 = ВЕДОМЫЙ (кинематический: двигается только к своей цели,
                                        реакцией НЕ смещается — иначе никогда не доедет)
                                    0 = ПАССИВНЫЙ (двигается только реакцией, и только если
                                        реально оказался на пути)
                                    2 = ПРОПУСКАЕМЫЙ (санитизация: NaN/неположительный размер)
                                    3 = КИНЕМАТИЧЕСКИЙ БЕЗ СВОЕЙ ЦЕЛИ — толкает, но его не толкают,
                                        и сам никуда не едет (ПРАВКА №1, см. ниже)
     tx, ty             цели ведомых (для пассивных не читаются)
     stuck              Int8Array (опционально): 1 = ведомый выбыл по зажатию, не тянем

   Один вызов step(W) = ОДИН шаг внешнего цикла: сдвинуть ведомых на шаг → развести пересечения →
   при неудаче откатить по возрастающей. Внешний цикл (бюджет, мера, лучший слепок) — за вызывающим:
   в песочнице это кадр rAF, в движке это такт стабилизации. */
(function (root) {
  'use strict';

  // ── РАССТОЯНИЕ РАЗДЕЛЕНИЯ (замкнутая формула, НЕ итерация) ────────────────────────────
  // Множество позиций центра второго прямоугольника, при которых есть пересечение с первым, —
  // это AABB с полуэкстентами (e1+e2) вокруг центра первого (сумма Минковского). Сдвиг вдоль
  // направления d — луч из точки ВНУТРИ этой коробки; момент исчезновения пересечения — выход
  // луча из коробки (slab-метод Kay–Kajiya). Берём МИНИМУМ по осям: достаточно разделения по одной.
  //
  // Микрозазор добавляется к ПОЛУЭКСТЕНТАМ Ex/Ey, а не к длине толчка: иначе по плавающей точке
  // касание снова считается пересечением → повторные срабатывания и дрожание на месте.
  function separationDistance(c1x, c1y, e1x, e1y, c2x, c2y, e2x, e2y, dx, dy, gap) {
    var Ex = e1x + e2x + (gap || 0), Ey = e1y + e2y + (gap || 0);
    var ox = c2x - c1x, oy = c2y - c1y;
    if (Math.abs(ox) >= Ex || Math.abs(oy) >= Ey) return 0;   // уже разделены (касание = разделение)
    var tx = Infinity, ty = Infinity;
    if (dx !== 0) tx = ((dx > 0 ? 1 : -1) * Ex - ox) / dx;
    if (dy !== 0) ty = ((dy > 0 ? 1 : -1) * Ey - oy) / dy;
    var t = tx < ty ? tx : ty;
    if (!(t >= 0)) t = 0;              // одним сравнением ловит и NaN, и отрицательное
    return t;
  }

  // ── ПРАВКА №1 · НАСЛЕДОВАНИЕ РОЛИ (вариант «а» автора) ────────────────────────────────
  // БЫЛО: кинематическим считалось только role === 1. Группа (комната) была ПАССИВНОЙ, и пара
  // «пассивный против пассивного» разводилась СИММЕТРИЧНО, пополам. Значит комната отъезжала
  // ОТ того, к чему её тянет собственное содержимое, и увозила это содержимое с собой.
  // ЗАМЕР (60 кадров, ведомый внутри N тянется вниз) — вклад этапов кадра в грани N:
  //     толчки              верх −115.4   низ −115.4   ← всю комнату увезло ВВЕРХ целиком
  //     перенос содержимого  верх   +1.5   низ   +1.5   ← НЕ виновник (1.5 из 115)
  //     пересчёт рамок      верх      0   низ  +195     ← работал правильно
  // КОНТРОЛЬ (группы кинематические): верх N 0, верх A 0, ящики 4/5 0, правая грань 0,
  // низ +195 — раздувание исчезает полностью.
  // СТАЛО: есть вторая кинематическая роль 3 — «толкает, но его не толкают, и сам никуда не
  // едет». Назначает её ВЫЗЫВАЮЩИЙ — группам, в чьём поддереве есть ведомый (пин).
  // ОТКАТ: вернуть kinematic() к «r === 1» и снять назначение роли 3 у вызывающего
  // (в песочнице — _markKinematicGroups). Больше правка нигде ничего не меняла.
  function kinematic(r) { return r === 1 || r === 3; }

  function overlapArea(W, i, j) {
    var ox = (W.ex[i] + W.ex[j]) - Math.abs(W.cx[i] - W.cx[j]);
    var oy = (W.ey[i] + W.ey[j]) - Math.abs(W.cy[i] - W.cy[j]);
    return (ox > 0 && oy > 0) ? Math.min(ox, oy) : 0;
  }

  // ДОПУСК НА ОСТАТОЧНОЕ ПЕРЕКРЫТИЕ. Без него любое перекрытие в тысячные доли пикселя
  // объявлялось провалом разводки, всё откатывалось и мир СТОЯЛ: цикл останавливается по
  // «максимальное смещение < eps», то есть законно оставляет остаток меньше eps, а судили его по
  // строгому нулю. Два критерия обязаны быть согласованы, иначе алгоритм всегда «зажат».
  var TOL = 0.05;

  function ensure(W) {
    var n = W.n;
    if (!W._sx || W._sx.length < n) {
      W._sx = new Float64Array(n); W._sy = new Float64Array(n);
      W._act = new Int32Array(n); W._inAct = new Uint8Array(n);
      W._touch = new Uint8Array(n); W._order = new Int32Array(n);
    }
    if (!W.stuck || W.stuck.length < n) W.stuck = new Int8Array(n);
  }

  // Санитизация ДО любого цикла: мусор не участвует ни в детекции, ни в разводке.
  // Гарантирует, что NaN не может появиться на выходе из ниоткуда.
  function sane(W, i) {
    if (W.role[i] === 2) return false;
    var a = W.cx[i], b = W.cy[i], c = W.ex[i], d = W.ey[i];
    return a === a && b === b && c > 0 && d > 0 && c !== Infinity && d !== Infinity;
  }

  // ── КАНДИДАТЫ (broad phase) ────────────────────────────────────────────────────────────
  // Сортировка по левому краю + sweep по X. Асимметрия обязательна: соседей ищем только для
  // АКТИВНЫХ, но структура хранит ВСЕ тела, включая спящие, — иначе активное тело не упрётся
  // в спящее и пройдёт сквозь. Здесь это O(n log n) на проход; в движке на 10k этот кусок
  // заменяется динамическим деревом с раздутыми AABB — вызывающий код не меняется.
  // ПРАВКА №4 · РАВНОМЕРНАЯ СЕТКА, ПОСТРОЕННАЯ ОДИН РАЗ ЗА ШАГ.
  //
  // ЗАМЕР ДО ПРАВКИ (10 017 тел, активных 7): шаг физики 524мс, из них ПОИСК КАНДИДАТОВ 479мс
  // за 64 вызова, а кандидатов за все вызовы всего 132. Само разведение — 0.2мс. То есть 99.9%
  // времени уходило на перебор десяти тысяч тел, чтобы найти две пары.
  //
  // ДВЕ ПРЕДЫДУЩИЕ ПОПЫТКИ УСКОРЕНИЯ БЫЛИ ХУЖЕ и откачены (копия неудачной — в
  // backups/popytki_uskoreniya). Их ошибки, чтобы не повторить:
  //   №3   окно по X с запасом в САМЫЙ КРУПНЫЙ габарит сцены → запас равнялся ширине корневой
  //        комнаты (тысячи px), окно накрывало почти весь мир: 2055мс;
  //   №3-бис разделение «обычные/крупные» → крупных оказалось 104, а не десятки, и окно 386px на
  //        плотной сцене всё равно содержало сотни тел: 697мс.
  // Обе делались по догадке. Эта — по измеренной причине.
  //
  // КАК УСТРОЕНО. Поле режется на квадратные ячейки. ОДИН проход по всем телам прописывает каждое
  // в ячейки, которые оно накрывает: мелкое в одну, крупная комната в несколько. Запрос «кто рядом»
  // читает только ячейки под самим телом. Структура строится раз за шаг, а спрашивают её 64 раза —
  // ровно та асимметрия, которой не было.
  // Крупные тела здесь не проблема ПО УСТРОЙСТВУ: они лежат сразу в нескольких ячейках, и запас в
  // «самый крупный габарит» не нужен вовсе — именно это убивало правку №3.
  // ДЕДУП без объектов и без очистки: штамп номера запроса в Int32Array (ошибка №3-бис).
  //
  // РАЗМЕР ЯЧЕЙКИ — от ТИПОВОГО габарита СЦЕНЫ, а не из книжки: константы вроде b2_aabbExtension
  // = 0.1 у Box2D заданы в МЕТРАХ при теле около метра, а у нас пиксели и узелки по 12px. Берём
  // средний габарит активных и пассивных тел; мелкая ячейка размазывает комнаты по сотням ячеек,
  // крупная возвращает полсцены — обе крайности видны в профилировщике (pairsMs).
  // ЗАЩИТА ОТ ПАМЯТИ: число ячеек ограничено, иначе разреженная сцена с одним далёким телом
  // потребовала бы миллионы ячеек. Превышение — ячейка растёт, отсечение мягко деградирует.
  // ОТКАТ ПРАВКИ №4: вернуть pairs() из backups/2026-08-14_vtoroy_takt_fizika (перебор всех тел
  // каждую итерацию) и убрать вызов buildGrid из step — логика та же, разница в цене.
  function buildGrid(W) {
    var n = W.n, i;
    var minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity, sum = 0, cnt = 0;
    for (i = 0; i < n; i++) {
      if (!sane(W, i)) continue;
      if (W.cx[i] - W.ex[i] < minX) minX = W.cx[i] - W.ex[i];
      if (W.cx[i] + W.ex[i] > maxX) maxX = W.cx[i] + W.ex[i];
      if (W.cy[i] - W.ey[i] < minY) minY = W.cy[i] - W.ey[i];
      if (W.cy[i] + W.ey[i] > maxY) maxY = W.cy[i] + W.ey[i];
      sum += Math.max(W.ex[i], W.ey[i]) * 2; cnt++;
    }
    if (!cnt) { W._grid = null; return; }
    var cell = Math.max((sum / cnt) * 2, 1);            // типовой габарит сцены, не число из книжки
    var w = Math.max(maxX - minX, 1), h = Math.max(maxY - minY, 1);
    var cols = Math.ceil(w / cell), rows = Math.ceil(h / cell);
    var CAPCELLS = 1 << 16;                             // потолок памяти: 65536 ячеек
    while (cols * rows > CAPCELLS) { cell *= 2; cols = Math.ceil(w / cell); rows = Math.ceil(h / cell); }
    var nc = cols * rows;

    var g = W._grid;
    if (!g || g.head.length < nc || g.next.length < n) {
      g = W._grid = { head: new Int32Array(Math.max(nc, 4096)), next: new Int32Array(Math.max(n, 1024)),
                      stamp: new Int32Array(Math.max(n, 1024)), q: 0 };
    }
    g.head.fill(-1, 0, nc);
    g.cols = cols; g.rows = rows; g.cell = cell; g.minX = minX; g.minY = minY; g.nc = nc;
    // Тело прописывается во ВСЕ ячейки, которые накрывает. Список на ячейку — односвязный по next,
    // но тело может попасть в несколько ячеек, поэтому храним пары (тело, ячейка) в общем пуле.
    if (!g.pool || g.pool.length < n * 8) { g.pool = new Int32Array(Math.max(n * 8, 8192)); g.poolNext = new Int32Array(Math.max(n * 8, 8192)); }
    var pn = 0;
    for (i = 0; i < n; i++) {
      if (!sane(W, i)) continue;
      var c0 = ((W.cx[i] - W.ex[i] - minX) / cell) | 0, c1 = ((W.cx[i] + W.ex[i] - minX) / cell) | 0;
      var r0 = ((W.cy[i] - W.ey[i] - minY) / cell) | 0, r1 = ((W.cy[i] + W.ey[i] - minY) / cell) | 0;
      if (c0 < 0) c0 = 0; if (r0 < 0) r0 = 0;
      if (c1 >= cols) c1 = cols - 1; if (r1 >= rows) r1 = rows - 1;
      for (var r = r0; r <= r1; r++) {
        var base = r * cols;
        for (var c = c0; c <= c1; c++) {
          if (pn >= g.pool.length) { r = rows; break; }   // пул исчерпан — мягкая деградация
          g.pool[pn] = i; g.poolNext[pn] = g.head[base + c]; g.head[base + c] = pn; pn++;
        }
      }
    }
    g.used = pn;
  }

  function pairs(W, na, out) {
    out.length = 0;
    var g = W._grid;
    if (!g) return 0;
    var inAct = W._inAct, stamp = g.stamp, cols = g.cols, rows = g.rows, cell = g.cell;
    for (var a = 0; a < na; a++) {
      var i = W._act[a];
      if (!sane(W, i)) continue;
      g.q++;                                            // штамп запроса: дедуп без аллокаций
      var q = g.q;
      var c0 = ((W.cx[i] - W.ex[i] - g.minX) / cell) | 0, c1 = ((W.cx[i] + W.ex[i] - g.minX) / cell) | 0;
      var r0 = ((W.cy[i] - W.ey[i] - g.minY) / cell) | 0, r1 = ((W.cy[i] + W.ey[i] - g.minY) / cell) | 0;
      if (c0 < 0) c0 = 0; if (r0 < 0) r0 = 0;
      if (c1 >= cols) c1 = cols - 1; if (r1 >= rows) r1 = rows - 1;
      for (var r = r0; r <= r1; r++) {
        var base = r * cols;
        for (var c = c0; c <= c1; c++) {
          for (var e = g.head[base + c]; e >= 0; e = g.poolNext[e]) {
            var j = g.pool[e];
            if (j === i || stamp[j] === q) continue;
            stamp[j] = q;
            if (inAct[j] && j < i) continue;             // пара активный–активный: берём один раз
            if (Math.abs(W.cx[i] - W.cx[j]) >= W.ex[i] + W.ex[j]) continue;
            if (Math.abs(W.cy[i] - W.cy[j]) >= W.ey[i] + W.ey[j]) continue;
            if (W.skipPair && W.skipPair(i, j)) continue; // предок↔потомок — вложенность, не коллизия
            out.push(i, j);
          }
        }
      }
    }
    return out.length >> 1;
  }

  // Минимальный экстент соседей в ЗАМЕТЁННОЙ ПОЛОСЕ шага — ограничитель против проскакивания
  // (tunneling): крупный ведомый за один шаг перепрыгивает мелкого, дискретная проверка не видит
  // пересечения с нужной стороны, и мелкого выталкивает НЕ В ТУ сторону. Полоса, а не вся сцена:
  // иначе один мелкий ящик на другом краю мира душит шаг всех поездов навсегда.
  function bandMinExtent(W, i, ux, uy, len) {
    var n = W.n, best = Infinity;
    var hx = Math.abs(ux) * len, hy = Math.abs(uy) * len;
    var lx = W.cx[i] - W.ex[i] - hx, rx = W.cx[i] + W.ex[i] + hx;
    var ty = W.cy[i] - W.ey[i] - hy, by = W.cy[i] + W.ey[i] + hy;
    for (var j = 0; j < n; j++) {
      if (j === i || !sane(W, j)) continue;
      if (W.cx[j] + W.ex[j] < lx || W.cx[j] - W.ex[j] > rx) continue;
      if (W.cy[j] + W.ey[j] < ty || W.cy[j] - W.ey[j] > by) continue;
      if (W.skipPair && W.skipPair(i, j)) continue;
      var e = Math.min(W.ex[j], W.ey[j]) * 2;
      if (e < best) best = e;
    }
    return best === Infinity ? 0 : best;
  }

  // ── ОДИН ШАГ ВНЕШНЕГО ЦИКЛА ────────────────────────────────────────────────────────────
  // РЕШАТЕЛЬ НЕ ЗНАЕТ ПРО ДВИЖОК (06.10.2026, движок-компонент): тумблеры правок №5/№6 приходят опциями вызывающего
  // (opts.drivenPairSplit, opts.stuckPushesDriven; не false → вкл), а не чтением глобального конфига страницы.
  function step(W, opts) {
    opts = opts || {};
    var INNER = opts.innerMax || 64;
    var CAP = opts.activeCap || 512;
    var GAP = opts.gapFactor || 1e-6;
    var STEPFRAC = opts.stepFrac || 0.1;
    var NBFRAC = opts.neighborFrac || 0.5;
    var EPS = opts.eps || 0.01;
    ensure(W);

    var n = W.n, i, j, k;
    var sx = W._sx, sy = W._sy, act = W._act, inAct = W._inAct, touch = W._touch;
    for (i = 0; i < n; i++) { sx[i] = W.cx[i]; sy[i] = W.cy[i]; }
    inAct.fill(0); touch.fill(0);

    // 1. АКТИВНОЕ МНОЖЕСТВО. Семена — ведомые И ВСЕ, КТО СЕЙЧАС С КЕМ-ТО ПЕРЕСЕКАЕТСЯ.
    // Второе слагаемое обязательно: пересечение, оставшееся с прошлого шага между двумя телами,
    // которые к этому шагу «уснули», иначе НИКОГДА не разрешается — пара просто не попадает в
    // кандидаты, и мир остаётся полупродавленным навсегда. Замер без этого: остаточное наложение
    // до 78 px, откат ведомых в 240 кадрах из 400.
    var na = 0, drivenList = [];
    var probe = [];
    inAct.fill(1);
    for (i = 0; i < n; i++) act[i] = i;      // засев долга: активными считаем всех
    buildGrid(W);
    var npAll = pairs(W, n, probe);
    inAct.fill(0);
    for (var pp = 0; pp < npAll; pp++) {
      var ai = probe[pp * 2], aj = probe[pp * 2 + 1];
      if (overlapArea(W, ai, aj) <= TOL) continue;
      if (!inAct[ai]) { act[na++] = ai; inAct[ai] = 1; }
      if (!inAct[aj]) { act[na++] = aj; inAct[aj] = 1; }
    }
    for (i = 0; i < n; i++) {
      if (W.role[i] !== 1 || !sane(W, i) || W.stuck[i]) continue;
      if (!inAct[i]) { act[na++] = i; inAct[i] = 1; }
      drivenList.push(i);
    }

    // 2. ШАГ ВЕДОМЫХ. Все шагают ОДНОВРЕМЕННО, поэтому порядок тел в массивах на результат не влияет.
    var advanced = 0;
    for (k = 0; k < drivenList.length; k++) {
      i = drivenList[k];
      var dx = W.tx[i] - W.cx[i], dy = W.ty[i] - W.cy[i];
      var dist = Math.sqrt(dx * dx + dy * dy);
      if (!(dist > EPS)) continue;
      var ux = dx / dist, uy = dy / dist;
      var lim = STEPFRAC * Math.min(W.ex[i], W.ey[i]) * 2;
      var nb = bandMinExtent(W, i, ux, uy, Math.min(dist, lim));
      if (nb > 0) lim = Math.min(lim, NBFRAC * nb);
      var len = Math.min(dist, lim);
      W.cx[i] += ux * len; W.cy[i] += uy * len;
      advanced += len;
    }

    buildGrid(W);       // ПРАВКА №4: сетка строится ОДИН РАЗ за шаг

    // 3. ВНУТРЕННИЙ ЦИКЛ РАЗВОДКИ.
    var list = [], iters = 0, journal = [], stop = 'ok', signFlips = 0;
    for (iters = 1; iters <= INNER; iters++) {
      W._naNow = na;
      var tp0 = W._prof ? performance.now() : 0;
      var np = pairs(W, na, list);
      if (W._prof) { W._prof.pairsCalls++; W._prof.pairsMs += performance.now() - tp0; W._prof.cands += np; }
      if (np === 0) { iters--; break; }
      var maxApplied = 0;
      var tr0 = W._prof ? performance.now() : 0;
      for (var p = 0; p < np; p++) {
        i = list[p * 2]; j = list[p * 2 + 1];
        var before = overlapArea(W, i, j);
        if (before <= 0) continue;
        var ri = W.role[i], rj = W.role[j];
        // ПРАВКА №1: было `ri === 1 && rj === 1` → стало kinematic(). Два кинематических
        // лоб в лоб — ЗАМОК: давить нельзя ни одного из них.
        // ═══ ПРАВКА №5 · ДВА ВЕДОМЫХ (1↔1) — РАЗВОД ПОПОЛАМ, НЕ ЗАМОК (05.10.2026, решение автора «го (а)») ═══
        // СИМПТОМ (Canvas, автопины Director'а): стравливание ведёт тул и агента (оба запинены → оба ведомые) к
        // укладке; тул ползёт по агенту секунды — замок пропускал пару, наложение жило весь путь. В фазе 2 после
        // churn новорождённый пин ложился на старый пин и фиксировался. Стенд: 6 ведомых, влипло 5, записей 0.
        // БЫЛО: любые два кинематических — замок (пара пропускается → откат → влипание навсегда).
        // СТАЛО: пара ведомый↔ведомый разводится СИММЕТРИЧНО пополам вдоль линии центров (как два пассивных) и оба
        // продолжают ехать к целям, обходя друг друга. Замок остаётся ТОЛЬКО для пар с ролью 3 (упёртая комната:
        // её двигать нельзя — она предок пина, см. ПРАВКУ №1).
        // ЦЕНА: ведомый доезжает не в точку цели, а рядом (его реакцией сместили) — для стравливания цель и так
        // движется, для фазы 2 остаток ловится мерой (лучший слепок). ОТКАТ: CFG.boxDrivenPairSplit = false.
        var splitDriven = (ri === 1 && rj === 1) && opts.drivenPairSplit !== false;
        // ПРИОРИТЕТНОЕ ТЕЛО (решение автора 05.10.2026): W.prio[k] = 1 ставит вызывающий (фаза 2 / relax) телу, с которым
        // пользователь взаимодействовал последним. В паре двух ведомых оно не делит развод пополам — уступает другой.
        var prioI = W.prio ? W.prio[i] === 1 : false, prioJ = W.prio ? W.prio[j] === 1 : false;
        if (splitDriven && (prioI !== prioJ)) splitDriven = false;   // один приоритетный → не пополам, а «приоритетный толкает»
        var prioPush = (ri === 1 && rj === 1) && (prioI !== prioJ);
        // ПРАВКА №6 (05.10.2026, найдено автором: тул при стравливании заползал под большого запиненного агента и лежал там).
        // ВЕДОМЫЙ (1) ↔ УПЁРТЫЙ (3) — НЕ ЗАМОК, а «упёртый толкает ведомого». Упёртый — пин без запроса (крупный, приоритетный,
        // комната-предок пина): его двигать нельзя, но ведомый обязан его ОБОЙТИ, а не влипнуть. Замер (лаборатория, камера стоит):
        // ведомых 5, записей 0, влипло 5 — все ведомые стояли об агента роли 3; при зуме агент становился ведомым и всё разъезжалось.
        // Замок остаётся только для 3↔3 (два неподвижных). ОТКАТ: CFG.boxStuckPushesDriven = false.
        var stuckPush = ((ri === 3 && rj === 1) || (ri === 1 && rj === 3)) && opts.stuckPushesDriven !== false;
        if (kinematic(ri) && kinematic(rj) && !splitDriven && !prioPush && !stuckPush) {
          journal.push({ from: i, to: j, dx: 0, dy: 0, iter: iters, lock: true });
          continue;
        }
        // ПРАВКА №1: толкающим стало любое кинематическое (было — только role === 1), а
        // симметричный развод пополам — для пары ДВУХ НЕкинематических и (ПРАВКА №5) двух ведомых.
        var a = prioPush ? (prioI ? i : j) : (stuckPush ? (ri === 3 ? i : j) : (kinematic(ri) ? i : j));    // толкающий: приоритетный / упёртый / кинематический
        var b = (a === i) ? j : i;                        // толкаемый
        var both = (!kinematic(ri) && !kinematic(rj)) || splitDriven;    // пополам

        // НАПРАВЛЕНИЕ СТРОИТСЯ ЗАНОВО ОТ ТЕКУЩИХ ЦЕНТРОВ на каждой итерации. Кэшировать или
        // накапливать его ЗАПРЕЩЕНО: сосед сходит с траектории только потому, что по мере
        // съезжания вбок линия центров наклоняется и боковая компонента растёт. Кэш = бульдозер,
        // прущий соседа перед собой вечно.
        var vx = W.cx[b] - W.cx[a], vy = W.cy[b] - W.cy[a];
        var vl = Math.sqrt(vx * vx + vy * vy);
        if (!(vl > 1e-9)) { vx = 1; vy = 0; vl = 1; }   // центры совпали → строго вправо, без рандома
        vx /= vl; vy /= vl;

        var gap = GAP * Math.max(W.ex[a] + W.ey[a], 1);
        var t = separationDistance(W.cx[a], W.cy[a], W.ex[a], W.ey[a], W.cx[b], W.cy[b], W.ex[b], W.ey[b], vx, vy, gap);
        if (!(t > 0)) continue;
        var cap = (opts.damp || 1.5) * t;      // потолок демпфера: больше 1.5× нужного за проход нельзя
        if (t > cap) t = cap;

        if (both) {
          W.cx[b] += vx * t * 0.5; W.cy[b] += vy * t * 0.5;
          W.cx[a] -= vx * t * 0.5; W.cy[a] -= vy * t * 0.5;
          // ПРАВКА №5 (продолжение): два ведомых столкнулись → ЦЕЛЬ ОБОИХ НА ЭТОТ ШАГ = где их развели. Без этого на
          // следующей итерации оба снова рвутся в те же пересекающиеся цели → качели (замер: 65 итераций, 704 толчка, мера после ≈
          // мере до, записей 0). С правилом конфликт решается по тактам: следующий вызов даст новые цели и новую геометрию
          // (замер: 180 кадров, напряжение 57…261 → 9…38, влипло 0, наложений 0).
          // УСТАНОВКА ЦЕЛИ ШАГА = где развели — ОПЦИЯ ВЫЗЫВАЮЩЕГО (opts.settleOnSplit). Стравливание (цели промежуточные) — да, иначе качели;
          // фаза 2 (цель = факт пина, священна) — нет: замер Д-13/Д-23 с приоритетной — соседи-пины теряли факт и уезжали на −524.
          if (splitDriven && opts.settleOnSplit) { W.tx[a] = W.cx[a]; W.ty[a] = W.cy[a]; W.tx[b] = W.cx[b]; W.ty[b] = W.cy[b]; }
        } else {
          W.cx[b] += vx * t; W.cy[b] += vy * t;
          if ((prioPush || stuckPush) && opts.settleOnSplit) { W.tx[b] = W.cx[b]; W.ty[b] = W.cy[b]; }
        }
        if (t > maxApplied) maxApplied = t;
        touch[b] = 1; if (both) touch[a] = 1;
        journal.push({ from: a, to: b, dx: +(vx * t).toFixed(3), dy: +(vy * t).toFixed(3), iter: iters, sym: both });

        // ПРОВЕРКА ЗНАКА: разведение обязано УМЕНЬШАТЬ перекрытие. Увеличило — взята не та грань
        // выхода, это баг, а не «так бывает». Дешёвый прямой тест на бульдозер.
        if (overlapArea(W, i, j) > before + 1e-6) signFlips++;

        if (!inAct[b] && na < CAP) { act[na++] = b; inAct[b] = 1; }
        else if (!inAct[b]) stop = 'cap';
      }
      if (W._prof) W._prof.resolveMs += performance.now() - tr0;
      // Останов прохода — по МАКСИМАЛЬНОМУ ПРИМЕНЁННОМУ СМЕЩЕНИЮ, а не по «пересечений ноль»:
      // с демпфером ноль может не достигаться, при том что движение уже прекратилось.
      if (maxApplied < EPS) break;
    }

    // 4. ОСТАЛИСЬ ПЕРЕСЕЧЕНИЯ → ОТКАТ ПО ВОЗРАСТАЮЩЕЙ (влипшие → плюс тронутые → всё).
    // Обязательного полного откатa нет: полный откат при локальной неудаче стирает работу по всем
    // остальным ведомым. Откат ТОЛЬКО ведомых тоже запрещён — мир останется полупродавленным,
    // поэтому уровни идут по возрастающей до полного, где отсутствие пересечений гарантировано
    // (состояние начала шага было честным).
    var left = pairsOverlapping(W, list);
    var rolled = 'нет';
    if (left > 0) {
      // Б-8 · ДЕФЕКТ 1 · ВЛИПШИМИ ПОМЕЧАЮТСЯ ТОЛЬКО ТЕ, КТО РЕАЛЬНО В НЕРАЗВЕДЁННОЙ ПАРЕ.
      //
      // БЫЛО: `for (k...) W.stuck[drivenList[k]] = 1;` — метку получал КАЖДЫЙ ведомый из списка.
      // Требование обратное: «влипшие пины выбывают окончательно, ОСТАЛЬНЫЕ ПРОДОЛЖАЮТ
      // ЕХАТЬ». Достаточно было ОДНОЙ неразведённой пары в любом углу комнаты, чтобы перестали
      // тянуться ВСЕ пины сцены. Замер автора на живой сцене: ведомых 13 · влипло 13.
      //
      // Состав «влипших» берётся из ТОГО ЖЕ состояния, что дало left > 0, то есть ДО откатa:
      // после восстановления позиций множество пересечений уже другое.
      var jam = W._jam;
      if (!jam || jam.length < W.n) jam = W._jam = new Int8Array(W.n);
      jam.fill(0, 0, W.n);
      for (var p2 = 0; p2 < list.length; p2 += 2) {
        var a2 = list[p2], b2 = list[p2 + 1];
        if (!(overlapArea(W, a2, b2) > TOL)) continue;
        if (W.role[a2] === 1) jam[a2] = 1;
        if (W.role[b2] === 1) jam[b2] = 1;
      }
      // ПРАВКА №1: в обоих уровнях откатa было `W.role[b] === 1` → стало kinematic():
      // кинематическая группа откатывается вместе с ведомыми, иначе первый уровень откатa
      // остался бы неполным и мир — полупродавленным.
      restore(W, sx, sy, function (b) { return kinematic(W.role[b]); });
      if (pairsOverlapping(W, list) > 0) {
        restore(W, sx, sy, function (b) { return kinematic(W.role[b]) || touch[b] === 1; });
        if (pairsOverlapping(W, list) > 0) { restore(W, sx, sy, null); rolled = 'весь мир'; }
        else rolled = 'ведомые + тронутые';
      } else rolled = 'только ведомые';
      // Б-8 · ДЕФЕКТ 1 (продолжение): метку получают только влипшие.
      // ПОДСТРАХОВКА ТЕРМИНАЦИИ: если заминку некому приписать (пересеклись два ПАССИВНЫХ,
      // которых толкнул кто-то из ведомых) — выбывает весь список, как было раньше. Иначе внешний
      // цикл повторял бы один и тот же безрезультатный шаг до упора в бюджет 256 итераций — то есть
      // подвисание кадра вместо честного выбывания. Случай редкий, но молчать о нём нельзя.
      var marked = 0;
      for (k = 0; k < drivenList.length; k++) if (jam[drivenList[k]]) { W.stuck[drivenList[k]] = 1; marked++; }
      if (marked === 0) for (k = 0; k < drivenList.length; k++) W.stuck[drivenList[k]] = 1;
      if (stop === 'ok') stop = 'зажат';
    }

    return {
      iters: iters, active: na, journal: journal, stop: stop, rolled: rolled,
      overlapping: pairsOverlapping(W, list), advanced: advanced, signFlips: signFlips,
      driven: drivenList.length
    };
  }

  function restore(W, sx, sy, pred) {
    for (var i = 0; i < W.n; i++) {
      if (pred && !pred(i)) continue;
      W.cx[i] = sx[i]; W.cy[i] = sy[i];
    }
  }

  function pairsOverlapping(W, list, tol) {
    buildGrid(W);
    var np = pairs(W, W._naNow | 0, list), c = 0, T = tol == null ? TOL : tol;
    for (var p = 0; p < np; p++) if (overlapArea(W, list[p * 2], list[p * 2 + 1]) > T) c++;
    return c;
  }

  // Полный внешний цикл с бюджетом и ЛУЧШИМ СЛЕПКОМ — для движка. Мера считается вызывающим
  // (он один знает, что такое «мировая цель минус мировой факт»), сюда приходит функцией.
  function solve(W, opts) {
    opts = opts || {};
    var OUTER = opts.outerMax || 256, measure = opts.measure;
    ensure(W);
    var best = Infinity, bx = null, by = null, res = null, it = 0;
    for (it = 1; it <= OUTER; it++) {
      res = step(W, opts);
      if (!measure) continue;
      var m = measure(W);
      if (m < best) {
        best = m;
        if (!bx) { bx = new Float64Array(W.n); by = new Float64Array(W.n); }
        bx.set(W.cx); by.set(W.cy);          // слепок покрывает ВСЕХ, кто мог участвовать
      }
      if (m <= (opts.idealEps || 0.01)) break;
    }
    if (bx && measure && measure(W) > best) { W.cx.set(bx); W.cy.set(by); }
    return { outer: it, best: best, last: res };
  }

  const app = root.Intergentum ||= {};
  const graph = app.graph ||= {};
  graph.Boxes = {
    _grid: function (W) { var g = W._grid; return g ? { ячеек: g.nc, размерЯчейки: Math.round(g.cell), записей: g.used } : null; },
    profOn: function (W) { W._prof = { pairsCalls: 0, pairsMs: 0, cands: 0, resolveMs: 0, overlapMs: 0, overlapCalls: 0 }; },
    profOff: function (W) { var p = W._prof; W._prof = null; return p; },
    TOL: TOL,
    separationDistance: separationDistance,
    overlapArea: overlapArea,
    step: step,
    solve: solve
  };
})(typeof window !== 'undefined' ? window : globalThis);
