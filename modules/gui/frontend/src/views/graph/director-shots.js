// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* РЕЖИССЁР — ПЛАНЫ И ОПЕРАТОР (владелец, 21.10.2026).

   Эпизод — одна область интереса; в нём — серия ПЛАНОВ по идиоме (как в кино: общий → средний → ближний и т. п.).
   Здесь — чистые правила (какие идиомы, сколько длится план) и ОПЕРАТОР: как поставить кадр (центр и масштаб), как
   перейти (плавно или склейкой) и как камера едва заметно движется, пока стоим.

   Планы (крупность — доля видимой части, которую занимает рамка того, что в кадре):
   - WS — общий: область и немного соседей вокруг, рамка — 1/1,5 экрана по ширине и высоте; дальше, чем карточки ещё
     полные (minCardPx), не отъезжает — тогда в кадре середина горячих нод, а не всё;
   - MS — средний: 2–6 нод, заголовки читаемы;
   - S2 — двойка: два агента (и стрелка между ними);
   - CU — ближний: одна карточка на 55–70 % высоты — текст читаем.

   Переходы (ресерч §3.5, §5.5): внутри эпизода склейка разрешена, только если масштаб меняется в ≥ 2 раза (иначе
   «скачок» — jump cut), и берётся в 40 % таких случаев, иначе плавный зум; реакционный план — склейка всегда (объект
   другой). Между эпизодами — склейка, если путь длиннее 3,5 экрана; иначе перелёт. Время перелёта — от «длины пути»:
   экраны сдвига плюс смена масштаба (FLY: между эпизодами до 4 с, внутри до 3 с, к общему плану 3 с). Склейка — с
   коротким притемнением.
   Прилетели — проверить, видны ли герои (за время перелёта ноды могли уехать: укладка, рождения): нет — догнать
   коротким плавным подлётом, как оператор «а где они? а, вот они» (владелец, 21.10.2026); на стоянке — проверять дальше.
   Движение на стоянке (§5.4): наезд 4–8 % (на CU ≤ 5 %), отъезд 5–10 %, дрейф вбок ≤ 8 % ширины; скорость зума ≤ 1,5 %/с,
   дрейфа ≤ 1 % ширины/с; один вид не два раза подряд, дрейф — то вправо, то влево. Без анимаций — без движения и только
   склейки.

   Камера читается ручкой движка engine.getCamera() → { cx, cy, k } — центр видимой части в мире и масштаб (Д-35). */

// ── планы ──
// fill — доля высоты видимой части под рамку; fillW — доля ширины; pad — рамка шире нод (соседи вокруг);
// minCardPx — самая мелкая карточка в кадре не меньше (px экрана): дальше камера не отъезжает — иначе уровень
// детализации движка (lodPx: ≥ 95 — полная карточка) прячет содержимое в силуэты и «что показываем» не понять
// (владелец, 21.10.2026: общий план — «по ширине-высоте раза в 1,5 меньше экрана», не отъезжать сильно)
export const SIZE = {
  WS: { fill: 0.67, fillW: 0.67, pad: 1.3, base: 4.5, minCardPx: 140 },
  MS: { fill: 0.8, fillW: 0.9, pad: 1, base: 7, minCardPx: 200 },
  S2: { fill: 0.8, fillW: 0.9, pad: 1, base: 6.5, minCardPx: 200 },
  CU: { fill: 0.62, fillW: 0.9, pad: 1, base: 9, minCardPx: 0 },
};
export const SHOT_MIN_S = 4;
const SHOT_MAX_S = 13, PER_HERO_S = 1.5, SIGMA = 0.35;
// КАРТОЧКА ИЛИ УЗЕЛОК — по размеру тела в мире: карточка агента 336×485, тула 220×293, узелок ~60. Крупность и «пол»
// читаемости — только по карточкам: прежде узелок (61) принимался за карточку, и «пол» 200 px наезжал в ×3,3, а ближний
// план по узелку — в ×11: буквы во весь экран (владелец, 21.10.2026).
export const BEAD_WORLD = 150;
// ПОТОЛОК: ни одна карточка в кадре не выше этой доли видимой высоты; карточек нет (одни узелки) — не крупнее, чем
// карточка агента стандартного размера на ближнем плане
const CAP_FILL = 0.7;

