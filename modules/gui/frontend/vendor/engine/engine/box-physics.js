// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · box-physics.js — РЕШАТЕЛЬ РАСТАЛКИВАНИЯ ПРЯМОУГОЛЬНИКОВ БЕЗ ПОВОРОТОВ.

   ГРАНИЦА ОТВЕТСТВЕННОСТИ — ЖЁСТКАЯ:
     ЗНАЕТ:    плоские массивы cx, cy, ex, ey (центры и ПОЛУэкстенты), роль тела, цели ведомых.
     НЕ ЗНАЕТ: что такое нода, комната, слот, якорь, скоуп, rscale, parentIdx, DOM, Graph-движок.
     ОТДАЁТ:   новые позиции + проверенную геометрию + счётчики (итерации, активное множество, причина).

   Зачем так. Первая попытка второго такта развалилась потому, что физику ящиков и координатную
   кухню (мировые/локальные, слоты, якоря, комнаты) отлаживали ОДНОВРЕМЕННО: когда всё поехало,
   нельзя было сказать, кто виноват. Здесь координатных систем нет вообще — на входе уже готовые
   прямоугольники в ОДНОЙ метрике. Песочница и движок зовут ЭТОТ ЖЕ файл: второй копии алгоритма
   не существует (копии расходятся, и первое расхождение съедает неделю).

   Термины входа (W — «мир»):
     n                  число тел
     cx, cy             центры          (Float64Array)
     ex, ey             ПОЛУэкстенты    (Float64Array)  — половина габарита, не габарит
     role               Int8Array:  1 = ВЕДОМЫЙ (идёт к цели, учитывает стену, приоритет и
                                        правило разделения двух ведомых)
                                    0 = ПАССИВНЫЙ (двигается только реакцией, и только если
                                        реально оказался на пути)
                                    2 = ПРОПУСКАЕМЫЙ (санитизация: NaN/неположительный размер)
                                    3 = КИНЕМАТИЧЕСКИЙ БЕЗ СВОЕЙ ЦЕЛИ — толкает, но его не толкают,
                                        и сам никуда не едет (ПРАВКА №1, см. ниже)
     tx, ty             цели ведомых (для пассивных не читаются)
     stuck              Int8Array (опционально): 1 = ведомый выбыл по зажатию, не тянем

   Один вызов step(W) = ОДИН шаг внешнего цикла: сдвинуть ведомых на шаг → развести пересечения →
   при неудаче отозвать связанные сдвиги (ручная геометрия) или откатить по возрастающей (тяга).
   Внешний цикл (бюджет, мера, лучший слепок) — за вызывающим:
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

  // Старый API возвращает глубину выхода по кратчайшей оси (мировые px).
  const TOL = 0.05, MAX_PAIRS = 32768, MAX_CELLS = 65536, CELLS_PER_BODY = 16;
  const EMPTY = Object.freeze({}), NO_LOG = Object.freeze([]);
  // Для координат Float32 квадрат длины представим в Float64. В горячих
  // циклах не вызываем вариативный Math.hypot на каждое тело и каждый толчок.
  // Песочница может передать и произвольные Float64.
  const MIN_NORMAL = 2 ** -1022;
  function length2D(x, y) {
    const d = x * x + y * y;
    if (Number.isFinite(d) && (d >= MIN_NORMAL || (x === 0 && y === 0))) return Math.sqrt(d);
    return Math.hypot(x, y);
  }
  function overlapArea(w, i, j) {
    const x = w.ex[i] + w.ex[j] - Math.abs(w.cx[i] - w.cx[j]);
    const y = w.ey[i] + w.ey[j] - Math.abs(w.cy[i] - w.cy[j]);
    return x > 0 && y > 0 ? Math.min(x, y) : 0;
  }
  function limit(value, fallback, max = fallback) {
    return Number.isFinite(value) ? Math.min(max, Math.max(0, Math.floor(value))) : fallback;
  }
  // Один экземпляр на владельца. floor оставляет выход и проверку результата
  // за пределами бюджета обычного поиска. Длинные проходы оплачиваются до начала.
  function begin(owner, cfg = EMPTY) {
    const b = owner._boxBudget || (owner._boxBudget = {});
    b.left = b.total = limit(cfg.boxWorkLimit, 1048576, 16777216);
    b.reserve = b.total >>> 2;
    b.floor = 0;
    b.pairLimit = limit(cfg.boxPairLimit, MAX_PAIRS);
    b.activeCap = limit(cfg.boxActiveCap, 512);
    b.innerMax = limit(cfg.boxInnerMax, 64);
    b.scans = b.grids = b.entries = b.large = b.maxPool = b.cuts = b.peak = 0;
    return b;
  }
  function spend(b, count) {
    if (b.left - count < b.floor) { b.cuts++; return false; }
    b.left -= count;
    return true;
  }
  function capacity(n) { return Math.max(16, 2 ** Math.ceil(Math.log2(n || 1))); }
  function ensure(w) {
    if (w._grid && w._grid.stamp.length >= w.n) return;
    const c = capacity(w.n);
    w._grid = { head: new Int32Array(0), stamp: new Uint32Array(c), q: 0,
      pool: new Int32Array(c * CELLS_PER_BODY), next: new Int32Array(c * CELLS_PER_BODY),
      large: new Int32Array(c), used: 0, nc: 0 };
    w._pairs = new Int32Array(Math.min(c * 4, MAX_PAIRS * 2));
    w._contact = new Uint8Array(c);
    w._scan = {};
  }
  function ensureStep(w) {
    ensure(w);
    if (w._sx && w._sx.length >= w.n) return;
    const c = capacity(w.n);
    w._sx = new Float64Array(c); w._sy = new Float64Array(c);
    w._tx = new Float64Array(c); w._ty = new Float64Array(c);
    w._active = new Uint8Array(c); w._touch = new Uint8Array(c); w._jam = new Uint8Array(c);
    if (!w.stuck || w.stuck.length < w.n) w.stuck = new Int8Array(c);
  }

  function failure(s, cause) {
    s.complete = false; s.stop = cause; s.area = s.depth = s.overlapping = NaN;
    s.first = s.second = -1;
    return s;
  }
  // Единственное место, где определяются контакт и его площадь. При вложении
  // глубина выхода больше ширины внутреннего прямоугольника.
  function contact(w, i, j, s, pairLimit) {
    const depth = overlapArea(w, i, j);
    if (depth <= TOL || (w.skipPair && w.skipPair(i, j))) return true;
    const width = Math.min(w.cx[i] + w.ex[i], w.cx[j] + w.ex[j]) -
                  Math.max(w.cx[i] - w.ex[i], w.cx[j] - w.ex[j]);
    const height = Math.min(w.cy[i] + w.ey[i], w.cy[j] + w.ey[j]) -
                   Math.max(w.cy[i] - w.ey[i], w.cy[j] - w.ey[j]);
    s.area += width * height;
    if (!Number.isFinite(s.area) || !(width > 0 && height > 0)) { failure(s, 'geometry'); return false; }
    if (depth > s.depth) { s.depth = depth; s.first = i; s.second = j; }
    w._contact[i] = w._contact[j] = 1;
    if (pairLimit >= 0) {
      if (s.overlapping >= pairLimit) { failure(s, 'pairs'); return false; }
      const p = s.overlapping * 2;
      if (p === w._pairs.length) {
        const a = new Int32Array(Math.min(p * 2, MAX_PAIRS * 2));
        a.set(w._pairs); w._pairs = a;
      }
      w._pairs[p] = i; w._pairs[p + 1] = j;
    }
    s.overlapping++;
    return true;
  }

  // Полный проход по текущим коробкам. Проверяем тело против уже добавленных,
  // потом вставляем. Крупные проверяются напрямую, в обе стороны по порядку
  // вставки. У каждого обычного зарезервировано CELLS_PER_BODY записей.
  function scan(w, b, collect = false) {
    ensure(w);
    const s = w._scan, g = w._grid, n = w.n, pairs = collect ? b.pairLimit : -1;
    b.scans++;
    s.complete = true; s.stop = 'ok'; s.area = s.depth = s.overlapping = 0;
    s.first = s.second = -1;
    g.nc = g.used = g.big = 0;
    if (!spend(b, n * 3)) return failure(s, 'budget');
    w._contact.fill(0, 0, n);
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity, sum = 0, cnt = 0;
    for (let i = 0; i < n; i++) {
      if (w.role[i] === 2) continue;
      const x = w.cx[i], y = w.cy[i], a = w.ex[i], d = w.ey[i];
      if (!(a > 0 && d > 0) || !Number.isFinite(x) || !Number.isFinite(y)) return failure(s, 'geometry');
      minX = Math.min(minX, x - a); maxX = Math.max(maxX, x + a);
      minY = Math.min(minY, y - d); maxY = Math.max(maxY, y + d);
      sum += Math.max(a, d); cnt++;
    }
    if (!cnt) return s;
    const width = maxX - minX, height = maxY - minY;
    if (!Number.isFinite(width + height + sum) || !(width > 0 && height > 0)) return failure(s, 'geometry');
    if (cnt === 1) return s;
    let cell = Math.max(1, sum / cnt * 4, width / MAX_CELLS, height / MAX_CELLS);
    let cols = Math.max(1, Math.ceil(width / cell)), rows = Math.max(1, Math.ceil(height / cell));
    for (let k = 0; cols * rows > MAX_CELLS && k < 16; k++) {
      cell *= 2; cols = Math.max(1, Math.ceil(width / cell)); rows = Math.max(1, Math.ceil(height / cell));
    }
    const cells = cols * rows;
    if (cells > MAX_CELLS || !Number.isFinite(cell)) return failure(s, 'geometry');
    if (!spend(b, cells)) return failure(s, 'budget');
    if (g.head.length < cells) g.head = new Int32Array(capacity(cells));
    g.head.fill(-1, 0, cells); g.nc = cells; g.cell = cell;
    b.grids++;
    for (let i = 0; i < n; i++) {
      if (w.role[i] === 2) continue;
      const c0 = Math.min(cols - 1, Math.floor((w.cx[i] - w.ex[i] - minX) / cell));
      const c1 = Math.min(cols - 1, Math.floor((w.cx[i] + w.ex[i] - minX) / cell));
      const r0 = Math.min(rows - 1, Math.floor((w.cy[i] - w.ey[i] - minY) / cell));
      const r1 = Math.min(rows - 1, Math.floor((w.cy[i] + w.ey[i] - minY) / cell));
      const count = (c1 - c0 + 1) * (r1 - r0 + 1);
      if (count > CELLS_PER_BODY) {
        if (!spend(b, i)) return failure(s, 'budget');
        for (let j = 0; j < i; j++) if (w.role[j] !== 2 && !contact(w, j, i, s, pairs)) return s;
        g.large[g.big++] = i; b.large++;
        continue;
      }
      if (!spend(b, count + g.big)) return failure(s, 'budget');
      for (let a = 0; a < g.big; a++) if (!contact(w, g.large[a], i, s, pairs)) return s;
      if (g.q >= 0xffffffff) { g.stamp.fill(0); g.q = 0; }
      const q = ++g.q;
      for (let r = r0; r <= r1; r++) for (let c = c0; c <= c1; c++) {
        const h = r * cols + c;
        for (let e = g.head[h]; e >= 0; e = g.next[e]) {
          if (!spend(b, 1)) return failure(s, 'budget');
          b.entries++;
          const j = g.pool[e];
          if (g.stamp[j] === q) continue;
          g.stamp[j] = q;
          if (!contact(w, j, i, s, pairs)) return s;
        }
        const at = g.used++;
        g.pool[at] = i; g.next[at] = g.head[h]; g.head[h] = at;
      }
    }
    b.maxPool = Math.max(b.maxPool, g.used);
    return s;
  }
  function inspect(w, b, collect) {
    if (!w._prof) return scan(w, b, collect);
    const t = performance.now(), s = scan(w, b, collect);
    w._prof.pairsCalls++; w._prof.pairsMs += performance.now() - t;
    if (s.complete) w._prof.cands += s.overlapping;
    return s;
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
      if (j === i || W.role[j] === 2) continue;
      if (W.cx[j] + W.ex[j] < lx || W.cx[j] - W.ex[j] > rx) continue;
      if (W.cy[j] + W.ey[j] < ty || W.cy[j] - W.ey[j] > by) continue;
      if (W.skipPair && W.skipPair(i, j)) continue;
      var e = Math.min(W.ex[j], W.ey[j]) * 2;
      if (e < best) best = e;
    }
    return best === Infinity ? 0 : best;
  }

  function restore(w, stage) {
    for (let i = 0; i < w.n; i++) {
      if (stage < 3 && w.role[i] !== 1 && w.role[i] !== 3 && !(stage === 2 && w._touch[i])) continue;
      w.cx[i] = w._sx[i]; w.cy[i] = w._sy[i];
      if (w.role[i] === 1) { w.tx[i] = w._tx[i]; w.ty[i] = w._ty[i]; }
    }
  }
  function abort(w, r, reason, saved) {
    if (saved) { restore(w, 3); r.rolled = 'весь мир'; }
    r.advanced = r.moved = 0;
    return failure(r, reason);
  }
  function activate(w, b, r, cap, contacts = w._contact) {
    if (!spend(b, w.n)) return false;
    for (let i = 0; i < w.n; i++) {
      if (contacts[i] && !w._active[i]) {
        if (r.active >= cap) return false;
        w._active[i] = 1; r.active++;
      }
    }
    b.peak = Math.max(b.peak, r.active);
    return true;
  }

  // В неподвижную стенку реакция не передаётся. Связь между пассивными
  // телами сохраняется до конца шага, даже если толчок уже развёл пару.
  // В корне хранится отрицательная мощность множества.
  function component(links, i) {
    while (links[i] >= 0) {
      const p = links[i];
      if (links[p] >= 0) links[i] = links[p];
      i = p;
    }
    return i;
  }
  function connect(links, i, j) {
    let a = component(links, i), b = component(links, j);
    if (a === b) return false;
    if (links[a] > links[b]) { const t = a; a = b; b = t; }
    links[a] += links[b]; links[b] = a;
    return true;
  }

  // Для диагностики завершённого независимого шага. Номер группы — слот
  // одного из подвижных тел, он имеет смысл только в текущем наборе.
  function movementGroup(w, i) {
    return w.role[i] === 0 ? component(w._links, i) : -1;
  }

  // Для одних стенок и пассивных тел все сдвиги — ответ на контакты.
  // Отзываем каждую связанную группу с остатком целиком. После возврата
  // появляется новая смесь позиций, проверяем её той же сеткой заново.
  // Каждый повтор снимает хотя бы один сдвиг. При обрыве общий abort
  // восстанавливает вход, в том числе у ещё не проверенной части.
  function verifyMoves(w, opts, b, r, cap, s) {
    const links = w._links, blocked = w._jam, n = w.n;
    let repeat = false;
    do {
      if (!spend(b, 3 * n)) return failure(s, 'budget');
      blocked.fill(0, 0, n);
      // Проекция даёт фактически представимые прямоугольники, не изменяя
      // координат поиска. Хозяин может отозвать сдвиг по внешней связи.
      const v = opts.project ? opts.project(w, blocked) : w;
      if (!v) return failure(s, 'budget');
      if (repeat || v !== w) s = inspect(v, b, true);
      r.checks++;
      if (!s.complete) return s;
      if (s.overlapping && !activate(w, b, r, cap, v._contact))
        return failure(s, r.active >= cap ? 'cap' : 'budget');
      // Пара могла появиться только после округления или возврата соседей.
      if (!spend(b, s.overlapping)) return failure(s, 'budget');
      for (let p = 0; p < s.overlapping * 2; p += 2) {
        const i = v._pairs[p], j = v._pairs[p + 1];
        if (!w.role[i] && !w.role[j] && connect(links, i, j)) r.merges++;
      }
      for (let i = 0; i < n; i++) {
        if (w.role[i] === 0 && (blocked[i] || v._contact[i])) blocked[component(links, i)] = 1;
      }
      repeat = false;
      for (let i = 0; i < n; i++) {
        if (w.role[i] || !blocked[component(links, i)]) continue;
        if (w.cx[i] === w._sx[i] && w.cy[i] === w._sy[i]) continue;
        w.cx[i] = w._sx[i]; w.cy[i] = w._sy[i];
        w._touch[i] = 2;   // сдвиг был отозван
        r.reverted++; repeat = true;
      }
    } while (repeat);
    if (r.reverted) r.rolled = 'связанные сдвиги';
    if (s.overlapping) r.stop = r.pushes ? 'residual' : 'blocked';
    else if (r.reverted) r.stop = 'projection';
    return s;
  }

  // Второй режим использует те же пары и формулу выхода. При заторе
  // сохраняем улучшение, даже если неподвижная пара остаётся на месте.
  function resolve(w, s, r, opts) {
    const gap = opts.gapFactor || 1e-6;
    let max = 0;
    for (let p = 0; p < s.overlapping * 2; p += 2) {
      const i = w._pairs[p], j = w._pairs[p + 1], before = overlapArea(w, i, j);
      if (before <= TOL) continue;
      const ri = w.role[i], rj = w.role[j];
      if (r.independent && !ri && !rj && connect(w._links, i, j)) r.merges++;
      const pi = w.prio && w.prio[i] === 1, pj = w.prio && w.prio[j] === 1;
      const priority = ri === 1 && rj === 1 && pi !== pj;
      const split = ri === 1 && rj === 1 && !priority && (opts.emergency || opts.drivenPairSplit !== false);
      const wall = ((ri === 3 && rj === 1) || (ri === 1 && rj === 3)) &&
                   (opts.emergency || opts.stuckPushesDriven !== false);
      if (ri && rj && !split && !priority && !wall) {
        r.locks++;
        if (r.journal.length < r.logLimit) r.journal.push({ from: i, to: j, dx: 0, dy: 0, iter: r.iters, lock: true });
        continue;
      }
      const a = priority ? (pi ? i : j) : wall ? (ri === 3 ? i : j) : (ri ? i : j);
      const b = a === i ? j : i, both = split || (!ri && !rj);
      let vx = w.cx[b] - w.cx[a], vy = w.cy[b] - w.cy[a];
      if (opts.axis || (Math.abs(vx) + Math.abs(vy) < 1e-9)) {
        const x = w.ex[b] + w.ex[a] - Math.abs(vx), y = w.ey[b] + w.ey[a] - Math.abs(vy);
        if (x <= y) { vx = Math.sign(vx) || (b > a ? 1 : -1); vy = 0; }
        else { vy = Math.sign(vy) || (b > a ? 1 : -1); vx = 0; }
      } else {
        const len = length2D(vx, vy);
        vx /= len; vy /= len;
      }
      const t = Math.min(1, opts.damp || 1.5) * separationDistance(w.cx[a], w.cy[a], w.ex[a], w.ey[a],
        w.cx[b], w.cy[b], w.ex[b], w.ey[b], vx, vy, gap * Math.max(w.ex[a] + w.ey[a], 1));
      if (!(t > 0)) continue;
      const d = both ? t * .5 : t;
      w.cx[b] += vx * d; w.cy[b] += vy * d; w._touch[b] = 1;
      if (both) { w.cx[a] -= vx * d; w.cy[a] -= vy * d; w._touch[a] = 1; }
      if (opts.settleOnSplit && !opts.emergency && (split || priority || wall)) {
        w.tx[b] = w.cx[b]; w.ty[b] = w.cy[b];
        if (split) { w.tx[a] = w.cx[a]; w.ty[a] = w.cy[a]; }
      }
      r.pushes++;
      if (r.journal.length < r.logLimit) r.journal.push({ from: a, to: b, dx: vx * t, dy: vy * t, iter: r.iters, sym: both });
      if (overlapArea(w, i, j) > before + 1e-6) r.signFlips++;
      max = Math.max(max, t);
    }
    return max;
  }
  function step(w, opts = EMPTY) {
    const b = opts.budget || begin(w, opts), n = w.n;
    const cap = limit(opts.activeCap, b.activeCap), inner = limit(opts.innerMax, b.innerMax);
    const eps = opts.eps || .01;
    ensureStep(w);
    // В движке результат принадлежит рабочему буферу. Отдельные вызовы
    // лаборатории могут оставлять возвращённое значение у себя.
    const r = opts.budget ? (w._result || (w._result = {})) : {};
    r.logLimit = opts.journal ? limit(opts.journalLimit, 256, 4096) : 0;
    r.journal = r.logLimit ? [] : NO_LOG;
    r.iters = r.active = r.advanced = r.moved = r.signFlips = r.pushes = r.locks = r.driven = 0;
    r.rolled = 'нет'; r.stop = 'ok'; r.complete = false; r.inputArea = NaN;
    r.independent = false;
    r.checks = r.merges = r.reverted = 0;
    // Резервируем снимок, полный возврат, разметку и выход до первой записи.
    if (!spend(b, n * 7)) return abort(w, r, 'budget', false);
    let s = inspect(w, b, true);
    if (!s.complete) return abort(w, r, s.stop, false);
    r.inputArea = s.area;
    // У вызывающего слоя может быть собственная проверка результата
    // после переноса дерева. Отдаём ему разметку входа до первого сдвига.
    if (opts.inputContacts) {
      if (!spend(b, n)) return abort(w, r, 'budget', false);
      for (let i = 0; i < n; i++) opts.inputContacts[i] = w._contact[i];
    }
    w._active.fill(0, 0, n); w._touch.fill(0, 0, n);
    if (s.overlapping && !activate(w, b, r, cap)) return abort(w, r, r.active >= cap ? 'cap' : 'budget', false);
    let wall = false, driven = false;
    for (let i = 0; i < n; i++) {
      w._sx[i] = w.cx[i]; w._sy[i] = w.cy[i];
      if (w.role[i] === 3) wall = true;
      if (w.role[i] === 1) driven = true;
      if (w.role[i] === 1) { w._tx[i] = w.tx[i]; w._ty[i] = w.ty[i]; }
    }
    r.independent = !driven && !opts.emergency && (opts.independent ?? wall);
    if (r.independent) {
      if (!w._links || w._links.length < n) w._links = new Int32Array(capacity(n));
      w._links.fill(-1, 0, n);
    }
    let changed = false;
    if (!opts.emergency) for (let i = 0; i < n; i++) {
      if (w.role[i] !== 1 || w.stuck[i]) continue;
      r.driven++;
      const dx = w.tx[i] - w.cx[i], dy = w.ty[i] - w.cy[i], dist = length2D(dx, dy);
      if (!Number.isFinite(dist)) return abort(w, r, 'geometry', true);
      if (dist <= eps) continue;
      if (!spend(b, n)) return abort(w, r, 'budget', true);
      const ux = dx / dist, uy = dy / dist;
      let lim = (opts.stepFrac || .1) * Math.min(w.ex[i], w.ey[i]) * 2;
      const nb = bandMinExtent(w, i, ux, uy, Math.min(dist, lim));
      if (nb > 0) lim = Math.min(lim, (opts.neighborFrac || .5) * nb);
      const len = Math.min(dist, lim);
      w.cx[i] += ux * len; w.cy[i] += uy * len; changed = true;
    }
    if (changed) s = inspect(w, b, true);
    while (s.complete && s.overlapping && r.iters < inner) {
      if (!activate(w, b, r, cap)) return abort(w, r, r.active >= cap ? 'cap' : 'budget', true);
      if (!spend(b, s.overlapping)) return abort(w, r, 'budget', true);
      r.iters++;
      const t = w._prof ? performance.now() : 0;
      const max = resolve(w, s, r, opts);
      if (w._prof) w._prof.resolveMs += performance.now() - t;
      if (!max) break;
      s = inspect(w, b, true);
      if (max < eps || opts.emergency) break; // выбор лучшего аварийного шага снаружи
    }
    if (!s.complete) return abort(w, r, s.stop, true);
    if (r.independent) {
      const floor = b.floor;
      if (opts.checkFloor != null) b.floor = opts.checkFloor;
      try { s = verifyMoves(w, opts, b, r, cap, s); }
      finally { b.floor = floor; }
      if (!s.complete) return abort(w, r, s.stop, true);
    } else if (s.overlapping && !opts.emergency) {
      for (let i = 0; i < n; i++) w._jam[i] = w._contact[i] && w.role[i] === 1 ? 1 : 0;
      r.stop = 'зажат';
      for (let stage = 1; stage <= 3; stage++) {
        if (!spend(b, n)) return abort(w, r, 'budget', true);
        restore(w, stage);
        r.rolled = stage === 1 ? 'только ведомые' : stage === 2 ? 'ведомые + тронутые' : 'весь мир';
        s = inspect(w, b, false);
        if (!s.complete) return abort(w, r, s.stop, true);
        if (!s.overlapping) break;
      }
      for (let i = 0; i < n; i++) if (w._jam[i]) w.stuck[i] = 1;
    } else if (s.overlapping) r.stop = r.pushes ? 'residual' : 'blocked';
    for (let i = 0; i < n; i++) {
      const dx = w.cx[i] - w._sx[i], dy = w.cy[i] - w._sy[i];
      if (dx || dy) { r.moved++; if (w.role[i] === 1) r.advanced += length2D(dx, dy); }
    }
    r.complete = true; r.overlapping = s.overlapping; r.area = s.area;
    r.depth = s.depth; r.first = s.first; r.second = s.second;
    return r;
  }

  function solve(w, opts = EMPTY) {
    const outer = limit(opts.outerMax, 256), measure = opts.measure;
    const run = Object.assign({}, opts, { budget: opts.budget || begin(w, opts) });
    let best = Infinity, last = null, it = 0;
    if (measure && (!w._bx || w._bx.length < w.n)) {
      w._bx = new Float64Array(w.n); w._by = new Float64Array(w.n);
      w._btx = new Float64Array(w.n); w._bty = new Float64Array(w.n);
      w._bstuck = new Int8Array(w.n);
    }
    while (it < outer) {
      if (measure && !spend(run.budget, 2 * w.n)) break;
      last = step(w, run); it++;
      if (!last.complete || !last.moved && !measure) break;
      if (!measure) continue;
      const m = measure(w);
      if (m < best) {
        best = m;
        for (let i = 0; i < w.n; i++) {
          w._bx[i] = w.cx[i]; w._by[i] = w.cy[i]; w._bstuck[i] = w.stuck[i];
          if (w.role[i] === 1) { w._btx[i] = w.tx[i]; w._bty[i] = w.ty[i]; }
        }
      }
      if (!last.moved || m <= (opts.idealEps || .01)) break;
    }
    if (best < Infinity) for (let i = 0; i < w.n; i++) {
      w.cx[i] = w._bx[i]; w.cy[i] = w._by[i]; w.stuck[i] = w._bstuck[i];
      if (w.role[i] === 1) { w.tx[i] = w._btx[i]; w.ty[i] = w._bty[i]; }
    }
    return { outer: it, best, last: last && { ...last } };
  }
  const graph = (root.Intergentum ||= {}).graph ||= {};
  graph.Boxes = {
    _grid(w) { const g = w._grid; return g && { ячеек: g.nc, размерЯчейки: Math.round(g.cell), записей: g.used, крупных: g.big }; },
    profOn(w) { w._prof = { pairsCalls: 0, pairsMs: 0, cands: 0, resolveMs: 0, overlapMs: 0, overlapCalls: 0 }; },
    profOff(w) { const p = w._prof; w._prof = null; return p; },
    TOL, length2D, separationDistance, overlapArea, step, solve, begin, spend, inspect, limit, capacity, movementGroup
  };
})(typeof window !== 'undefined' ? window : globalThis);
