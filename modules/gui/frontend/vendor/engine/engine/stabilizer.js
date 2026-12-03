// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · stabilizer.js — ДВИЖОК СТАБИЛИЗАЦИИ (этап 1 реформы автора).

   ЧТО ЭТО. Постобработчик перекладки: срабатывает РОВНО там, где укладчик закончил писать
   целевые координаты, и ровно столько раз, сколько случилось перекладок. В кадре без
   структурных событий не исполняется вообще. Читать факт — его законный вход; писать он имеет
   право ТОЛЬКО в anchorX/anchorY корневых комнат. Ни одного мгновенного присвоения факта:
   фактические координаты по-прежнему анимируются пружиной Вселенной.

   ГЛАВНЫЙ ЗАКОН (записан после того, как первая
   попытка была снесена именно за его нарушение):

       СТАБИЛИЗАЦИЯ СЧИТАЕТ ТОЛЬКО В МИРОВЫХ КООРДИНАТАХ.

   Ровно две входные величины на каждый пин, обе мировые и обе через универсальный переход,
   которому безразлична глубина вложенности:

       мировая ЦЕЛЬ  = math.localTargetToWorld(u, i)   — АБСОЛЮТНАЯ мировая цель центра
                                                     (якорь корневой комнаты уже внутри)
       мировой ФАКТ  = math.getWorldPos(u, i)      — где нода нарисована сейчас

   ОДНО ИСКЛЮЧЕНИЕ — ШАГ 4 (счёт якоря): там и только там берётся
       math.getTargetInRootRoomOrigin(u, i)         — цель от левого-верхнего угла рамки
                                                     корневой комнаты (без её якоря)
   иначе в правую часть вошёл бы текущий якорь, а слева стоит новый — самоссылка
   «якорь ← якорь». Шаг 1 алгоритма автора дословно: «Сначала предполагаем что целевой
   якорь комнаты — это 0;0».

       смещение      = цель − факт
       якорь комнаты = −(взвешенное среднее смещений её пинов)

   Позиция комнаты входит в формулу ровно один раз — через мировой факт ноды. Поэтому потерять
   её (как потерялось слагаемое P в первой попытке, комната улетала на верх стопки) невозможно:
   это не слагаемое, которое надо не забыть прибавить.

   ЧЕГО ЗДЕСЬ НЕТ И БЫТЬ НЕ ДОЛЖНО (греп-признаки возврата к снесённой форме):
   slotDX/slotDY, rscale, чтение posX/posY тела без перехода в мировые, ветки по roomIdx в
   арифметике смещения, переменные local/rel/inRoom. Размер тела не участвует ни разу:
   координата ноды — её центр, и нода центром и хранится.

   ВЕС ПИНА — это ЗНАЧЕНИЕ ленты u.pinned (0 — нет пина, иначе вес 1..255). Откуда берутся веса,
   стабилизатор не знает: это вход автоматизации (этап 3). Камеру он не читает вообще.  */