/* Идиомы по виду области (ресерч §5.3): [вес, [план, кто в кадре, cut?]].
   Кто: region — вся область; hot — самый горячий агент; a / b — участники пары; parent — родитель; kid — самый горячий
   ребёнок. cut: 'pulse' — план кончается на импульсе от a к b (склейка на действии), иначе по времени. */
export const IDIOMS = {
  solo: [
    [40, [['MS', 'region'], ['CU', 'hot']]],
    [25, [['MS', 'region']]],
    [20, [['WS', 'region'], ['MS', 'region'], ['CU', 'hot']]],
    [15, [['CU', 'hot'], ['MS', 'region']]],
  ],
  dialog: [
    [35, [['S2', 'region'], ['CU', 'a', 'pulse'], ['CU', 'b'], ['S2', 'region']]],
    [25, [['S2', 'region']]],
    [20, [['WS', 'region'], ['S2', 'region'], ['CU', 'a']]],
    [20, [['SLIDE', 'line'], ['S2', 'region']]],   // скольжение вдоль стрелки пары
  ],
  // ожидание и связь — сцены стрелки: скольжение ПЕРВЫМ планом (подлёт к стрелке двойкой встроен в план, director.js):
  // вторым его не ставим — эпизод тихой области гистерезис обрывает после первого плана, и до скольжения не доходило
  wait: [
    [100, [['SLIDE', 'line'], ['S2', 'region']]],
  ],
  // связь пары без переписки
  link: [
    [100, [['SLIDE', 'line'], ['S2', 'region']]],
  ],
  brood: [
    [50, [['CU', 'parent'], ['MS', 'region']]],
    [30, [['MS', 'region'], ['CU', 'kid']]],
    [20, [['MS', 'region']]],
  ],
  crowd: [
    [40, [['WS', 'region'], ['MS', 'region'], ['CU', 'hot']]],
    [30, [['WS', 'region'], ['MS', 'region']]],
    [20, [['WS', 'region']]],
    [10, [['MS', 'region'], ['CU', 'hot']]],
  ],
};

/* Выбрать идиому: веса, недавно выбранные (последние два эпизода) — вдвое реже. fresh — область новая (давно не
   видели) или до неё склейка: первый план не ближний (§5.3, «общие правила»). → { id, shots: [{ size, who, cut }] } */
export function pickIdiom(type, rng, recent, fresh) {
  const list = IDIOMS[type];
  if (!list) return { id: type + ':0', shots: [{ size: 'MS', who: 'region' }] };
  const w = list.map(([v], k) => v * (recent.includes(type + ':' + k) ? 0.5 : 1));
  let r = rng.next() * w.reduce((s, x) => s + x, 0), k = 0;
  for (; k < w.length - 1; k++) { r -= w[k]; if (r < 0) break; }
  const shots = list[k][1].map(([size, who, cut]) => ({ size, who, cut: cut || null }));
  if (fresh && shots[0].size === 'CU') shots.unshift({ size: 'MS', who: 'region', cut: null });   // скольжение и так начинается подлётом двойкой
  return { id: type + ':' + k, shots };
}

/* Длительность плана, мс: база вида × темп + 1,5 с на каждого лишнего героя, логнормально вокруг (σ 0,35). */
export function shotMs(size, heroes, tempoK, rng) {
  if (!SIZE[size]) size = 'S2';
  const u1 = Math.max(1e-9, rng.next()), u2 = rng.next();
  const z = Math.sqrt(-2 * Math.log(u1)) * Math.cos(2 * Math.PI * u2);
  const base = (SIZE[size].base + PER_HERO_S * Math.max(0, heroes - 1)) * tempoK;
  return 1000 * Math.min(SHOT_MAX_S * tempoK, Math.max(SHOT_MIN_S, base * Math.exp(SIGMA * z - SIGMA * SIGMA / 2)));
}

