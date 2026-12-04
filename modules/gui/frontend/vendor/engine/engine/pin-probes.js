// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · pin-probes.js — ПРИБОРЫ СТАБИЛИЗАЦИИ ФАКТИЧЕСКИХ КООРДИНАТ.

   Пишутся ДО движка мировой пружины и ПОСЛЕ конвертеров. Каждый обязан доказать чувствительность —
   уметь покраснеть на заведомо сломанном состоянии. Прибор, не умеющий краснеть, ничего не
   доказывает: именно так провалилась первая попытка (зелёный отчёт, пока нода уезжала на 700px).

   ПРАВИЛО АВТОРА (§5.1): ЛЮБОЙ рапорт о дрейфе ВСЕГДА начинается со счётчиков сцены.
   Прибор без преамбулы считается неисправным. Причина: уже было три замера «дрейфа нет»
   на ПУСТОЙ сцене (сброс симулированного времени сломал расписание, узелки не развернулись,
   churn ничего не рождал).

   Вызов из консоли:
     Graph.PinProbes.scene(u)               — только преамбула
     Graph.PinProbes.identity(u)            — прибор №2: тождество конвертеров
     Graph.PinProbes.chain(u, pin)          — прибор №3: разложение по звеньям
     Graph.PinProbes.health(u)              — прибор №4: здоровье мировой пружины
     const t = Graph.PinProbes.track(eng);  — прибор №1: трасса (t.sample() каждый кадр, t.report())
*/