(function () {
  const Graph = window.Intergentum.graph;
  if (Graph.__loaded_stabilizer) { console.warn('[Intergentum] модуль stabilizer: повторное исполнение подавлено (П-1)'); return; }
  Graph.__loaded_stabilizer = 1;

  // ─────────────────────────────────────────────────────────────────────────────
  // ВЗВЕШЕННЫЕ УСРЕДНЕНИЯ. Каждая функция: (vals, wts, n, s) → число.
  // Набор ПОПОЛНЯЕМЫЙ: добавление новой функции не требует правок вне этого объекта —
  // её имя автоматически появляется в селекторе стенда (avgNames).
  // Среднее геометрическое выкинуто автором: на знаковых величинах не определено.
  // ─────────────────────────────────────────────────────────────────────────────
  const AVG = {
    // сумма w·x делённая на сумму w
    arith: function (v, w, n) {
      let s = 0, sw = 0;
      for (let k = 0; k < n; k++) { s += v[k] * w[k]; sw += w[k]; }
      return sw > 0 ? s / sw : 0;
    },
    // взвешенная медиана: значение, где накопленный вес переходит половину суммы
    median: function (v, w, n, s) {
      const ord = s.sortByValue(v, w, n);
      let total = 0;
      for (let k = 0; k < n; k++) total += w[k];
      if (!(total > 0)) return 0;
      let acc = 0;
      for (let k = 0; k < n; k++) {
        acc += w[ord[k]];
        if (acc * 2 >= total) return v[ord[k]];
      }
      return v[ord[n - 1]];
    },
    // среднее по Винзору: хвосты отсекаются по НАКОПЛЕННОМУ ВЕСУ (не по числу элементов) —
    // значения за квантилями заменяются граничными, затем обычное взвешенное арифметическое
    winsor: function (v, w, n, s) {
      const trim = s.u.cfg.stabWinsor;   // s — стабилизатор вызывающего мира
      if (!(trim > 0) || n < 3) return AVG.arith(v, w, n);
      const ord = s.sortByValue(v, w, n);
      let total = 0;
      for (let k = 0; k < n; k++) total += w[k];
      if (!(total > 0)) return 0;
      const loW = total * trim, hiW = total * (1 - trim);
      let acc = 0, lo = v[ord[0]], hi = v[ord[n - 1]], haveLo = 0;
      for (let k = 0; k < n; k++) {
        const prev = acc; acc += w[ord[k]];
        if (!haveLo && acc > loW) { lo = v[ord[k]]; haveLo = 1; }
        if (prev < hiW && acc >= hiW) { hi = v[ord[k]]; break; }
      }
      let sum = 0, sw = 0;
      for (let k = 0; k < n; k++) {
        const x = v[k] < lo ? lo : (v[k] > hi ? hi : v[k]);
        sum += x * w[k]; sw += w[k];
      }
      return sw > 0 ? sum / sw : 0;
    }
  };

  // ПРИБОР. Публикуется статически (HUD и харнесс читают одну структуру) и живёт постоянно —
  // он поставлен ДО движка и снимать его нельзя (урок первой попытки: единственный прибор,
  // видевший дефект, был заглушён ради зелёного отчёта).
  // ПРИБОР — у МИРА (u.stats.stab), не у модуля (06.10.2026, движок-компонент): maxDrift копится за сессию,
  // и общий объект смешал бы дрейф двух движков.
  function Stabilizer(u) {
    this.u = u;
    this.ST = u.stats.stab || (u.stats.stab = {
      enabled: 1, avg: '', pins: 0, rooms: 0, ticks: 0,
      lastDrift: 0, maxDrift: 0, iters: 0, skipped: 0, written: 0
    });
    this._cap = 0;
    this._t2 = [0, 0];
    this._f2 = [0, 0];
  }

  Stabilizer.prototype._ensure = function () {
    const cap = this.u.cap;
    if (this._cap >= cap) return;
    this._cap = cap;
    this.rooms  = new Int32Array(cap);      // замороженный порядок корневых комнат
    this.isStab = new Uint8Array(cap);      // комната стабилизируемая (есть пины)
    this.top    = new Float64Array(cap);    // Top комнаты (целевой, в работе)
    this.top0   = new Float64Array(cap);    // Top после шага 4, ДО разводки
    this.left   = new Float64Array(cap);    // Left комнаты (целевой, в работе)
    this.pinList = new Int32Array(cap);
    this.pinRoom = new Int32Array(cap);
    this.vx = new Float64Array(cap);        // мировые смещения пинов по X
    this.vy = new Float64Array(cap);        // ... по Y
    this.ww = new Float64Array(cap);        // веса пинов
    this.ord = new Int32Array(cap);         // порядок для взвешенных медианы/Винзора
  };

  // Порядок индексов по возрастанию значения. Вставками: пинов единицы-десятки, аллокаций ноль.
  Stabilizer.prototype.sortByValue = function (v, w, n) {
    const ord = this.ord;
    for (let k = 0; k < n; k++) ord[k] = k;
    for (let a = 1; a < n; a++) {
      const idx = ord[a], key = v[idx];
      let b = a - 1;
      while (b >= 0 && v[ord[b]] > key) { ord[b + 1] = ord[b]; b--; }
      ord[b + 1] = idx;
    }
    void w;
    return ord;
  };

  // ───────────────────────────── ОДИН ТАКТ ─────────────────────────────
  // Порядок шагов — из спеки, менять нельзя:
  //   якоря → разводка пересечений → поправка Left под шумок → остальные комнаты стопкой.
  Stabilizer.prototype.tick = function () {
    const u = this.u, CFG = u.cfg, ST = this.ST, M = Graph.math, CLSR = Graph.Universe.CLS.ROOM;
    this._ensure();
    ST.ticks++;
    ST.avg = CFG.stabAvg;
    const ON = !!CFG.stabEnabled && !u.stabSuppress;   // stabSuppress: перемотка / удержание «упорядочить» (флаг конфига — выбор пользователя)
    ST.enabled = ON ? 1 : 0;
    const GAP = CFG.bandGap, EPS = CFG.stabEps;
    // ОРИЕНТАЦИЯ: массивы top/left — ГЛАВНАЯ ось стопки корневых и ПОПЕРЕЧНАЯ.
    // 'h' — главная Y (стопка вниз), 'v' — главная X (ряд вправо). Размер по главной — MS(r). Выбор один раз на такт.
    const V = CFG.layoutOrientation === 'v';
    const MS = V ? (r) => u.get_target_size_w(r) : (r) => u.get_target_size_h(r);

    // ── ШАГ 2 · ПОРЯДОК КОРНЕВЫХ — ЯВНЫЙ rootOrder (demiurge.rootRoomsOrdered; решение автора 05.10.2026). Раньше — по
    // фактическому Top: расходился со стопкой укладчика (по индексу), когда пользователь физически переставил комнаты.
    const rooms = this.rooms;
    let nr = 0;
    { const ord = (this.demiurge && this.demiurge.rootRoomsOrdered) ? this.demiurge.rootRoomsOrdered() : null;
      if (ord) { for (let q = 0; q < ord.length; q++) rooms[nr++] = ord[q]; }
      else {
        for (let r = 0; r < u.count; r++) if ((u.flags[r] & 1) && u.cls[r] === CLSR && u.roomIdx[r] < 0) rooms[nr++] = r;
        for (let a = 1; a < nr; a++) { const v = rooms[a], key = V ? u.get_fact_pos_x(v) : u.get_fact_pos_y(v); let b = a - 1; while (b >= 0 && (V ? u.get_fact_pos_x(rooms[b]) : u.get_fact_pos_y(rooms[b])) > key) { rooms[b + 1] = rooms[b]; b--; } rooms[b + 1] = v; }
      } }
    if (!nr) return;

    // ── ПИНЫ. Фильтр по ЖИВОМУ обязателен: лента pinned зануляется только при переиспользовании
    // слота (alloc), поэтому на мёртвом слоте она может держать единицу.
    const pins = this.pinList, proom = this.pinRoom;
    let np = 0;
    for (let i = 0; i < u.count; i++) {
      if (!(u.flags[i] & 1) || u.cls[i] === CLSR || !(u.get_pin_weight(i) > 0) || u.is_bead(i)) continue;   // П-4: пин узелка не голосует
      const rr = M.rootRoomOf(u, i);
      if (rr < 0) continue;
      pins[np] = i; proom[np] = rr; np++;
    }
    // Пинов нет — пином считается КОРНЕВАЯ АКТИВНОСТЬ ПЕРВОЙ корневой комнаты (уточнение автора
    // №5): движок никогда не работает вхолостую.
    if (!np) {
      const r0 = rooms[0];
      for (let c = u.firstChild[r0]; c >= 0; c = u.nextSibling[c])
        if ((u.flags[c] & 1) && u.cls[c] !== CLSR) { pins[np] = c; proom[np] = r0; np++; break; }
      if (!np) return;
    }
    ST.pins = np;

    // ── ШАГ 4 · ЯКОРЬ КАЖДОЙ СТАБИЛИЗИРУЕМОЙ КОМНАТЫ, независимо от остальных. Всё в мировых.
    const isStab = this.isStab, top = this.top, top0 = this.top0, left = this.left;
    for (let k = 0; k < nr; k++) {
      const r = rooms[k];
      isStab[r] = 0;
      top[r] = V ? u.get_target_anchor_x(r) : u.get_target_anchor_y(r); left[r] = V ? u.get_target_anchor_y(r) : u.get_target_anchor_x(r);   // старт от текущего (стопочного) значения
      top0[r] = top[r];
    }
    const fn = AVG[CFG.stabAvg] || AVG.median;
    const vx = this.vx, vy = this.vy, ww = this.ww;
    let nStab = 0;
    for (let k = 0; k < nr; k++) {
      const r = rooms[k];
      let n = 0;
      for (let q = 0; q < np; q++) {
        if (proom[q] !== r) continue;
        const i = pins[q];
        // НОЛЬ-БАЗОВАЯ ЦЕЛЬ — ЗДЕСЬ И ТОЛЬКО ЗДЕСЬ. Абсолютную (localTargetToWorld)
        // подставлять нельзя: справа окажется текущий якорь, слева считается новый —
        // самоссылка «якорь ← якорь». Позиция комнаты входит ровно один раз — через ФАКТ.
        M.getTargetInRootRoomOrigin(u, i, this._t2);
        M.getWorldPos(u, i, this._f2);      // мировой факт центра сейчас
        vx[n] = this._t2[0] - this._f2[0];
        vy[n] = this._t2[1] - this._f2[1];
        ww[n] = u.get_pin_effective_weight(i);   // вес в усреднении: лента пина + приоритет последней тронутой (универс. get_pin_effective_weight)
        n++;
      }
      if (!n) continue;
      isStab[r] = 1; nStab++;
      left[r] = -fn(V ? vy : vx, ww, n, this);   // поперечная
      top[r]  = -fn(V ? vx : vy, ww, n, this);   // главная
      top0[r] = top[r];
    }
    ST.rooms = nStab;

    // ── ШАГ 5 · РАЗВОДКА СТАБИЛИЗИРУЕМЫХ. Все пары, итеративно, не более 64 проходов.
    // Верхняя (меньший индекс в замороженном порядке) тянется вверх на половину перекрытия,
    // нижняя вниз на половину. Габарит комнаты — tgtH (прогноз рамки; владение Left/Top).
    let iters = 0;
    for (; iters < 64; iters++) {
      let moved = 0;
      for (let a = 0; a < nr; a++) {
        const ra = rooms[a];
        if (!isStab[ra]) continue;
        for (let b = a + 1; b < nr; b++) {
          const rb = rooms[b];
          if (!isStab[rb]) continue;
          const ov = (top[ra] + MS(ra) + GAP) - top[rb];
          if (ov > 0) { top[ra] -= ov * 0.5; top[rb] += ov * 0.5; moved = 1; }
        }
      }
      if (!moved) break;
    }
    ST.iters = iters;

    // ── ШАГ 6 · ПОПРАВКА LEFT ПОД ШУМОК. Один раз, по ИТОГОВОЙ дельте Top (после разводки
    // минус после шага 4), а не на каждой итерации: раз комнату всё равно пришлось подвинуть
    // по вертикали, используем момент, чтобы подтянуть её к нулю по горизонтали — но не
    // дальше, чем она сама уползла, и не переходя через нуль.
    for (let k = 0; k < nr; k++) {
      const r = rooms[k];
      if (!isStab[r]) continue;
      const dT = Math.abs(top[r] - top0[r]);
      const L = left[r];
      left[r] = Math.abs(L) > dT ? (L > 0 ? L - dT : L + dT) : 0;
    }

    // ── ШАГ 7 · ОСТАЛЬНЫЕ КОМНАТЫ. Left = 0 у всех (наследование Left у соседей отменено
    // автором). Top — стопкой ВОКРУГ стабилизируемых, в замороженном порядке.
    for (let k = 0; k < nr; k++) if (!isStab[rooms[k]]) left[rooms[k]] = 0;
    let firstS = -1, lastS = -1;
    for (let k = 0; k < nr; k++) if (isStab[rooms[k]]) { if (firstS < 0) firstS = k; lastS = k; }
    if (firstS >= 0) {
      // выше первой стабилизируемой — стопкой ВВЕРХ (отрицательные Top законны: стабилизируемая
      // комната может оказаться не первой, и тогда всё, что над ней, уходит выше нуля)
      let bottom = top[rooms[firstS]] - GAP;
      for (let k = firstS - 1; k >= 0; k--) {
        const r = rooms[k];
        top[r] = bottom - MS(r);
        bottom = top[r] - GAP;
      }
      // ниже последней — стопкой ВНИЗ
      let cur = top[rooms[lastS]] + MS(rooms[lastS]) + GAP;
      for (let k = lastS + 1; k < nr; k++) {
        const r = rooms[k];
        top[r] = cur;
        cur += MS(r) + GAP;
      }
      // между парами стабилизируемых
      let pk = firstS;
      for (let k = firstS + 1; k <= lastS; k++) {
        if (!isStab[rooms[k]]) continue;
        const nb = k - pk - 1;
        if (nb > 0) {
          const y0 = top[rooms[pk]] + MS(rooms[pk]) + GAP;
          const y1 = top[rooms[k]] - GAP;
          let need = 0;
          for (let q = pk + 1; q < k; q++) need += MS(rooms[q]) + (q > pk + 1 ? GAP : 0);
          if (need <= y1 - y0) {
            let c2 = y0;
            for (let q = pk + 1; q < k; q++) { const r = rooms[q]; top[r] = c2; c2 += MS(r) + GAP; }
          } else {
            // ВЫРОЖДЕННОЕ ЗАЖАТИЕ (уточнение автора №4): нестабилизируемые не влезают между
            // двумя стабилизируемыми — размещаем РАВНОМЕРНО по интервалу, на возможное
            // перекрытие забиваем. Практически случай не встречается.
            const H = y1 - y0;
            for (let q = pk + 1; q < k; q++) {
              const r = rooms[q];
              top[r] = y0 + H * ((q - pk) - 0.5) / nb - MS(r) * 0.5;
            }
          }
        }
        pk = k;
      }
    }

    // ── ЗАПИСЬ. Единственное, что стабилизация пишет в мир. Порог: якорь, отличающийся от
    // текущего меньше чем на stabEps, не переписывается (страховка от дрожи; при верном счёте
    // дрожать нечему). Выключенный тумблер — НИЧЕГО не пишем: владелец якорей штатная стопка.
    let written = 0, skipped = 0;
    if (ON) {
      for (let k = 0; k < nr; k++) {
        const r = rooms[k];
        const ax = V ? top[r] : left[r], ay = V ? left[r] : top[r];   // главная/поперечная → мировые X/Y
        if (Math.abs(u.get_target_anchor_x(r) - ax) < EPS && Math.abs(u.get_target_anchor_y(r) - ay) < EPS) { skipped++; continue; }
        // УКЛАДОЧНАЯ ЕДЕТ С ЯКОРЕМ (решение автора 30.09): сдвиг стопки под пины — не напряжение комнаты, а перенос
        // стопки целиком (у стопки нет правильного абсолютного места). Иначе тяга тащит стопку обратно в 0 каждый кадр,
        // а фаза 1 при каждой перекладке возвращает — пила и разрыв стопки. Переносится ТОЛЬКО сдвиг фазы 1, не копия якоря:
        // сдвиги фазы 3 и тяги в укладочную не попадают. Скоупы укладочных открывает сама дверь (relax.js).
        if (Graph.Relax && Graph.Relax.shiftLayoutAnchor) Graph.Relax.shiftLayoutAnchor(u, r, ax - u.get_target_anchor_x(r), ay - u.get_target_anchor_y(r));
        u.set_target_anchor(r, ax, ay);
        if (u.wake) u.wake(r);
        written++;
      }
    }
    ST.written = written; ST.skipped = skipped;

    // ── ПРИБОР. Отвечает РОВНО на целевой вопрос: насколько уедет запиненная нода В МИРОВЫХ
    // после этой перекладки.
    //     остаточное смещение = абсолютная мировая цель − мировой факт
    // Ручного «+ якорь» больше нет: якорь — не слагаемое меры, а последний шаг перевода
    // цели в мировые, и теперь он внутри localTargetToWorld — его нельзя забыть.
    // Это та величина, которую алгоритм обнуляет: при одном пине она тождественно ноль,
    // при нескольких — ошибка усреднения. Мерить «факт до / факт после» бессмысленно: факт
    // не меняется перекладкой, он лерпит.
    // ЧУВСТВИТЕЛЬНОСТЬ: при выключенном тумблере считается теми же выражениями по стопочным
    // якорям — прибор обязан показать большое число. Это его доказательство, а не украшение.
    let worst = 0;
    for (let q = 0; q < np; q++) {
      const i = pins[q];
      M.localTargetToWorld(u, i, this._t2);
      M.getWorldPos(u, i, this._f2);
      const dx = this._t2[0] - this._f2[0];
      const dy = this._t2[1] - this._f2[1];
      const d = Math.sqrt(dx * dx + dy * dy);
      if (d > worst) worst = d;
    }
    ST.lastDrift = worst;
    if (worst > ST.maxDrift) ST.maxDrift = worst;
  };

  // ЗАМЕР ПРАВИЛЬНОСТИ ЦЕПОЧКИ ЦЕЛИ (шаг 2 плана; численное доказательство вместо «на глаз»).
  // На ОСЕВШЕЙ сцене (факты равны целям) обязано держаться тождество:
  //     localTargetToWorld(i) == getWorldPos(i)
  // Ручных слагаемых больше нет — в левой части абсолютная мировая цель, в правой мировой
  // факт, и обе собираются своими функциями целиком.
  // Невязка сверх допуска = цепочка собрана неверно. Если слоты вдруг окажутся не в мировом
  // масштабе, невязка вылезет РОВНО в 2^глубина и укажет на тело-нарушитель.
  // Вызывать вручную на спокойной сцене: window.__intergentumeng.demiurge.stab.diagTargets()
  Stabilizer.prototype.diagTargets = function (tol) {
    const u = this.u, M = Graph.math;
    tol = tol || 0.5;
    const t2 = [0, 0], f2 = [0, 0];
    let n = 0, worst = 0, wi = -1, wx = 0, wy = 0, bad = 0;
    for (let i = 0; i < u.count; i++) {
      if (!(u.flags[i] & 1)) continue;
      const r = M.rootRoomOf(u, i);
      if (r < 0) continue;
      M.localTargetToWorld(u, i, t2);
      M.getWorldPos(u, i, f2);
      const dx = t2[0] - f2[0];
      const dy = t2[1] - f2[1];
      const d = Math.max(Math.abs(dx), Math.abs(dy));
      n++;
      if (d > tol) bad++;
      if (d > worst) { worst = d; wi = i; wx = dx; wy = dy; }
    }
    const out = { bodies: n, overTol: bad, tol: tol, worst: +worst.toFixed(4), worstBody: wi,
                  worstDX: +wx.toFixed(4), worstDY: +wy.toFixed(4) };
    console.log('[Graph замер цели] ' + JSON.stringify(out));
    return out;
  };

  Stabilizer.avgNames = function () { return Object.keys(AVG); };
  Stabilizer.AVG = AVG;
  Graph.Stabilizer = Stabilizer;
})();