// ── оператор ──
const CUT_RATIO = 2;            // склейка внутри эпизода — разрешена от такой разницы масштабов (меньше — «скачок»)
const CUT_SHARE = 0.4;          // …и выбирается в такой доле случаев, иначе плавный зум (ресерч: «зум 0,8–1,5 с либо склейка»)
const CUT_SCREENS = 3.5;        // между эпизодами — склейка, если дальше стольких экранов
// время перелёта, с: base + perScreen · «длина пути» (экраны + смена масштаба), в пределах [min, max]; дальние — дольше,
// чтобы камера не разгонялась (владелец: «на больших расстояниях добавлять секунду-две»)
const ZOOM_SCREENS = 1;
const FLY = { between: { base: 0.7, perScreen: 0.55, min: 0.9, max: 4 }, within: { base: 0.8, perScreen: 0.45, min: 1, max: 3 }, overview: 3 };
const DRIFT = { delayMs: 400, endMs: 300, zoomPerS: 0.015, sidePerS: 0.01 };
// скольжение вдоль стрелки: размытие на вершине, пределы масштаба, сдвиг концов вбок (доля видимой ширины, но не больше
// доли длины стрелки), скорость
// (доля видимой ширины в секунду), разгон и торможение, пределы длительности; высота камеры на всём пути одна — под
// размытие на вершине, но карточка у концов не выше capFill экрана; стрелки короче minLen мира — не сцена
const SLIDE = { blur: 0.7, kMin: 0.35, kMax: 2.2, side: 0.15, sideOfLen: 0.2, widthPerS: 0.28, easeS: 0.9, minS: 3.5, maxS: 9, capFill: 0.7, minLen: 900 };
const DRIFT_KINDS = { CU: ['in', 'hold'], MS: ['in', 'out', 'side'], S2: ['side', 'in'], WS: ['side', 'out'] };
const DRIFT_AMP = { in: { CU: 0.04, MS: 0.06, S2: 0.06 }, out: { MS: 0.06, WS: 0.08 }, side: 0.07 };