(function () {
  if (!(window.Intergentum.graph && window.Intergentum.graph.debugTools)) return;   // набор отладки выключен (debug-flag.js)
  const Graph = window.Intergentum.graph;
  if (Graph.__loaded_pin_probes) { console.warn('[Intergentum] модуль pin-probes: повторное исполнение подавлено (П-1)'); return; }
  Graph.__loaded_pin_probes = 1;

  const CLSR = () => (Graph.Universe ? Graph.Universe.CLS.ROOM : 4);
  const F_ALIVE = 1;

  // Глубина вложенности тела: сколько комнат над ним по цепочке roomIdx.
  function depthOf(u, i) {
    let d = 0, r = u.roomIdx[i], g = 0;
    while (r >= 0 && g++ < 64) { d++; r = u.roomIdx[r]; }
    return d;
  }

  // ═════════════════════════════════════════════════════════════════════
  // ПРЕАМБУЛА — ОБЯЗАТЕЛЬНА В КАЖДОМ РАПОРТЕ О ДРЕЙФЕ (§5.1)
  // «нод 0, событий 0» невозможно принять за успех — в этом весь смысл.
  // ═════════════════════════════════════════════════════════════════════
  function scene(u, eng) {
    const R = CLSR();
    let tel = 0, nodes = 0, rooms = 0, pins = 0, znots = 0;
    for (let i = 0; i < u.count; i++) {
      if (!(u.flags[i] & F_ALIVE)) continue;
      tel++;
      if (u.cls[i] === R) { rooms++; continue; }
      if (u.get_target_morph(i) >= 0.5) nodes++; else znots++;
      if (u.get_pin_weight(i) > 0) pins++;
    }
    return {
      тел: tel, НОД: nodes, узелков: znots, комнат: rooms, ПИНОВ: pins,
      симВремя: +u.timeSec.toFixed(1),
      событийChurn: eng && eng.testfeed ? (eng.testfeed._cSeq | 0) : null
    };
  }

  // Одна строка-предупреждение, если сцена непригодна для замера.
  function sceneWarning(s) {
    if (s.НОД === 0) return '⚠ НА СЦЕНЕ НОЛЬ РАЗВЁРНУТЫХ НОД — любой результат недействителен';
    if (s.ПИНОВ === 0) return '⚠ НИ ОДНОГО ПИНА — мерить нечего';
    if (s.НОД < 3) return '⚠ нод меньше трёх — сцена почти пуста, результат малозначим';
    return null;
  }

  // ═════════════════════════════════════════════════════════════════════
  // ПРИБОР №2 — ТОЖДЕСТВО КОНВЕРТЕРОВ
  // Для КАЖДОГО живого тела: локальное → мировое → локальное == исходное.
  // При ошибке масштаба невязка вылезет РОВНО в 2^глубина и укажет на природу ошибки.
  // ═════════════════════════════════════════════════════════════════════
  function identity(u, tol) {
    const M = Graph.math;
    tol = tol || 1e-9;
    const a = [0, 0], b = [0, 0];
    let n = 0, worst = 0, wi = -1, wd = 0, bad = 0;
    const byDepth = {};
    for (let i = 0; i < u.count; i++) {
      if (!(u.flags[i] & F_ALIVE)) continue;
      const lx = u.get_fact_pos_x(i), ly = u.get_fact_pos_y(i);
      M.localFactToWorld(u, i, lx, ly, a);
      M.worldFactToLocal(u, i, a[0], a[1], b);
      const d = Math.max(Math.abs(b[0] - lx), Math.abs(b[1] - ly));
      const dep = depthOf(u, i);
      byDepth[dep] = (byDepth[dep] | 0) + 1;
      n++;
      if (d > tol) bad++;
      if (d > worst) { worst = d; wi = i; wd = dep; }
    }
    // Второе тождество: конвертер обязан совпадать с getWorldPos (тот же ответ двумя путями).
    let worstVsGwp = 0, wj = -1;
    for (let i = 0; i < u.count; i++) {
      if (!(u.flags[i] & F_ALIVE)) continue;
      M.getWorldPos(u, i, a);
      M.localFactToWorld(u, i, u.get_fact_pos_x(i), u.get_fact_pos_y(i), b);
      const d = Math.max(Math.abs(a[0] - b[0]), Math.abs(a[1] - b[1]));
      if (d > worstVsGwp) { worstVsGwp = d; wj = i; }
    }
    const out = {
      тел: n, глубины: byDepth, допуск: tol,
      сверхДопуска: bad, худшаяНевязка: +worst.toExponential(2),
      телоНарушитель: wi, глубинаНарушителя: wd,
      'расхождение с getWorldPos': +worstVsGwp.toExponential(2), телоJ: wj,
      ВЕРДИКТ: (bad === 0 && worstVsGwp <= tol) ? 'ЧИСТО' : 'ПРОВАЛ'
    };
    console.log('[Прибор №2 · тождество конвертеров] ' + JSON.stringify(out));
    return out;
  }

  // ═════════════════════════════════════════════════════════════════════
  // ПРИБОР №3 — РАЗЛОЖЕНИЕ ДРЕЙФА ПО ЗВЕНЬЯМ
  // Если пин уехал — ЧЬЁ движение его утащило. Именно этот прибор в прошлый раз нашёл
  // настоящую причину: «вложенная комната стоит на 20px от своей цели и спит».
  // ═════════════════════════════════════════════════════════════════════
  // ── ПРОВЕРКА АРИФМЕТИКИ СКОРОСТЕЙ (задание автора) ───────────────────
  // Гипотеза «цепочка пружин» утверждает: за один кадр мировая позиция пина смещается ровно на
  //     (собственная скорость пина + сумма скоростей ВСЕХ комнат его цепочки) × dt
  // Прибор снимает мировую позицию ДО кадра, гоняет ОДИН тик, снимает ПОСЛЕ — и сравнивает
  // фактическое смещение с этой суммой. БЬЁТСЯ — гипотеза подтверждена замером и видно, какое
  // звено вносит основной вклад. НЕ БЬЁТСЯ — гипотеза неверна, движение приходит откуда-то ещё.
  //
  // Здесь НЕТ объяснений — только числа. Вывод делается ПОСЛЕ, по результату.
  function velocityBalance(eng, frames) {
    const u = eng.universe, M = Graph.math, R = CLSR();
    frames = frames || 60;
    const pins = [];
    for (let i = 0; i < u.count; i++) if ((u.flags[i] & F_ALIVE) && u.get_pin_weight(i) > 0) pins.push(i);
    if (!pins.length) return { ПРЕАМБУЛА: scene(u, eng), ОШИБКА: 'пинов нет — мерить нечего' };

    const w0 = [0, 0], w1 = [0, 0];
    const acc = pins.map(() => ({
      кадров: 0, худшаяНевязкаX: 0, худшаяНевязкаY: 0,
      суммаСмещенияX: 0, суммаСмещенияY: 0, суммаПоСкоростямX: 0, суммаПоСкоростямY: 0,
      вкладЗвеньевY: new Map(), вкладСобственныйY: 0
    }));

    for (let f = 0; f < frames; f++) {
      // СНИМОК ДО кадра
      const before = pins.map(p => { M.localFactToWorld(u, p, u.get_fact_pos_x(p), u.get_fact_pos_y(p), w0); return [w0[0], w0[1]]; });
      // скорости ДО кадра: собственная + по звеньям цепочки комнат
      const vel = pins.map(p => {
        const own = [u.get_fact_vel_x(p), u.get_fact_vel_y(p)];
        const links = [];
        let r = u.roomIdx[p], g = 0;
        while (r >= 0 && g++ < 64) { links.push({ звено: r, vX: u.get_fact_vel_x(r), vY: u.get_fact_vel_y(r) }); r = u.roomIdx[r]; }
        return { own, links };
      });

      const dt = 1 / 60;
      eng.stable_tick(dt);

      for (let k = 0; k < pins.length; k++) {
        const p = pins[k];
        if (!(u.flags[p] & F_ALIVE)) continue;
        M.localFactToWorld(u, p, u.get_fact_pos_x(p), u.get_fact_pos_y(p), w1);
        const dX = w1[0] - before[k][0], dY = w1[1] - before[k][1];
        // СКОРОСТИ БЕРУТСЯ ПОСЛЕ ТИКА, А НЕ ДО. Схема интегрирования полунеявная (Эйлер-Кромер):
        // сначала v += a·dt, ЗАТЕМ позиция сдвигается по УЖЕ НОВОЙ скорости. Прибор, читающий
        // скорость до тика, systematically не сходится и выдаёт ложный «второй источник движения»
        // — на этом я уже один раз попался: 75 кадров из 120 «с невязкой» против 5 настоящих.
        let sumVX = u.get_fact_vel_x(p), sumVY = u.get_fact_vel_y(p);
        for (const L of vel[k].links) { sumVX += u.get_fact_vel_x(L.звено); sumVY += u.get_fact_vel_y(L.звено); }
        const predX = sumVX * dt, predY = sumVY * dt;
        const a = acc[k];
        a.кадров++;
        a.суммаСмещенияX += dX; a.суммаСмещенияY += dY;
        a.суммаПоСкоростямX += predX; a.суммаПоСкоростямY += predY;
        a.худшаяНевязкаX = Math.max(a.худшаяНевязкаX, Math.abs(dX - predX));
        a.худшаяНевязкаY = Math.max(a.худшаяНевязкаY, Math.abs(dY - predY));
        a.вкладСобственныйY += Math.abs(vel[k].own[1]) * dt;
        for (const L of vel[k].links)
          a.вкладЗвеньевY.set(L.звено, (a.вкладЗвеньевY.get(L.звено) || 0) + Math.abs(L.vY) * dt);
      }
    }

    const rows = pins.map((p, k) => {
      const a = acc[k];
      const links = Array.from(a.вкладЗвеньевY.entries())
        .map(([r, v]) => ({ звено: r, 'путь по |v|·dt, Y': +v.toFixed(2) }))
        .sort((x, y) => y['путь по |v|·dt, Y'] - x['путь по |v|·dt, Y']);
      return {
        пин: p, глубина: depthOf(u, p), кадров: a.кадров,
        'смещение мировое X': +a.суммаСмещенияX.toFixed(3),
        'смещение мировое Y': +a.суммаСмещенияY.toFixed(3),
        'предсказано по скоростям X': +a.суммаПоСкоростямX.toFixed(3),
        'предсказано по скоростям Y': +a.суммаПоСкоростямY.toFixed(3),
        'ХУДШАЯ НЕВЯЗКА ЗА КАДР X': +a.худшаяНевязкаX.toExponential(2),
        'ХУДШАЯ НЕВЯЗКА ЗА КАДР Y': +a.худшаяНевязкаY.toExponential(2),
        'путь собственной пружины Y': +a.вкладСобственныйY.toFixed(2),
        'путь звеньев Y (по убыванию)': links
      };
    });
    const worst = rows.reduce((m, r) => Math.max(m, r['ХУДШАЯ НЕВЯЗКА ЗА КАДР X'], r['ХУДШАЯ НЕВЯЗКА ЗА КАДР Y']), 0);
    const out = {
      ПРЕАМБУЛА: scene(u, eng),
      'АРИФМЕТИКА БЬЁТСЯ': worst < 1e-3 ? 'ДА' : 'НЕТ',
      'худшая невязка за кадр': +worst.toExponential(2),
      пины: rows
    };
    console.log('[Прибор №5 · баланс скоростей] ' + JSON.stringify(out.ПРЕАМБУЛА));
    console.log('  арифметика бьётся: ' + out['АРИФМЕТИКА БЬЁТСЯ'] + ', худшая невязка ' + out['худшая невязка за кадр']);
    return out;
  }

  // ИСПРАВЛЕНО по требованию автора (было: прибор катал СВОЮ формулу цели).
  //
  // БЫЛО ТРИ НАРУШЕНИЯ В ОДНОМ ВЫРАЖЕНИИ:
  //   1. свой обход цепочки вместо единых функций;
  //   2. ветвление «родитель комната → слот, иначе → факт родителя + слот» — то есть СМЕШИВАНИЕ
  //      факта и цели в одной величине (get_fact_pos_x(p) + get_target_slot_x(cur)). В проекте это
  //      прямой запрет: факт складывается с фактом, цель с целью, иначе задача провалена;
  //   3. величины печатались ЛОКАЛЬНЫЕ (координата в метрике своего звена), а назывались
  //      «фактX / цельX» — на вложенных сценах это числа из разных систем, и разрыв между ними
  //      ничего не означает.
  //
  // СТАЛО: обе величины берутся ТОЛЬКО едиными функциями и ТОЛЬКО в мировых:
  //   мировой факт  = M.getWorldPos          (единая ось, вид FACT)
  //   мировая цель  = M.localTargetToWorld   (единая ось, вид TARGET)
  // Прибор больше не выбирает цепочку и не имеет своей формулы — выбирать ему нечем.
  function chain(u, pin) {
    const R = CLSR();
    const rows = [];
    const wf = [0, 0], wt = [0, 0];
    let cur = pin, g = 0;
    while (g++ < 64) {
      const p = u.parentIdx[cur];
      M.getWorldPos(u, cur, wf);
      M.localTargetToWorld(u, cur, wt);
      rows.push({
        тело: cur, кл: u.cls[cur] === R ? 'КОМНАТА' : 'нода',
        'мирФактX': +wf[0].toFixed(2), 'мирЦельX': +wt[0].toFixed(2),
        'мирФактY': +wf[1].toFixed(2), 'мирЦельY': +wt[1].toFixed(2),
        разрывX: +(wf[0] - wt[0]).toFixed(2),
        разрывY: +(wf[1] - wt[1]).toFixed(2),
        vX: +u.get_fact_vel_x(cur).toFixed(2), vY: +u.get_fact_vel_y(cur).toFixed(2),
        активно: !!(u.flags[cur] & 2), пин: u.get_pin_weight(cur) > 0, комната: u.roomIdx[cur]
      });
      if (p < 0) break;
      cur = p;
    }
    const out = { пин: pin, глубина: depthOf(u, pin), звенья: rows,
      'сумма скоростей цепочки X': +rows.reduce((s, r) => s + r.vX, 0).toFixed(2),
      'сумма скоростей цепочки Y': +rows.reduce((s, r) => s + r.vY, 0).toFixed(2),
      'сумма разрывов мирФакт−мирЦель X': +rows.reduce((s, r) => s + r.разрывX, 0).toFixed(2),
      'сумма разрывов мирФакт−мирЦель Y': +rows.reduce((s, r) => s + r.разрывY, 0).toFixed(2) };
    console.log('[Прибор №3 · разложение по звеньям] пин ' + pin);
    console.table ? console.table(rows) : console.log(JSON.stringify(rows));
    return out;
  }

  // ═════════════════════════════════════════════════════════════════════
  // ПРИБОР №4 — ЗДОРОВЬЕ МИРОВОЙ ПРУЖИНЫ
  // Ловит несимметрию обнуления (§3.4) и NaN в новых лентах.
  // Работает и ДО появления мировых лент — тогда честно сообщает, что их нет.
  // ═════════════════════════════════════════════════════════════════════
  function health(u) {
    if (typeof u.get_world_vel_x !== 'function') {
      return { статус: 'мировых лент ещё нет — прибор ждёт шага 2', ok: null };
    }
    let badWorld = 0, badLocal = 0, nan = 0, firstBad = -1;
    for (let i = 0; i < u.count; i++) {
      if (!(u.flags[i] & F_ALIVE)) continue;
      const wvx = u.get_world_vel_x(i), wvy = u.get_world_vel_y(i);
      if (!Number.isFinite(wvx) || !Number.isFinite(wvy)) { nan++; if (firstBad < 0) firstBad = i; continue; }
      if (u.get_pin_weight(i) > 0) {
        // у запиненного локальная скорость обязана быть нулевой
        if (u.get_fact_vel_x(i) !== 0 || u.get_fact_vel_y(i) !== 0) { badLocal++; if (firstBad < 0) firstBad = i; }
      } else {
        // у незапиненного мировая скорость обязана быть нулевой
        if (wvx !== 0 || wvy !== 0) { badWorld++; if (firstBad < 0) firstBad = i; }
      }
    }
    const out = {
      'незапиненные с ненулевой МИРОВОЙ скоростью': badWorld,
      'запиненные с ненулевой ЛОКАЛЬНОЙ скоростью': badLocal,
      'NaN в мировых лентах': nan, первыйНарушитель: firstBad,
      ВЕРДИКТ: (badWorld + badLocal + nan === 0) ? 'ЧИСТО' : 'ПРОВАЛ'
    };
    console.log('[Прибор №4 · здоровье мировой пружины] ' + JSON.stringify(out));
    return out;
  }

  // ═════════════════════════════════════════════════════════════════════
  // ПРИБОР №1 — ТРАССА ПИНА (главный)
  // Пять величин, потому что дрейф и дрожание — РАЗНЫЕ дефекты:
  // нода может стоять в среднем на месте, но дрожать (смещение ~0, СКО и шаг велики),
  // и наоборот — плавно уползти без единого рывка (смещение растёт, шаг мал).
  // ═════════════════════════════════════════════════════════════════════
  function track(eng) {
    const u = eng.universe, M = Graph.math;
    const w = [0, 0];
    const S = {
      eng: eng, u: u, pins: [], frames: 0,
      // на каждый пин: стартовая мировая точка, максимумы, история для СКО
      st: new Map()
    };

    S.arm = function () {
      S.pins.length = 0; S.st.clear(); S.frames = 0;
      for (let i = 0; i < u.count; i++) {
        if (!(u.flags[i] & F_ALIVE) || !(u.get_pin_weight(i) > 0)) continue;
        M.getWorldPos(u, i, w);
        S.pins.push(i);
        S.st.set(i, {
          x0: w[0], y0: w[1], px: w[0], py: w[1], ppx: w[0], ppy: w[1],
          maxDev: 0, maxStep: 0, spikes: 0, hist: [], depth: depthOf(u, i)
        });
      }
      S.scene0 = scene(u, eng);
      return S.pins.length;
    };

    S.sample = function () {
      S.frames++;
      for (const i of S.pins) {
        const s = S.st.get(i);
        if (!s || !(u.flags[i] & F_ALIVE)) continue;
        M.getWorldPos(u, i, w);
        const x = w[0], y = w[1];
        const dev = Math.max(Math.abs(x - s.x0), Math.abs(y - s.y0));
        if (dev > s.maxDev) s.maxDev = dev;
        const step = Math.max(Math.abs(x - s.px), Math.abs(y - s.py));
        if (step > s.maxStep) s.maxStep = step;
        // однокадровый выброс: ушёл и вернулся (кадр отличается от обоих соседей, соседи близки)
        if (Math.abs(s.px - s.ppx) > 1 && Math.abs(x - s.px) > 1 && Math.abs(x - s.ppx) < 0.5) s.spikes++;
        if (Math.abs(s.py - s.ppy) > 1 && Math.abs(y - s.py) > 1 && Math.abs(y - s.ppy) < 0.5) s.spikes++;
        s.hist.push(x, y);
        if (s.hist.length > 240) s.hist.splice(0, s.hist.length - 240);   // ~последние 2 сек
        s.ppx = s.px; s.ppy = s.py; s.px = x; s.py = y;
      }
    };

    S.report = function (label) {
      const sc = scene(u, eng);
      const warn = sceneWarning(sc);
      const rows = [];
      for (const i of S.pins) {
        const s = S.st.get(i);
        if (!s) continue;
        const alive = !!(u.flags[i] & F_ALIVE);
        if (alive) M.getWorldPos(u, i, w);
        // СКО за последнюю секунду — мера дрожания на месте
        let mx = 0, my = 0, k = 0;
        for (let q = 0; q < s.hist.length; q += 2) { mx += s.hist[q]; my += s.hist[q + 1]; k++; }
        let sd = 0;
        if (k > 1) {
          mx /= k; my /= k;
          for (let q = 0; q < s.hist.length; q += 2) {
            const dx = s.hist[q] - mx, dy = s.hist[q + 1] - my;
            sd += dx * dx + dy * dy;
          }
          sd = Math.sqrt(sd / k);
        }
        rows.push({
          пин: i, глубина: s.depth, жив: alive,
          дрейфX: alive ? +(w[0] - s.x0).toFixed(2) : null,
          дрейфY: alive ? +(w[1] - s.y0).toFixed(2) : null,
          максОтклонение: +s.maxDev.toFixed(2),
          максШагЗаКадр: +s.maxStep.toFixed(2),
          выбросов: s.spikes,
          СКО: +sd.toFixed(3)
        });
      }
      const out = { СЦЕНА: sc, кадров: S.frames, пины: rows };
      if (warn) out.ПРЕДУПРЕЖДЕНИЕ = warn;
      console.log('[Прибор №1 · трасса пина]' + (label ? ' ' + label : ''));
      console.log('  СЦЕНА: ' + JSON.stringify(sc) + (warn ? '\n  ' + warn : ''));
      console.table ? console.table(rows) : console.log(JSON.stringify(rows));
      return out;
    };

    S.arm();
    return S;
  }

  Graph.PinProbes = { scene, sceneWarning, identity, chain, health, track, depthOf, velocityBalance };
})();
