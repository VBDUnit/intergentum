// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · phys-probes.js — ТРИ ПРИБОРА ФИЗИЧЕСКОГО СТАБИЛИЗАТОРА.

   Ставятся ДО кода алгоритма — это механическая форма урока «прибор до кода», который был
   записан и нарушён повторно: физстабилизатор написали без прибора пересечений, и он провалился.

   ТРИ ПРИБОРА, каждый со своим целевым вопросом:

     1. ПЕРЕСЕЧЕНИЙ  — сколько пар целевых прямоугольников наложено, с атрибуцией пар.
     2. ШАГА         — max|Δцель| любого тела за такт. Потолок = СТОП С ДАМПОМ, не молчаливый
                       кламп: «улёты на несколько экранов» обязаны ловиться числом на первом
                       же такте, а не глазами через минуту.
     3. ЖУРНАЛ ТОЛЧКОВ — кольцо «толкатель → толкаемый → вектор → итерация». Различает три
                       КАНДИДАТНЫХ механизма провала за один прогон (индексы разъехались /
                       двойное применение комнаты / цепное накопление). Все три — ГИПОТЕЗЫ до
                       показаний журнала; «защит» от них в код не закладывается.

   ГЕОМЕТРИЯ — ПРОВЕРЕНА ЗАМЕРОМ, не памятью (иначе первая же цифра будет артефактом, как уже
   было — «80 px наложения» на исправной сцене):
     НОДА    — центр ± половина (размер × rscale). Позиция хранится центром.
     КОМНАТА — позиция + frameL, размер tgtW/H. У КОРНЕВОЙ комнаты позиция есть ЛЕВЫЙ-ВЕРХНИЙ
               угол рамки (frameL = 0), у вложенной рамка центрирована на теле (frameL = −w/2).
               Коробка комнаты уже плоская — на rscale НЕ умножается.

   Все прямоугольники — в МИРОВЫХ. Читает только через обёртки, ничего не пишет.  */