export function createOperator({ engine, host, rng, refCardH }) {
  const reduced = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
  let lastKind = null, sideSign = 1;

  const flash = document.createElement('div');
  flash.className = 'director-cut';
  host.appendChild(flash);

  function view() {
    const ins = engine.getViewInsets(), w = host.clientWidth, h = host.clientHeight;
    return { x: ins.left, y: ins.top, w: Math.max(1, w - ins.left - ins.right), h: Math.max(1, h - ins.top - ins.bottom) };
  }
  // где камера: центр видимой части в мире и масштаб (Д-35)
  function here() {
    const c = engine.getCamera(), V = view();
    return { cx: c.cx, cy: c.cy, k: c.k, V };
  }
  // точка экрана (px хоста) → мир, при текущей камере
  function toWorld(H, sx, sy) { return { x: H.cx + (sx - (H.V.x + H.V.w / 2)) / H.k, y: H.cy + (sy - (H.V.y + H.V.h / 2)) / H.k }; }

  /* Кадр для нод (номера тел движка) и плана: { cx, cy, k, w, h } в мире или null. */
  function frameOf(nodes, size) {
    const H = here(), k0 = H.k;
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity, mx = 0, my = 0, n = 0, small = Infinity, tall = 0;
    for (const i of nodes) {
      const r = engine.screenRectOf(i);
      if (!r) continue;
      x0 = Math.min(x0, r.x); y0 = Math.min(y0, r.y); x1 = Math.max(x1, r.x + r.w); y1 = Math.max(y1, r.y + r.h);
      mx += r.x + r.w / 2; my += r.y + r.h / 2; n++;
      const size = Math.max(r.w, r.h) / k0;              // размер тела в мире
      if (size >= BEAD_WORLD) { small = Math.min(small, size); tall = Math.max(tall, r.h / k0); }   // карточки, не узелки
    }
    if (!n) return null;
    const s = SIZE[size], V = H.V;
    const w = Math.max(1, ((x1 - x0) / k0) * s.pad), h = Math.max(1, ((y1 - y0) / k0) * s.pad);
    const mid = toWorld(H, (x0 + x1) / 2, (y0 + y1) / 2);
    let cx = mid.x, cy = mid.y;
    let k = Math.min((s.fill * V.h) / h, (s.fillW * V.w) / w);
    // не дальше, чем карточки ещё полные: не влезает — в кадре середина нод (сколько влезет), а не всё мелко
    const kMin = s.minCardPx && small < Infinity ? s.minCardPx / small : 0;
    let clamped = false;
    if (k < kMin) { k = kMin; const c = toWorld(H, mx / n, my / n); cx = c.x; cy = c.y; clamped = true; }
    const kCap = (CAP_FILL * V.h) / (tall || refCardH());
    if (k > kCap) k = kCap;
    return { cx, cy, k, w, h, clamped };
  }

  function cut(f) {
    if (!reduced) { flash.removeAttribute('data-on'); void flash.offsetWidth; flash.setAttribute('data-on', ''); }
    engine.flyToPoint(f.cx, f.cy, 0, f.k);
  }

  /* Видны ли герои плана (камера встала — «а где они?»). Рамка влезает целиком — каждый в видимой части; не влезает
     (clamped: карточки не мельчим) — их середина в центральной половине кадра. */
  function lost(nodes, f) {
    const V = view(), tol = 4;
    let mx = 0, my = 0, n = 0;
    for (const i of nodes) {
      const r = engine.screenRectOf(i);
      if (!r) continue;
      n++; mx += r.x + r.w / 2; my += r.y + r.h / 2;
      if (!f.clamped && (r.x < V.x - tol || r.y < V.y - tol || r.x + r.w > V.x + V.w + tol || r.y + r.h > V.y + V.h + tol)) return true;
    }
    if (!n) return false;
    mx /= n; my /= n;
    return f.clamped && (Math.abs(mx - (V.x + V.w / 2)) > V.w / 4 || Math.abs(my - (V.y + V.h / 2)) > V.h / 4);
  }
  /* Догнать: «а, вот они» — короткий плавный подлёт к новому месту (не склейка). → мс до прибытия. */
  function catchUp(f) {
    const H = here(), diag = Math.hypot(H.V.w, H.V.h) || 1;
    const screens = (Math.hypot(f.cx - H.cx, f.cy - H.cy) * H.k) / diag;
    const sec = Math.min(1.6, Math.max(0.6, 0.5 + 0.6 * (screens + Math.abs(Math.log(f.k / H.k)))));
    engine.flyToPoint(f.cx, f.cy, sec, f.k);
    return sec * 1000;
  }

  /* Перейти к кадру. between — между эпизодами; cutHere — склейка на действии (реакционный план: объект другой, так что
     склейка без «скачка» при любой разнице масштабов). → мс до прибытия. */
  function go(f, between, cutHere) {
    const H = here();
    const diag = Math.hypot(H.V.w, H.V.h) || 1;
    const screens = (Math.hypot(f.cx - H.cx, f.cy - H.cy) * H.k) / diag;
    const ratio = Math.max(f.k / H.k, H.k / f.k);
    if (reduced || cutHere || (between ? screens > CUT_SCREENS : ratio >= CUT_RATIO && rng.next() < CUT_SHARE)) { cut(f); return 0; }
    // «длина пути» — экраны сдвига плюс смена масштаба (как у van Wijk–Nuij: одна e-кратная смена масштаба ≈ экран);
    // без масштаба перелёт «ближний → дальний общий» выходил коротким, и камера моталась (владелец, 21.10.2026)
    const path = screens + ZOOM_SCREENS * Math.abs(Math.log(ratio));
    const T = between ? FLY.between : FLY.within;
    const sec = Math.min(T.max, Math.max(T.min, T.base + T.perScreen * path));
    engine.flyToPoint(f.cx, f.cy, sec, f.k);
    return sec * 1000;
  }

  /* Общий план (вписать всё) — движок сам. → мс до прибытия. */
  function overview(between) {
    if (reduced) { engine.flyTo([], 0); return 0; }
    const sec = between ? FLY.overview : FLY.within.max;
    engine.flyTo([], sec);
    return sec * 1000;
  }

  /* Движение на стоянке: от текущего кадра, durMs — сколько осталось стоять. along — { x, y } направление (двойка). */
  function drift(size, durMs, along) {
    if (reduced || durMs < 1500) return null;
    const kinds = (DRIFT_KINDS[size] || ['hold']).filter((k) => k !== lastKind);
    const kind = kinds.length ? kinds[Math.floor(rng.next() * kinds.length)] : 'hold';
    lastKind = kind;
    if (kind === 'hold') return kind;
    const H = here(), sec = durMs / 1000;
    let cx = H.cx, cy = H.cy, k = H.k;
    if (kind === 'in' || kind === 'out') {
      const amp = Math.min((DRIFT_AMP[kind][size] || 0.05), DRIFT.zoomPerS * sec);
      k = kind === 'in' ? H.k * (1 + amp) : H.k / (1 + amp);
    } else {
      const amp = Math.min(DRIFT_AMP.side, DRIFT.sidePerS * sec) * (H.V.w / H.k);
      let dx = 1, dy = 0;
      if (along && (along.x || along.y)) { const n = Math.hypot(along.x, along.y); dx = along.x / n; dy = along.y / n; }
      cx += dx * amp * sideSign; cy += dy * amp * sideSign;
      sideSign = -sideSign;
    }
    engine.flyToPoint(cx, cy, sec, k);
    return kind;
  }

  /* СКОЛЬЖЕНИЕ ВДОЛЬ СТРЕЛКИ (владелец, 21.10.2026; движок — Д-37): камера едет по кривой (flyPath) от начала стрелки,
     сдвинутого вбок, через вершину дуги к концу, сдвинутому в другую сторону, — так виден параллакс; масштаб — под
     размытие SLIDE.blur на вершине (боке: середина размыта, концы у нод чёткие), но в пределах [kMin, kMax]; скорость —
     ровная, SLIDE.widthPerS видимой ширины в секунду; длительность — от экранной длины. → { start, keys, sec } | null
     (стрелка не нарисована в последнем кадре, плоская или без анимаций — тогда план двойкой). */
  function slideOf(h) {
    const ov = engine.overlay;
    if (reduced || !ov || h == null || h < 0) return null;
    const g = ov.lineGeom(h);
    if (!g || g.points.length < 8 || g.len < SLIDE.minLen) return null;   // короткая — дуга низкая, проезжать нечего
    const s0 = ov.scaleForBlur(h, SLIDE.blur);
    if (!(s0 > 0)) return null;
    // ВЫСОТА КАМЕРЫ ОДНА НА ВЕСЬ ПРОЕЗД (владелец, 29.10.2026): масштаб под боке на вершине (в пределах [kMin, kMax]) —
    // и у концов тот же, без «дыхания» дальше-ближе-дальше; ноды у концов чёткие сами (дуга там низкая). Потолок —
    // карточка не выше capFill экрана: у короткой стрелки масштаб под боке крупный, и без потолка нода у конца — во весь
    // экран (там потолок чуть урезает боке). Прежде у концов был свой потолок (средний план, endFill 0.45) — камера
    // отъезжала у нод и подлетала к середине
    const V = view(), s = Math.min(SLIDE.kMax, Math.max(SLIDE.kMin, s0), (SLIDE.capFill * V.h) / refCardH());
    const P = g.points, n = P.length, a = P[Math.round(n * 0.08)], b = P[Math.round(n * 0.92) - 1];
    let apex = P[0];
    for (const p of P) if (p.z > apex.z) apex = p;
    const dx = b.x - a.x, dy = b.y - a.y, L = Math.hypot(dx, dy) || 1, nx = -dy / L, ny = dx / L;
    const off = Math.min((SLIDE.side * V.w) / s, SLIDE.sideOfLen * g.len);   // короткая стрелка — и отход меньше, иначе камера едет больше вбок, чем вдоль
    const start = { x: a.x + nx * off, y: a.y + ny * off, k: s };
    const keys = [start, { x: apex.x, y: apex.y, k: s }, { x: b.x - nx * off, y: b.y - ny * off, k: s }];
    const sec = Math.min(SLIDE.maxS, Math.max(SLIDE.minS, (g.len * s) / (SLIDE.widthPerS * V.w) + 2 * SLIDE.easeS));
    return { start, keys, sec };
  }
  function slideGo(sl, between) { return go({ cx: sl.start.x, cy: sl.start.y, k: sl.start.k }, between); }
  function slideRun(sl) { engine.flyPath(sl.keys, sl.sec, { easeSec: SLIDE.easeS }); }

  return { frameOf, go, overview, drift, lost, catchUp, here, view, slideOf, slideGo, slideRun, get reduced() { return reduced; }, destroy() { flash.remove(); },
    DRIFT };
}