(function () {
  if (!(window.Intergentum.graph && window.Intergentum.graph.debugTools)) return;   // набор отладки выключен (debug-flag.js)
  const Graph = window.Intergentum.graph;
  if (Graph.__loaded_phys_probes) { console.warn('[Intergentum] модуль phys-probes: повторное исполнение подавлено (П-1)'); return; }
  Graph.__loaded_phys_probes = 1;

  const F_ALIVE = 1;

  // ─────────────────── ПРЕАМБУЛА (правило автора) ───────────────────
  // ЛЮБОЙ рапорт начинается со счётчиков сцены. Прибор без преамбулы считается неисправным:
  // уже было три замера «дефекта нет» на ПУСТОЙ сцене, принятых за успех.
  function scene(u, eng) {
    const CLSR = Graph.Universe.CLS.ROOM;
    let bodies = 0, nodes = 0, knots = 0, rooms = 0, pins = 0;
    for (let i = 0; i < u.count; i++) {
      if (!(u.flags[i] & F_ALIVE)) continue;
      bodies++;
      if (u.cls[i] === CLSR) rooms++;
      else if (u.get_target_morph(i) >= 0.5) nodes++;
      else knots++;
      if (u.get_pin_weight(i)) pins++;
    }
    return { тел: bodies, НОД: nodes, узелков: knots, комнат: rooms, ПИНОВ: pins,
             симВремя: +u.timeSec.toFixed(1), событийChurn: eng && eng.testfeed ? (eng.testfeed._cSeq | 0) : null };
  }

  // ─────────────────── ЦЕЛЕВОЙ МИРОВОЙ ПРЯМОУГОЛЬНИК ───────────────────
  // out4 = [left, top, right, bottom]. Возвращает false, если тело не имеет геометрии.
  function targetRect(u, i, out4, physical = false) {
    if (!(u.flags[i] & F_ALIVE)) return false;
    const CLSR = Graph.Universe.CLS.ROOM;
    const t2 = u._prRect || (u._prRect = [0, 0]);
    Graph.math.localTargetToWorld(u, i, t2);
    if (physical) {
      const wh = u._prBox || (u._prBox = [0, 0]);
      if (Graph.RoomPhysics.box(u, i, wh) === 2) return false;
      const root = u.cls[i] === CLSR && u.roomIdx[i] < 0;
      out4[0] = t2[0] - (root ? 0 : wh[0] / 2);
      out4[1] = t2[1] - (root ? 0 : wh[1] / 2);
      out4[2] = out4[0] + wh[0]; out4[3] = out4[1] + wh[1];
      return true;
    }
    if (u.cls[i] === CLSR) {
      // КОМНАТА: позиция + frameL, размер как есть (коробка плоская)
      const lx = t2[0] + u.get_target_frame_lx(i), ly = t2[1] + u.get_target_frame_ly(i);
      out4[0] = lx; out4[1] = ly;
      out4[2] = lx + u.get_target_size_w(i); out4[3] = ly + u.get_target_size_h(i);
    } else {
      // НОДА: центр ± половина, размер × rscale
      const s = u.rscale[i] > 0 ? u.rscale[i] : 1;
      const hw = u.get_target_size_w(i) * 0.5 * s, hh = u.get_target_size_h(i) * 0.5 * s;
      out4[0] = t2[0] - hw; out4[1] = t2[1] - hh;
      out4[2] = t2[0] + hw; out4[3] = t2[1] + hh;
    }
    return true;
  }

  // ═══════════════════ ПРИБОР 1: ПЕРЕСЕЧЕНИЯ ═══════════════════
  // Целевой вопрос: сколько пар целевых прямоугольников наложено — и КАКИХ.
  //
  // СРАВНИВАЮТСЯ ТОЛЬКО ТЕЛА В ОДНОЙ МЕТРИКЕ (одинаковый roomIdx). Тела из разных метрик
  // пересекаются штатно и постоянно: вложенная комната физически содержит своё содержимое,
  // их прямоугольники обязаны накладываться. Сравнивать их — значит мерить шум.
  //
  // Опция onlyPins: считать лишь пары, в которых участвует пин (этаж §4 спрашивает именно это).
  function overlaps(u, opt) {
    opt = opt || {};
    const onlyPins = !!opt.onlyPins;
    const eps = opt.eps != null ? opt.eps : opt.physical ? Graph.Boxes.TOL : 0.01;   // касание пересечением не считается
    const list = [], rect = [];
    for (let i = 0; i < u.count; i++) {
      if (!(u.flags[i] & F_ALIVE)) continue;
      if (!opt.physical && u.get_target_opacity(i) <= 0) continue;   // растворяющиеся не в счёт
      const r = [0, 0, 0, 0];
      if (!targetRect(u, i, r, opt.physical)) continue;
      list.push(i); rect.push(r);
    }
    const pairs = [];
    let total = 0, area = 0, worst = 0, worstPair = null;
    for (let a = 0; a < list.length; a++) {
      for (let b = a + 1; b < list.length; b++) {
        const ia = list[a], ib = list[b];
        if (u.roomIdx[ia] !== u.roomIdx[ib]) continue;          // разные метрики — не сравниваем
        const pa = u.get_pin_weight(ia) > 0, pb = u.get_pin_weight(ib) > 0;
        if (onlyPins && !pa && !pb) continue;
        const A = rect[a], B = rect[b];
        const ox = Math.min(A[2], B[2]) - Math.max(A[0], B[0]);
        const oy = Math.min(A[3], B[3]) - Math.max(A[1], B[1]);
        // При полном вложении ширина пересечения и глубина проникновения различаются.
        const m = opt.physical ? Math.min(A[2] - B[0], B[2] - A[0], A[3] - B[1], B[3] - A[1]) : Math.min(ox, oy);
        if (m <= eps) continue;
        total++; area += ox * oy;
        if (m > worst) { worst = m; worstPair = [ia, ib, +ox.toFixed(1), +oy.toFixed(1)]; }
        if (pairs.length < 40) pairs.push({ a: ia, b: ib, пинA: pa, пинB: pb,
          ox: +ox.toFixed(1), oy: +oy.toFixed(1) });
      }
    }
    return { тел: list.length, площадь: area, 'ПАР НАЛОЖЕНО': total, худшее: +worst.toFixed(1),
             'худшая пара': worstPair, примеры: pairs.slice(0, 12) };
  }

  // Отчёт с преамбулой — то, что зовётся руками.
  function overlapsReport(u, eng, opt) {
    return Object.assign({ ПРЕАМБУЛА: scene(u, eng) }, overlaps(u, opt));
  }

  // ═══════════════════ ПРИБОР 2: ШАГ ═══════════════════
  // Целевой вопрос: не сдвинулось ли какое-то тело за такт дальше потолка.
  //
  // ПОТОЛОК = СТОП С ДАМПОМ, НЕ МОЛЧАЛИВЫЙ КЛАМП. Требование: молчаливое ограничение
  // спрятало бы дефект — «улёты на несколько экранов» надо ловить числом на первом же такте.
  //
  // Работает по снимку: snapshot() перед тактом, check() после.
  const stepProbe = {
    _u: null, _idx: null, _x: null, _y: null, _n: 0,
    last: null, tripped: false,

    snapshot: function (u) {
      this._u = u;
      const cap = u.count;
      if (!this._idx || this._idx.length < cap) {
        this._idx = new Int32Array(cap); this._x = new Float64Array(cap); this._y = new Float64Array(cap);
      }
      const t2 = [0, 0];
      let n = 0;
      for (let i = 0; i < u.count; i++) {
        if (!(u.flags[i] & F_ALIVE)) continue;
        Graph.math.localTargetToWorld(u, i, t2);
        this._idx[n] = i; this._x[n] = t2[0]; this._y[n] = t2[1]; n++;
      }
      this._n = n;
      return n;
    },

    // ceiling — потолок в мировых px. Возвращает отчёт; tripped = true, если потолок пробит.
    check: function (u, ceiling) {
      const t2 = [0, 0];
      let worst = 0, wi = -1, wdx = 0, wdy = 0, moved = 0;
      const over = [];
      for (let k = 0; k < this._n; k++) {
        const i = this._idx[k];
        if (!(u.flags[i] & F_ALIVE)) continue;
        Graph.math.localTargetToWorld(u, i, t2);
        const dx = t2[0] - this._x[k], dy = t2[1] - this._y[k];
        const d = Math.max(Math.abs(dx), Math.abs(dy));
        if (d > 0.01) moved++;
        if (d > worst) { worst = d; wi = i; wdx = dx; wdy = dy; }
        if (d > ceiling && over.length < 12) {
          over.push({ тело: i, кл: u.cls[i] === Graph.Universe.CLS.ROOM ? 'КОМНАТА' : 'нода',
            пин: u.get_pin_weight(i) > 0, dx: +dx.toFixed(1), dy: +dy.toFixed(1) });
        }
      }
      const rep = { потолок: ceiling, 'тел в снимке': this._n, 'сдвинулось': moved,
        'ХУДШИЙ ШАГ': +worst.toFixed(2), тело: wi, dx: +wdx.toFixed(2), dy: +wdy.toFixed(2),
        'ПРОБИЛИ ПОТОЛОК': over.length, кто: over };
      this.last = rep;
      this.tripped = over.length > 0;
      if (this.tripped) {
        console.error('[Intergentum] ПРИБОР ШАГА: ПОТОЛОК ПРОБИТ — СТОП. ' + JSON.stringify(rep));
      }
      return rep;
    }
  };

  // ═══════════════════ ПРИБОР 3: ЖУРНАЛ ТОЛЧКОВ ═══════════════════
  // Целевой вопрос: кто кого толкнул, куда и на какой итерации.
  //
  // Различает ТРИ КАНДИДАТНЫХ механизма провала за один прогон (все три — ГИПОТЕЗЫ, никаких
  // «защит» от них в код алгоритма не закладывается до показаний журнала):
  //   ИНДЕКСЫ РАЗЪЕХАЛИСЬ  — толкаемый НЕ пересекался с толкателем (записи с overlapped: false);
  //   ДВОЙНОЕ ПРИМЕНЕНИЕ КОМНАТЫ — комната сдвинута и как тело, и через содержимое (одна цель
  //                          получает две записи за итерацию, сумма вдвое);
  //   ЦЕПНОЕ НАКОПЛЕНИЕ    — одно тело толкнуто K раз за внутренний цикл на дикую сумму.
  const pushLog = {
    cap: 4096, n: 0, head: 0, on: false,
    pusher: null, pushed: null, vx: null, vy: null, iter: null, ovl: null,

    enable: function (on) {
      this.on = !!on;
      if (this.on && !this.pusher) {
        const c = this.cap;
        this.pusher = new Int32Array(c); this.pushed = new Int32Array(c);
        this.vx = new Float32Array(c); this.vy = new Float32Array(c);
        this.iter = new Int32Array(c); this.ovl = new Uint8Array(c);
      }
      this.clear();
      return this.on;
    },
    clear: function () { this.n = 0; this.head = 0; },

    // overlapped — ПЕРЕСЕКАЛИСЬ ли эти два тела на самом деле. Ключ к версии «индексы».
    record: function (pusher, pushed, vx, vy, iter, overlapped) {
      if (!this.on) return;
      const h = this.head;
      this.pusher[h] = pusher; this.pushed[h] = pushed;
      this.vx[h] = vx; this.vy[h] = vy; this.iter[h] = iter;
      this.ovl[h] = overlapped ? 1 : 0;
      this.head = (h + 1) % this.cap;
      if (this.n < this.cap) this.n++;
    },

    // Разбор журнала: три кандидатных механизма + сырые записи.
    analyze: function () {
      const n = this.n;
      if (!n) return { записей: 0, 'журнал пуст': true };
      const start = this.n < this.cap ? 0 : this.head;
      const noOverlap = [], byPushed = {}, rows = [];
      for (let k = 0; k < n; k++) {
        const h = (start + k) % this.cap;
        const rec = { толкатель: this.pusher[h], толкаемый: this.pushed[h],
          vx: +this.vx[h].toFixed(2), vy: +this.vy[h].toFixed(2),
          итерация: this.iter[h], пересекались: !!this.ovl[h] };
        if (!this.ovl[h] && noOverlap.length < 12) noOverlap.push(rec);
        const key = this.pushed[h];
        const acc = byPushed[key] || (byPushed[key] = { тело: key, толчков: 0, сумма: 0, толкатели: {} });
        acc.толчков++;
        acc.сумма += Math.hypot(this.vx[h], this.vy[h]);
        acc.толкатели[this.pusher[h]] = (acc.толкатели[this.pusher[h]] | 0) + 1;
        if (rows.length < 20) rows.push(rec);
      }
      const chains = Object.keys(byPushed).map(k => byPushed[k])
        .sort((a, b) => b.сумма - a.сумма).slice(0, 8)
        .map(a => ({ тело: a.тело, толчков: a.толчков, 'суммарный путь': +a.сумма.toFixed(1),
                     'разных толкателей': Object.keys(a.толкатели).length }));
      // ГРЕП-ЭТАЖ: запрет визуальных эффектов ищет слово `filter` как CSS-эффект и краснел на этой
      // строке: здесь был `Array.prototype.filter` — отбор в разборе журнала, никакой графики.
      // Решение автора: править СВОЙ код, а не ослаблять регэксп прибора. Отбор собран циклом.
      const dup = [];
      const all = Object.keys(byPushed).map(k => byPushed[k]);
      for (let z = 0; z < all.length && dup.length < 8; z++) {
        const a = all[z];
        let twice = false;
        for (const p in a.толкатели) if (a.толкатели[p] > 1) { twice = true; break; }
        if (twice) dup.push({ тело: a.тело, 'толкатели и сколько раз': a.толкатели });
      }
      return {
        записей: n,
        'ВЕРСИЯ 1 · индексы разъехались (толкали без пересечения)': noOverlap.length,
        примеры: noOverlap,
        'ВЕРСИЯ 2 · двойное применение (один толкатель дважды за такт)': dup.length,
        дубли: dup,
        'ВЕРСИЯ 3 · цепное накопление (топ по суммарному пути)': chains,
        'первые записи': rows.slice(0, 10)
      };
    }
  };

  Graph.PhysProbes = { scene, targetRect, overlaps, overlapsReport, stepProbe, pushLog };
})();
