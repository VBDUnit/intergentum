// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · СЛОЙ ОВЕРЛЕЯ — мир оверлеев экземпляра движка. Решения автора — §0 плана.

   Что здесь: реестр ассетов, ленты экземпляров (линии и объекты), хэндлы, анимации, кадр (геометрия → DOM),
   попадание указателя. Чего здесь НЕТ: записи в ленты мира нод. Мир нод только читается — дверями и через
   прямоугольник тела у DomBackend (bodyWorldRect: карточка / узелок / рамка комнаты).

   Слой — неподвижный экранный div поверх мира (создаёт DomBackend.attach). Матрицы считаются сразу в экранных px.
   Рендер — только transform / opacity / background-image / background-position (без SVG, canvas, теней, blur).

   АССЕТ (внутренний вид, общий для простых и составных):
     size: [W, H]            — текстельное пространство (исходная картинка), все части в нём
     points: { A, B, J1… }   — именованные точки в текстелях; A и B — концы линии
     joints: ['J1', …]       — точки, которые сдвигает параллакс
     parts: [{ from, to, p0, p1, rect, curve, lods }] — части; p0/p1 — точки крепления в текстелях,
            rect — прямоугольник картинки части в текстелях, curve — средняя линия (текстели, для клика),
            lods — [{ lod, W, H, src: строка | { w, b }, cols, rows }] (lod — сторона уровня всей картинки)
     maxLod, frames, fps, loop, strokeTex, kMin, kMax, hitPx, bleedPx, fadeStartK, fadeEndK,
     parallax: { f, maxShiftK, fsCap, axis } | null, pivot, hull
   Простой ассет — составной из одной части A→B без стыков.

   ТИПЫ (реформа 09.10.2026, решение автора): ядро не знает, как рисуется экземпляр. У ассета есть A.type, тип
   регистрируется Overlay.defineType(name, impl) и отвечает за кадр, попадание и своё состояние на слот:
     frame(ov, s, A, ctx, op) → 1 нарисован / 0 нечего / −1 сирота; ctx = { u, cam, dom, tone, now, anim, writes }
     hit(ov, s, A, sx, sy, best, m) → best          release(ov, s) — снять DOM слота (скрыт / удалён)
     reset(ov, s) — слот выдан заново: состояние прошлого жильца стереть        attach(ov) / detach(ov)
     getBackdrop / setBackdrop(ov, A, x), getParam / setParam(ov, A, key, x) — ручки HUD
     anim(ov, now) — кадр экрана мимо движка (animTick); busy(ov) → true — тип сейчас хочет такие кадры (Engine.idleState)
     click(ov, s, A, hit) — своё действие по клику (до onOverlayClick хозяина)
     prepare(ov, ctx) — до обхода экземпляров (заводит/снимает свои авто-экземпляры)
     anim(ov, now) → записей — АНИМАЦИЯ БЕЗ ДВИЖКА: зовётся каждый кадр экрана (engine.js, до дросселя) и в конце кадра
       оверлея; пишет только то, что меняется со временем при неподвижной геометрии (кадр спрайта, прозрачность). Такой
       тип не ставит ctx.anim — движок спит, анимации идут своей частотой.
   Ядро: ленты, хэндлы, твины и импульс, сироты, порядок слоёв, концы связи (_ends → this._E), потолок над нодами
   (_cover), бюджет элементов (_bd/_bud). Типы в ядре: 'sprite' (здесь), 'dash' (overlay-dash.js).
   СЛОИ — фиксированный стек экранных контейнеров снизу вверх: warm (тёплый кэш картинок), sprite, marker, затем слои
   3D-пунктира shadow, main, glow, arrow — пунктир в 3D, он и его тени над всеми плоскими оверлеями (решение автора). Тип кладёт элементы в нужный слой; порядок не зависит от того, кто нарисовался первым.
*/
(function () {
  const Graph = window.Intergentum.graph;
  if (Graph.__loaded_overlay) { console.warn('[Intergentum] модуль overlay: повторное исполнение подавлено (П-1)'); return; }
  Graph.__loaded_overlay = 1;

  // ── ТУЛТИП У КУРСОРА (общий вид: режим рисования, подсказка линии — Д-23) ──
  // Один элемент в хосте, вне слоёв; запись — только при смене текста / темы / позиции. Сторона: левая половина экрана —
  // справа от курсора, правая — слева; гистерезис ±5 % ширины. Ширина текста меряется один раз на смену текста.
  function CursorTip(engine) { this.e = engine; this.el = null; this._side = null; }
  CursorTip.prototype.show = function (txt, maxW) {
    let el = this.el; const host = this.e.dom.host;
    if (txt == null) { this.hide(); return; }
    if (!el || el.parentNode !== host) {
      el = this.el = document.createElement('div'); el.setAttribute('data-draw-tip', '1');
      el.style.cssText = 'position:absolute;left:0;top:0;z-index:7;pointer-events:none;box-sizing:border-box;padding:6px 9px;border-radius:6px;' +
        'font:12px/1.35 system-ui, -apple-system, "Segoe UI", sans-serif;white-space:normal;overflow-wrap:anywhere;text-wrap:pretty;';
      host.appendChild(el); el._t = null; el._th = ''; el._tr = ''; el._mw = 0;
    }
    if (el.style.display === 'none') el.style.display = '';
    this.theme();
    if (el._mw !== maxW) { el.style.maxWidth = maxW + 'px'; el._mw = maxW; }
    if (el._t !== txt) { el.textContent = txt; el._t = txt; el._w = el.offsetWidth; el._h = el.offsetHeight; }
  };
  CursorTip.prototype.hide = function () { const el = this.el; if (el && el.style.display !== 'none') el.style.display = 'none'; };
  CursorTip.prototype.visible = function () { return !!this.el && this.el.style.display !== 'none' && this.el._t != null; };
  CursorTip.prototype.text = function () { return this.el ? this.el._t : null; };
  // смена темы — только видимый (Д-20)
  CursorTip.prototype.theme = function () {
    const el = this.el; if (!el) return;
    const th = this.e.dom.theme === 'light' ? 'light' : 'dark';
    if (el._th !== th) { el.style.background = th === 'light' ? 'var(--eng-bg, #f1ece2)' : '#2b2b2b'; el.style.color = th === 'light' ? '#000' : '#fff';
      el.style.boxShadow = 'none'; el.style.border = th === 'light' ? '1px solid rgba(0,0,0,.18)' : '1px solid rgba(255,255,255,.08)'; el._th = th; }
  };
  CursorTip.prototype.place = function (px, py, gap, siblings) {
    const el = this.el;
    if (!el || px == null || el.style.display === 'none' || el._t == null) return;
    const cam = this.e.camera, g = gap, w = el._w || 0, h = el._h || 0;
    if (this._side == null) this._side = px < cam.vw / 2 ? 1 : -1;
    if (this._side > 0 && px > cam.vw * 0.55) this._side = -1; else if (this._side < 0 && px < cam.vw * 0.45) this._side = 1;
    let x = this._side > 0 ? px + g : px - g - w, y = py + g;
    if (y + h > cam.vh - 4) y = py - g - h;
    x = Math.max(4, Math.min(cam.vw - w - 4, x)); y = Math.max(4, y);
    // Уже размещённые подсказки старших указателей остаются на месте.
    if (siblings) for (const q of siblings.values()) {
      if (q.tip === this) break;
      const r = q.tip?.rect;
      if (!r || !q.tip.visible() || x + w <= r.x || r.x + r.w <= x || y + h <= r.y || r.y + r.h <= y) continue;
      y = r.y + r.h + 4 + h <= cam.vh ? r.y + r.h + 4 : Math.max(4, r.y - h - 4);
    }
    this.rect = { x, y, w, h };
    const tr = 'translate(' + Math.round(x) + 'px,' + Math.round(y) + 'px)';
    if (el._tr !== tr) { el.style.transform = tr; el._tr = tr; }
  };
  Graph.CursorTip = CursorTip;

  const KIND = { LINK: 1, OBJ: 2 };
  const F = { ALIVE: 1, CLICK: 2, REMOVE_FADED: 4, ORPHAN: 8, VIS: 16, PULSE: 32, HOVER: 64, NODE_WIDTH: 128 };   // HOVER — ловит наведение, не клик
  const MAXP = 8;                 // частей у ассета не больше
  const GEN_MUL = 1048576;        // хэндл = слот + поколение·2²⁰ (обычное число, без битовых операций — знак не портится)
  // kMin/kMax (доли продольного растяжения) по умолчанию ВЫКЛ — решение автора 07.10.2026: толщина зависит от масштаба,
  // а не от расстояния между нодами. Остались ручкой ассета/экземпляра.
  const DEF = { strokeTex: 4, kMin: 0, kMax: 0.6, hitPx: 6, bleedPx: 12, fadeStartK: 1, fadeEndK: 2, minLenPx: 80, insetK: 1 };   // minLenPx/insetK — решения автора 07.10.2026
  const TYPES = Object.create(null), TYPE_LIST = [];
  // 3D-пунктир (тени, штрихи, свечение, стрелки) — НАД всем остальным, включая свои тени (решение автора 09.10.2026: он в 3D)
  const LAYERS = ['warm', 'sprite', 'marker', 'shadow', 'main', 'glow', 'arrow'];
  const HB = 32;                  // корзин гистограмм бюджета

  function Overlay(engine) {
    this.e = engine;
    this.cfg = engine.cfg;
    const U = Graph.Universe;
    this._linkBodyFlags = U.F_ALIVE | (this.cfg.overlayLiveActivityLinks ? U.F_ACT_LIVE : 0);
    this.assets = [];
    this.assetByName = new Map();
    this._hovers = new Map();
    this.cap = 0;
    this.hw = 0;                  // верхняя отметка слотов
    this.free = [];
    this.live = new Int32Array(64); this.liveN = 0;
    this.data = new Map();        // хэндл → данные GUI (вне лент)
    this.layer = null;
    this.views = [];              // слот → { w, parts[], … } (DOM экземпляра, пока виден)
    this._viewPool = [];
    this._anim = false;
    this.layers = null;           // имя → контейнер (LAYERS), создаются в attach
    this._s2 = [0, 0]; this._s2b = [0, 0];
    // КОНЦЫ СВЯЗИ (_ends): экранные прямоугольники и радиусы концевых нод после заглубления, точки концов, прозрачность нод
    this._E = { ra: [0, 0, 0, 0], rb: [0, 0, 0, 0], qa: [0, 0, 0, 0], qb: [0, 0, 0, 0], cp: [0, 0, 0, 0], pv: [0, 0, 0, 0], nodeOp: 1 };
    this._ctx = { u: null, cam: null, dom: null, tone: 'w', now: 0, anim: false, writes: 0, prioM: 1 };
    this._pt = new Float32Array(2 * 128);   // скрэтч ломаной в экранных координатах
    this._P = {};                           // скрэтч именованных экранных точек кадра
    this.stats = { экземпляров: 0, видно: 0, записей: 0, сирот: 0 };
    this._grow(64);
  }

  // ── ЛЕНТЫ ──
  const LANES = [
    ['kind', Uint8Array, 1], ['flags', Uint8Array, 1], ['arrow', Uint8Array, 1], ['asset', Int16Array, 1], ['slotGen', Int32Array, 1], ['liveAt', Int32Array, 1],
    ['bA', Int32Array, 1], ['bB', Int32Array, 1], ['gA', Int32Array, 1], ['gB', Int32Array, 1],
    ['thick', Float32Array, 1], ['thickScr', Uint8Array, 1], ['kMinI', Float32Array, 1], ['minLenI', Float32Array, 1], ['farOn', Uint8Array, 1], ['farA', Float32Array, 2], ['farB', Float32Array, 2], ['farC', Uint8Array, 1], ['farK', Float64Array, 10], ['kMaxI', Float32Array, 1],
    ['prioOp', Float32Array, 1], ['prioM', Float32Array, 1],
    ['heightMul', Float32Array, 1],
    ['headA', Int16Array, 1], ['headB', Int16Array, 1],
    ['lgN', Int16Array, 1], ['lgE', Int32Array, 16], ['lgUp', Uint8Array, 1],   // Д-43: путь связи по родословной (0 — дуга); lgUp 1 — from предок   // наконечник у from / у to: −1 нет, 0 — стрелка стиля, ≥ 1 — свой (defineHead)   // 3D-пунктир: коэффициент высоты арки к стилевой (1 — как у стиля)   // над приоритетной нодой: коэффициент (NaN — из cfg) и текущий множитель
    ['op', Float32Array, 1], ['opFrom', Float32Array, 1], ['opTo', Float32Array, 1], ['opT0', Float64Array, 1], ['opDur', Float32Array, 1],
    ['animT0', Float64Array, 1], ['fps', Float32Array, 1], ['loop', Uint8Array, 1], ['life', Float32Array, 1],
    ['ancU', Float32Array, 1], ['ancV', Float32Array, 1], ['offX', Float32Array, 1], ['offY', Float32Array, 1],
    ['wx', Float32Array, 1], ['wy', Float32Array, 1], ['szW', Float32Array, 1], ['szH', Float32Array, 1], ['worldK', Float32Array, 1],
    // кеш кадра: матрицы частей (текстели → экран), уровень, кадр, итоговая прозрачность, AABB на экране
    ['mat', Float32Array, MAXP * 6], ['lodI', Int8Array, 1], ['frameI', Int16Array, 1], ['opOut', Float32Array, 1], ['aabb', Float32Array, 4]
  ];
  Overlay.prototype._grow = function (n) {
    for (const [name, Ctor, mul] of LANES) {
      const a = new Ctor(n * mul);
      if (this[name]) a.set(this[name]);
      this[name] = a;
    }
    this.cap = n;
  };

  // ── АССЕТЫ ──
  Overlay.prototype._assetIndex = function (name) {
    let i = this.assetByName.get(name);
    if (i === undefined) { i = this.assets.length; this.assets.push({ name, ready: false }); this.assetByName.set(name, i); }
    return i;
  };
  function num(v, d) { return typeof v === 'number' && v === v ? v : d; }
  Overlay.prototype._finish = function (name, A) {
    const i = this._assetIndex(name);
    A.name = name; A.ready = true; A.type = 'sprite';
    A.frames = Math.max(1, num(A.frames, 1) | 0); A.fps = num(A.fps, 30); A.loop = !!A.loop;
    for (const k in DEF) A[k] = num(A[k], DEF[k]);
    A.maxLod = 0;
    for (const p of A.parts) {
      p.lods.sort((x, y) => x.lod - y.lod);
      for (const L of p.lods) if (L.lod > A.maxLod) A.maxLod = L.lod;
      p.curveN = p.curve ? (p.curve.length / 2) | 0 : 0;
    }
    A.lodList = A.parts[0].lods.map((L) => L.lod);
    // ПРЕДЗАГРУЗКА УРОВНЕЙ (07.10.2026, жалоба автора: линия пропадала на смене уровня). background-image с новым url
    // браузер показывает только после загрузки И декодирования — до этого элемент пуст. Поэтому все уровни всех частей
    // в обеих версиях грузятся и декодируются заранее (ссылки держит ассет — декодированное не выкидывается),
    // а кадр переключает уровень, только когда он готов у ВСЕХ частей (иначе остаётся на прежнем).
    for (const p of A.parts) for (const L of p.lods) {
      L.ok = {}; L.img = {};
      L.src = Graph.assetUrl(this.cfg, L.src);   // cfg.assetsBase — один раз, при определении (кадр пишет готовый путь)
      const srcs = typeof L.src === 'string' ? { w: L.src, b: L.src } : L.src;
      for (const tone in srcs) {
        const im = new Image(); L.img[tone] = im; im.src = srcs[tone];
        const done = () => { L.ok[tone] = true; if (this.e && this.e.wakeUpDude) this.e.wakeUpDude(); };
        (im.decode ? im.decode() : Promise.reject()).then(done, () => { im.onload = done; if (im.complete && im.naturalWidth) done(); });
      }
    }
    if (A.parts.length > MAXP) throw new Error('[Intergentum] оверлей: у ассета «' + name + '» частей больше ' + MAXP);
    this.assets[i] = A;
    if (this.e && this.e.wakeUpDude) this.e.wakeUpDude();
    return i;
  };
  // ПРОСТОЙ АССЕТ (план §2). lods: [{ size: n | [w,h], src, cols, rows }]; curve/hull — в долях [0..1].
  Overlay.prototype.defineAsset = function (name, desc) {
    const lods = (desc.lods || []).map((L) => { const s = Array.isArray(L.size) ? L.size : [L.size, L.size]; return { w: s[0], h: s[1], src: L.src, cols: L.cols || 1, rows: L.rows || 1 }; });
    if (!lods.length) throw new Error('[Intergentum] оверлей: у ассета «' + name + '» нет уровней');
    lods.sort((a, b) => b.w - a.w);
    const W = lods[0].w, H = lods[0].h;
    const curve = desc.curve ? new Float32Array(desc.curve.length * 2) : null;
    if (curve) desc.curve.forEach((q, k) => { curve[2 * k] = q[0] * W; curve[2 * k + 1] = q[1] * H; });
    const hull = desc.hull ? new Float32Array(desc.hull.length * 2) : null;
    if (hull) desc.hull.forEach((q, k) => { hull[2 * k] = q[0]; hull[2 * k + 1] = q[1]; });
    const strokeTex = desc.strokeFrac != null ? desc.strokeFrac * W : desc.strokeTex;
    return this._finish(name, {
      size: [W, H], points: { A: [0, 0], B: [W, H] }, joints: [], chain: ['A', 'B'], lift: [],
      parts: [{ from: 'A', to: 'B', p0: [0, 0], p1: [W, H], rect: [0, 0, W, H], curve,
                lods: lods.map((L) => ({ lod: L.w, W: L.w, H: L.h, src: L.src, cols: L.cols, rows: L.rows })) }],
      frames: desc.frames, fps: desc.fps, loop: desc.loop, strokeTex, kMin: desc.kMin, kMax: desc.kMax, hitPx: desc.hitPx,
      bleedPx: desc.bleedPx, fadeStartK: desc.fadeStartK, fadeEndK: desc.fadeEndK, minLenPx: desc.minLenPx, insetK: desc.insetK, parallax: null,
      viewportFade: Array.isArray(desc.viewportFade) && desc.viewportFade[0] >= 0 && desc.viewportFade[1] > desc.viewportFade[0]
        ? desc.viewportFade.slice(0, 2) : null,
      pivot: desc.pivot || [0.5, 0.5], hull
    });
  };
  // СОСТАВНОЙ АССЕТ ИЗ НАРЕЗКИ (план §7: описание line-s.json, которое пишет инструмент резки).
  // opts: strokeTex, kMin, kMax, hitPx, bleedPx, fadeStartK, fadeEndK, parallax { f, maxShiftK, fsCap, axis }.
  Overlay.prototype.defineSliced = function (name, json, opts) {
    opts = opts || {};
    const S = json.size, pts = { A: [0, 0], B: [S, S] }, joints = [];
    (json.joints || []).forEach((j, k) => { const n = 'J' + (k + 1); pts[n] = [j.at[0], j.at[1]]; joints.push(n); });
    const names = ['A'].concat(joints, ['B']);
    // высота стыков для параллакса: из нарезки (арка по длине дуги) или по умолчанию — все 1
    const lift = (json.joints || []).map((j) => num(j.lift, 1));
    const parts = json.parts.map((p, k) => {
      const r = p.rect2048;
      const curve = new Float32Array(p.curve.length * 2);
      p.curve.forEach((q, i) => { curve[2 * i] = r[0] + q[0] * r[2]; curve[2 * i + 1] = r[1] + q[1] * r[3]; });
      return { from: names[k], to: names[k + 1], p0: pts[names[k]], p1: pts[names[k + 1]], rect: r, curve,
               lods: p.lods.map((L) => ({ lod: L.lod, W: L.size[0], H: L.size[1], src: L.src, cols: 1, rows: 1 })) };
    });
    // ФОН (решение автора 07.10.2026): субспрайт вне цепочки — растянут на всё A→B внешним параллелограммом, параллакс
    // не действует, тон и прозрачность свои (тень: чёрная в обеих темах, 20%). Режется не нужен — одна картинка.
    // Стоит первой частью: в DOM — под сегментами линии.
    if (json.backdrop) {
      const bd = json.backdrop;
      parts.unshift({ from: 'A', to: 'B', p0: pts.A, p1: pts.B, rect: [0, 0, S, S], curve: null, backdrop: true,
                      opacity: num(bd.opacity, 1), tone: bd.tone || null,
                      lods: bd.lods.map((L) => ({ lod: L.lod, W: L.size[0], H: L.size[1], src: L.src, cols: 1, rows: 1 })) });
    }
    const px = opts.parallax === null ? null : Object.assign({ f: 0.1, maxShiftK: 0.12, fsCap: 0.8, axis: 'perp' }, opts.parallax || {});
    return this._finish(name, {
      size: [S, S], points: pts, joints, chain: names, lift, parts, frames: 1, strokeTex: opts.strokeTex, kMin: opts.kMin, kMax: opts.kMax,
      hitPx: opts.hitPx, bleedPx: opts.bleedPx, fadeStartK: opts.fadeStartK, fadeEndK: opts.fadeEndK, minLenPx: opts.minLenPx, insetK: opts.insetK, parallax: joints.length ? px : null,
      pivot: [0.5, 0.5], hull: null
    });
  };
  Overlay.prototype.loadSliced = function (name, url, opts) {
    this._assetIndex(name);   // экземпляры могут ссылаться по имени до загрузки — невидимы, пока ассет не готов
    url = Graph.assetUrl(this.cfg, url);
    return fetch(url).then((r) => { if (!r.ok) throw new Error(url + ': ' + r.status); return r.json(); })
      .then((json) => this.defineSliced(name, json, opts))
      .catch((e) => { console.error('[Intergentum] оверлей: ассет «' + name + '» не загружен:', e); throw e; });
  };

  // ── ЭКЗЕМПЛЯРЫ ──
  // ЧАСЫ ОВЕРЛЕЯ — стенные (замер верификатора 08.10.2026): universe.timeSec на спящей сцене устаревает (такт раз в
  // ~0.5 с), команда ставила t0 по старому времени, после пробуждения такт прыгал вперёд — волна/затухание/импульс
  // теряли начало. Отметка команды и кадр читают одни и те же часы, актуальные в момент вызова.
  Overlay.prototype._now = function () { return performance.now() / 1000; };
  function bodyMatches(u, i, g, flags) {
    return (u.flags[i] & flags) === flags && (u.gen[i] | 0) === g;
  }
  Overlay.prototype._linkEndAlive = function (i, g = this.e.universe.gen[i] | 0) {
    return bodyMatches(this.e.universe, i, g, this._linkBodyFlags);
  };
  // ссылка на ноду: индекс тела (берётся текущее поколение) или id ноды контракта «i.gen»
  Overlay.prototype._ref = function (ref, out2, flags = Graph.Universe.F_ALIVE) {
    const u = this.e.universe;
    let i = -1, g = -1;
    if (typeof ref === 'number') { i = ref | 0; g = i >= 0 && i < u.count ? u.gen[i] | 0 : -1; }
    else if (typeof ref === 'string') { const p = ref.split('.'); i = +p[0] | 0; g = +p[1] | 0; }
    if (!(i >= 0 && i < u.count) || !bodyMatches(u, i, g, flags)) return false;
    out2[0] = i; out2[1] = g; return true;
  };
  Overlay.prototype._alloc = function () {
    let s;
    if (this.free.length) s = this.free.pop();
    else { s = this.hw++; if (s >= this.cap) this._grow(this.cap * 2); }
    this.slotGen[s] = ((this.slotGen[s] | 0) + 1) % 2048;
    if (this.liveN >= this.live.length) { const l = new Int32Array(this.live.length * 2); l.set(this.live); this.live = l; }
    this.liveAt[s] = this.liveN; this.live[this.liveN++] = s;
    this.flags[s] = F.ALIVE; this.lodI[s] = -1; this.frameI[s] = -1;
    this.prioOp[s] = NaN; this.prioM[s] = 1;
    this.op[s] = 1; this.opDur[s] = 0; this.life[s] = 0; this.animT0[s] = this._now(); this.fps[s] = NaN; this.loop[s] = 0;
    this.kMinI[s] = NaN; this.kMaxI[s] = NaN; this.minLenI[s] = NaN; this.farOn[s] = 0; this.farC[s] = 0; this.arrow[s] = 0; if (this._ltip) this._ltip.delete(s); this.heightMul[s] = 1; this.headA[s] = -1; this.headB[s] = -1;
    for (const T of TYPE_LIST) if (T.reset) T.reset(this, s);   // состояние прошлого жильца слота — стереть
    this.stats.экземпляров = this.liveN;
    return s;
  };
  Overlay.prototype._slot = function (h) {
    if (typeof h !== 'number' || !(h >= 0)) return -1;
    const s = h % GEN_MUL, g = Math.floor(h / GEN_MUL);
    return s < this.hw && (this.flags[s] & F.ALIVE) && this.slotGen[s] === g ? s : -1;
  };
  Overlay.prototype._handle = function (s) { return s + this.slotGen[s] * GEN_MUL; };
  Overlay.prototype._common = function (s, o) {
    this.asset[s] = this._assetIndex(o.asset);
    if (o.clickable) this.flags[s] |= F.CLICK;
    this.op[s] = num(o.opacity, 1);
    if (o.priorityOpacity !== undefined) this.prioOp[s] = num(o.priorityOpacity, NaN);
    if (o.data !== undefined) this.data.set(this._handle(s), o.data);
    if (this.e.wakeUpDude) this.e.wakeUpDude();
    return this._handle(s);
  };
  // ЛИНИЯ между двумя нодами (план §5/§6): концы — ближайшие точки контуров нод
  Overlay.prototype.addLink = function (o) {
    const ra = this._s2, rb = this._s2b;
    if (!this._ref(o.from, ra)) { console.warn('[Intergentum] оверлей.addLink: нет ноды from', o.from); return -1; }
    const ia = ra[0], ga = ra[1];
    if (!this._linkEndAlive(ia, ga)) return -1;
    // to: { at: [x, y] } — КОНЕЦ-ТОЧКА в мире (режим рисования стрелок: хвост за курсором); перецепить — setLinkTo
    // конец-точка — только объект { at } (у СТРОКИ id «i.gen» тоже есть .at — метод String.prototype.at: строка принималась
    // за точку, линия к ноде по id-строке становилась линией в мировой ноль; найдено 10.11.2026 на стенде Д-43)
    const toPt = o.to && typeof o.to === 'object' && o.to.at;
    if (!toPt && !this._ref(o.to, rb)) { console.warn('[Intergentum] оверлей.addLink: нет ноды to', o.to); return -1; }
    if (!toPt && !this._linkEndAlive(rb[0], rb[1])) return -1;
    const s = this._alloc();
    this.kind[s] = KIND.LINK;
    this.bA[s] = ia; this.gA[s] = ga;
    if (toPt) { this.bB[s] = -1; this.gB[s] = 0; this.wx[s] = +toPt[0]; this.wy[s] = +toPt[1]; } else { this.bB[s] = rb[0]; this.gB[s] = rb[1]; }
    this._setThick(s, o);
    this.kMinI[s] = num(o.kMin, NaN); this.kMaxI[s] = num(o.kMax, NaN); this.minLenI[s] = num(o.minLenPx, NaN);
    this._setLinkTip(s, o.tooltip);
    // стрелки (07.10.2026): arrow: 'none' | 'start' | 'end' | 'both' → биты 1 (у from) и 2 (у to)
    this._setHeads(s, o.head, o.arrow);
    this.heightMul[s] = Math.max(0, num(o.heightMul, 1));   // коэффициент высоты арки (3D-пунктир), по умолчанию 1
    return this._common(s, o);
  };
  // ПЕРЕЦЕПИТЬ КОНЕЦ ЛИНИИ: to — нода (индекс | «i.gen») или { at: [x, y] } (мировая точка). → true | false
  Overlay.prototype.setLinkTo = function (h, to) {
    const s = this._slot(h); if (s < 0 || this.kind[s] !== KIND.LINK) return false;
    if (to && typeof to === 'object' && to.at) { this.bB[s] = -1; this.gB[s] = 0; this.wx[s] = +to.at[0]; this.wy[s] = +to.at[1]; }
    else { const rb = this._s2b; if (!this._ref(to, rb, this._linkBodyFlags)) return false; if (this.bB[s] !== rb[0]) this.farOn[s] = 0; this.bB[s] = rb[0]; this.gB[s] = rb[1]; }
    if (this.e.wakeUpDude) this.e.wakeUpDude();
    return true;
  };
  // ЛИНИИ МЕЖДУ ДВУМЯ ТЕЛАМИ (в обе стороны): [{ h, from, to, arrow: 'none'|'start'|'end'|'both', asset }] — для хозяина
  // (режим рисования: дубли и встречные стрелки). from/to — индексы тел; except — хэндл, который не включать
  const ARW = ['none', 'start', 'end', 'both'];
  // ТОЧКА НА ЛИНИИ В ЭКРАННЫХ КООРДИНАТАХ (Д-18): та, что нарисована в последнем кадре (с высотой и параллаксом).
  // t ∈ [0, 1]: 0 — начало (from), 1 — конец (to), 0.5 — вершина дуги. → { x, y } в px холста | null (не нарисована,
  // тип не умеет). Тип отвечает крючком pointAt(ov, s, A, t). Аллоцирует объект — звать раз в кадр, не в горячем цикле.
  Overlay.prototype.screenPointOf = function (h, t) {
    const s = this._slot(h); if (s < 0 || !(this.flags[s] & F.VIS)) return null;
    const A = this.assets[this.asset[s]], T = A && A.ready ? TYPES[A.type] : null;
    t = +t; t = t === t ? (t < 0 ? 0 : (t > 1 ? 1 : t)) : 0.5;
    return T && T.pointAt ? T.pointAt(this, s, A, t) : null;
  };
  // Д-37 · ГЕОМЕТРИЯ ЛИНИИ И МАСШТАБ ПОД РАЗМЫТИЕ — по последнему нарисованному кадру (линии не было в кадре — null).
  // Тип отвечает крючками geom / scaleForBlur (сейчас — пунктирный 3D-стиль). Аллоцируют — звать при выборе сцены, не в кадре.
  Overlay.prototype.lineGeom = function (h) {
    const s = this._slot(h); if (s < 0 || this.kind[s] !== KIND.LINK || !(this.flags[s] & F.VIS)) return null;
    const A = this.assets[this.asset[s]], T = A && A.ready ? TYPES[A.type] : null;
    return T && T.geom ? T.geom(this, s, A) : null;
  };
  Overlay.prototype.scaleForBlur = function (h, b) {
    const s = this._slot(h); if (s < 0 || this.kind[s] !== KIND.LINK || !(this.flags[s] & F.VIS)) return null;
    const A = this.assets[this.asset[s]], T = A && A.ready ? TYPES[A.type] : null;
    const k = T && T.scaleForBlur ? T.scaleForBlur(this, s, A, +b) : null;
    if (!(k > 0)) return null;
    const C = this.e.cfg; return Math.max(C.zoomMin, Math.min(C.zoomMax, k));
  };
  // НАКОНЕЧНИКИ (Д-16): head = { start, end } — имя наконечника ('arrow' — стрелка стиля, своё — defineHead) или null;
  // без head — прежнее arrow: 'none'|'start'|'end'|'both' (стрелка стиля). Лента arrow — биты концов с наконечником.
  Overlay.prototype._headIdx = function (name) {
    if (name == null || name === false || name === 'none') return -1;
    if (name === 'arrow' || name === true) return 0;
    const M = this._headByName || (this._headByName = new Map());
    let k = M.get(name); if (k == null) { if (!this._heads) this._heads = [null]; k = this._heads.length; this._heads.push(null); M.set(name, k); }
    return k;
  };
  Overlay.prototype._headName = function (k) { if (k < 0) return null; if (k === 0) return 'arrow'; for (const [n, i] of this._headByName) if (i === k) return n; return null; };
  Overlay.prototype._setHeads = function (s, head, arrow) {
    if (head && typeof head === 'object') {
      if ('start' in head) this.headA[s] = this._headIdx(head.start);
      if ('end' in head) this.headB[s] = this._headIdx(head.end);
    } else if (arrow != null) {
      const b = arrow === 'both' ? 3 : arrow === 'end' ? 2 : arrow === 'start' ? 1 : 0;
      this.headA[s] = b & 1 ? 0 : -1; this.headB[s] = b & 2 ? 0 : -1;
    }
    this.arrow[s] = (this.headA[s] >= 0 ? 1 : 0) | (this.headB[s] >= 0 ? 2 : 0);
  };
  Overlay.prototype.linksBetween = function (a, b, except) {
    const out = [];
    for (let n = 0; n < this.liveN; n++) {
      const s = this.live[n]; if (this.kind[s] !== KIND.LINK) continue;
      const f = this.bA[s], t = this.bB[s];
      if (!((f === a && t === b) || (f === b && t === a))) continue;
      const h = this._handle(s); if (h === except) continue;
      const A = this.assets[this.asset[s]];
      out.push({ h, from: f, to: t, arrow: ARW[this.arrow[s] & 3], head: { start: this._headName(this.headA[s]), end: this._headName(this.headB[s]) }, asset: A ? A.name : null, heightMul: this.heightMul[s] });
    }
    return out;
  };
  // масштаб вложенности конца B: у конца-точки — как у A (линия в мире ноды-источника)
  Overlay.prototype._wsB = function (u, s) { return Graph.math.getWorldScale(u, this.bB[s] >= 0 ? this.bB[s] : this.bA[s]); };
  // ОБЪЕКТ (план §10.1): привязка к точке ноды (доли её прямоугольника) или к мировой точке; worldK 0 — экранные px, 1 — мировые
  Overlay.prototype.addSprite = function (o) {
    const r = this._s2;
    const s = this._alloc();
    this.kind[s] = KIND.OBJ;
    if (o.node != null && this._ref(o.node, r)) { this.bA[s] = r[0]; this.gA[s] = r[1]; }
    else { this.bA[s] = -1; const at = o.at || [0, 0]; this.wx[s] = at[0]; this.wy[s] = at[1]; }
    this.bB[s] = -1;
    const an = o.anchor || [0.5, 0.5], off = o.offsetPx || [0, 0], sz = o.size || [32, 32];
    this.ancU[s] = an[0]; this.ancV[s] = an[1]; this.offX[s] = off[0]; this.offY[s] = off[1];
    this.szW[s] = sz[0]; this.szH[s] = sz[1];
    if (this.bA[s] >= 0 && o.sizeUnit === 'nodeWidth') this.flags[s] |= F.NODE_WIDTH;
    this.worldK[s] = Math.max(0, Math.min(1, num(o.worldK, 0)));
    return this._common(s, o);
  };
  // ИМПУЛЬС: линия с анимацией кадров, огибающая прозрачности 0 → 1 → 0, по окончании удаляется сама
  // ТОЛЩИНА ЛИНИИ (решение автора 07.10.2026): по умолчанию — как у рёбер графа: мировая толщина (cfg.edgeThick) × зум ×
  // масштаб вложенности, потолок cfg.edgeMaxPx. Явная экранная толщина — thickPx (постоянная на любом зуме).
  Overlay.prototype._setThick = function (s, o) {
    if (o.thickPx != null) { this.thick[s] = num(o.thickPx, 2); this.thickScr[s] = 1; }
    else { this.thick[s] = num(o.thickWorld, num(this.cfg.edgeThick, 2)); this.thickScr[s] = 0; }
  };
  Overlay.prototype.pulse = function (o) {
    const h = this.addLink(o), s = this._slot(h);
    if (s < 0) return -1;
    this.life[s] = num(o.durMs, 600) / 1000; this.flags[s] |= F.PULSE; this.animT0[s] = this._now();
    return h;
  };
  Overlay.prototype.fade = function (h, to, ms) {
    const s = this._slot(h); if (s < 0) return false;
    this.opFrom[s] = this.op[s]; this.opTo[s] = num(to, 1); this.opT0[s] = this._now(); this.opDur[s] = Math.max(0, num(ms, 0)) / 1000;
    if (!(this.opDur[s] > 0)) { this.op[s] = this.opTo[s]; this.opDur[s] = 0; }
    if (this.e.wakeUpDude) this.e.wakeUpDude();
    return true;
  };
  Overlay.prototype.play = function (h, o) {
    const s = this._slot(h); if (s < 0) return false;
    o = o || {};
    this.animT0[s] = this._now(); this.fps[s] = num(o.fps, NaN); this.loop[s] = o.loop ? 1 : 0;
    if (this.e.wakeUpDude) this.e.wakeUpDude();
    return true;
  };
  Overlay.prototype.set = function (h, o) {
    const s = this._slot(h); if (s < 0) return false;
    if (o.opacity != null) { this.op[s] = num(o.opacity, 1); this.opDur[s] = 0; }
    if (o.priorityOpacity !== undefined) this.prioOp[s] = num(o.priorityOpacity, NaN);
    if (o.thickPx != null || o.thickWorld != null) this._setThick(s, o);
    if (o.clickable != null) { if (o.clickable) this.flags[s] |= F.CLICK; else this.flags[s] &= ~F.CLICK; }
    if (o.kMin !== undefined) this.kMinI[s] = num(o.kMin, NaN);
    if (o.kMax !== undefined) this.kMaxI[s] = num(o.kMax, NaN);
    if (o.minLenPx !== undefined) { this.minLenI[s] = num(o.minLenPx, NaN); this.farC[s] = 0; }
    if (o.thick !== undefined || o.thickPx !== undefined || o.thickWorld !== undefined) this.farC[s] = 0;
    if (o.tooltip !== undefined && this.kind[s] === KIND.LINK) this._setLinkTip(s, o.tooltip);
    if (o.heightMul != null) this.heightMul[s] = Math.max(0, num(o.heightMul, 1));
    if ((o.arrow != null || o.head != null) && this.kind[s] === KIND.LINK) this._setHeads(s, o.head, o.arrow);
    if (o.data !== undefined) this.data.set(h, o.data);
    if (this.e.wakeUpDude) this.e.wakeUpDude();
    return true;
  };
  Overlay.prototype.remove = function (h, o) {
    const s = this._slot(h); if (s < 0) return false;
    const ms = o && o.fadeMs > 0 ? o.fadeMs : 0;
    if (ms > 0) { this.fade(h, 0, ms); this.flags[s] |= F.REMOVE_FADED; return true; }
    this._free(s); return true;
  };
  Overlay.prototype.isLive = function (h) { return this._slot(h) >= 0; };
  Overlay.prototype.getData = function (h) { return this._slot(h) >= 0 ? this.data.get(h) : undefined; };
  Overlay.prototype._free = function (s) {
    const h = this._handle(s);
    this.data.delete(h);
    this._releaseTypes(s);
    this.flags[s] = 0;
    const at = this.liveAt[s], last = this.live[--this.liveN];
    this.live[at] = last; this.liveAt[last] = at;
    this.free.push(s);
    this.stats.экземпляров = this.liveN;
    for (const [key, q] of this._hovers) if (q.h === h) this.hover(null, null, key);
  };
  Overlay.prototype.clear = function () {
    for (let k = this.liveN - 1; k >= 0; k--) this._free(this.live[k]);
  };
  Overlay.prototype.animating = function () { return this._anim; };
  // непрозрачность фона (тени) у всех ассетов: чтение — первого найденного, запись — всем (ручка HUD)
  // (08.10.2026, баг: ручка писала shadow.opacity, а кадр после разделения тем читает opacityLight/opacityDark — ручка
  // ничего не меняла) ручка правит непрозрачность тени ТЕКУЩЕЙ темы; смена темы — ручка показывает значение той темы
  Overlay.prototype._dark = function () { return !(this.e.dom && this.e.dom.theme === 'light'); };
  Overlay.prototype.getBackdropOpacity = function () {
    for (const A of this.assets) if (A && A.ready) { const T = TYPES[A.type]; const v = T && T.getBackdrop ? T.getBackdrop(this, A) : null; if (v != null) return v; }
    return null;
  };
  // ручки штриховых стилей для HUD: key — 'heightK' | 'blurM' | 'shadowFrame' | 'dashLen' | 'gapLen'
  // dashLen / gapLen (запрос автора 08.10.2026) — длина штриха и зазора в мировых единицах «своего мира» линии; хранятся
  // как период pxPerDash = штрих + зазор и отношение dashGap = штрих / зазор; полоса гистерезиса числа штрихов
  // [perMin, perMax] едет пропорционально периоду.
  // ручки стилей для HUD: отвечает первый готовый ассет, чей тип знает ключ; запись — всем ассетам, чей тип её принимает
  Overlay.prototype.getDashParam = function (key) {
    for (const A of this.assets) if (A && A.ready) { const T = TYPES[A.type]; if (T && T.getParam) return T.getParam(this, A, key); }
    return null;
  };
  Overlay.prototype.setDashParam = function (key, x) {
    for (const A of this.assets) if (A && A.ready) { const T = TYPES[A.type]; if (T && T.setParam) T.setParam(this, A, key, x); }
    if (this.e.wakeUpDude) this.e.wakeUpDude();
  };
  Overlay.prototype.setBackdropOpacity = function (x) {
    x = Math.max(0, Math.min(1, num(x, 1)));
    for (const A of this.assets) if (A && A.ready) { const T = TYPES[A.type]; if (T && T.setBackdrop) T.setBackdrop(this, A, x); }
    if (this.e.wakeUpDude) this.e.wakeUpDude();
  };

  // ── DOM ──
  Overlay.prototype.attach = function (layer) {
    this.layer = layer;
    this.layers = {};
    for (const n of LAYERS) {
      const d = document.createElement('div');
      d.style.cssText = 'position:absolute;inset:0;pointer-events:none;';
      d.setAttribute('data-ov-layer', n);
      layer.appendChild(d); this.layers[n] = d;
    }
    for (const T of TYPE_LIST) if (T.attach) T.attach(this);
  };
  Overlay.prototype.detach = function () {
    this.clear();
    for (const T of TYPE_LIST) if (T.detach) T.detach(this);
    if (this.layers) for (const n of LAYERS) { const d = this.layers[n]; if (d.parentNode) d.parentNode.removeChild(d); }
    this.layers = null; this.layer = null;
  };
  Overlay.prototype._releaseTypes = function (s) { for (const T of TYPE_LIST) if (T.release) T.release(this, s); };
  Overlay.prototype._acquireView = function (s, nParts) {
    let v = this.views[s];
    if (!v) {
      v = this._viewPool.pop();
      if (!v) {
        const w = document.createElement('div');
        w.style.cssText = 'position:absolute;left:0;top:0;width:0;height:0;pointer-events:none;';
        v = { w, parts: [] };
      }
      if (v.w.parentNode !== this.layers.sprite) this.layers.sprite.appendChild(v.w);
      v.w.style.display = '';
      v.op = ''; v.slot = s;
      this.views[s] = v;
    }
    while (v.parts.length < nParts) {
      const p = document.createElement('div');
      p.style.cssText = 'position:absolute;left:0;top:0;transform-origin:0 0;background-repeat:no-repeat;pointer-events:none;';
      v.w.appendChild(p);
      v.parts.push({ el: p, tr: '', bg: '', sz: '', bp: '', op: '', hidden: false });
    }
    for (let k = 0; k < v.parts.length; k++) {
      const P = v.parts[k], want = k < nParts;
      if (want === P.hidden) { P.el.style.display = want ? '' : 'none'; P.hidden = !want; }
    }
    return v;
  };
  Overlay.prototype._releaseView = function (s) {
    const v = this.views[s]; if (!v) return;
    v.w.style.display = 'none';
    this.views[s] = null;
    this._viewPool.push(v);
  };

  // ── КАДР (план §4): зовёт DomBackend.writeFrame после _bodies ──
  function smooth(t) { return t <= 0 ? 0 : (t >= 1 ? 1 : t * t * (3 - 2 * t)); }
  Overlay.prototype.frame = function (u, cam, dom) {
    if (!this.layer) return;
    const now = this._now();
    const tone = dom.theme === 'light' ? 'b' : 'w';
    const ctx = this._ctx;
    ctx.u = u; ctx.cam = cam; ctx.dom = dom; ctx.tone = tone; ctx.now = now; ctx.anim = false; ctx.writes = 0;
    let anim = false, vis = 0;
    this._coverCollect(u, cam, dom);
    const pr = this._prioCollect(u, cam, dom);
    this._budgetBegin();
    for (const T of TYPE_LIST) if (T.prepare) T.prepare(this, ctx);
    for (const T of TYPE_LIST) if (T.begin) T.begin(this, ctx);
    // Д-43: пометки рёбрам обновляются при обходе допущенных линий, до отрисовки родословной.
    const lineage = this.cfg.lineageHeads && this._lineageBegin;
    if (lineage) this._lineageBegin(u, dom);
    else if (this._lgWasOn && this._lineageOff) this._lineageOff(dom);
    const lineageVisible = lineage && !(this.cfg.edgeThick * cam.scale < this.cfg.edgeMinThick);
    const liveActivityLinks = (this._linkBodyFlags & Graph.Universe.F_ACT_LIVE) !== 0;
    for (let n = this.liveN - 1; n >= 0; n--) {
      const s = this.live[n];
      if (liveActivityLinks && this.kind[s] === KIND.LINK) {
        const a = this.bA[s], b = this.bB[s];
        if (!this._linkEndAlive(a, this.gA[s]) || (b >= 0 && !this._linkEndAlive(b, this.gB[s]))) {
          this._free(s);
          continue;
        }
      }
      const A = this.assets[this.asset[s]];
      if (lineage) {
        this.lgN[s] = 0;
        if (lineageVisible && this.kind[s] === KIND.LINK && this.arrow[s] && A?.ready && A.type === 'dash') {
          this._lineageLink(s, A, u, dom);
        }
      }
      // 1. прозрачность экземпляра: твин, огибающая импульса
      let op = this.op[s];
      if (this.opDur[s] > 0) {
        const t = (now - this.opT0[s]) / this.opDur[s];
        if (t >= 1) { op = this.op[s] = this.opTo[s]; this.opDur[s] = 0; if ((this.flags[s] & F.REMOVE_FADED) && op <= 0) { this._free(s); continue; } }
        else { op = this.op[s] = this.opFrom[s] + (this.opTo[s] - this.opFrom[s]) * smooth(t); anim = true; }
      }
      if (this.flags[s] & F.PULSE) {
        const t = (now - this.animT0[s]) / this.life[s];
        if (t >= 1) { this._free(s); continue; }
        op *= t < 0.5 ? 2 * t : 2 - 2 * t; anim = true;
      }
      if (!A || !A.ready || !(op > 0.002)) { this._hide(s); continue; }
      const T = TYPES[A.type];
      if (!T) { this._hide(s); continue; }
      // 2. кадр типа: геометрия, отсев, запись
      // ctx.prioM — множитель «над приоритетной»: он только ПРОСВЕЧИВАЕТ, на кликабельность не влияет (решение автора
      // 09.10.2026: притушенная линия кликается как обычная) — типы считают порог клика по op / ctx.prioM
      ctx.prioM = this.prioM[s];
      const ok = T.frame(this, s, A, ctx, op * ctx.prioM);
      if (ok === -1) {   // тело умерло: GUI решает; без обработчика — удалить
        if (!(this.flags[s] & F.ORPHAN)) {
          this.flags[s] |= F.ORPHAN; this.stats.сирот++;
          const h = this._handle(s);
          if (this.e.onOverlayOrphan) { try { this.e.onOverlayOrphan(h); } catch (e) { console.error('[Intergentum] onOverlayOrphan:', e); } }
          else { this._free(s); continue; }
        }
        this._hide(s); continue;
      }
      if (!ok) { this._hide(s); continue; }
      this.flags[s] |= F.VIS; vis++;
    }
    for (const T of TYPE_LIST) if (T.end) T.end(this, ctx);
    if (this._prioStep(pr, now)) anim = true;
    this._budgetEnd();
    if (this._lgPulses && this._lgPulses.length) anim = true;   // Д-43: блик бежит по родословной
    this._anim = anim || ctx.anim;
    // НАВЕДЕНИЕ БЕЗ ДВИЖЕНИЯ КУРСОРА (жалоба автора 09.10.2026): экземпляр под курсором скрылся/уехал (перелёт камеры,
    // гашение, смерть цели), а pointermove не было — «уход курсора» сам не случится. Пока что-то наведено, кадр
    // переспрашивает попадание в последней точке курсора и сообщает смену.
    if (this._hovers.size) {
      for (const [key, p] of [...this._hovers]) this.hover(this.hitTest(p.sx, p.sy, true, p.owner), p, key);
    }
    ctx.writes += this._animTypes(now);
    this.stats.видно = vis; this.stats.записей = ctx.writes;
  };
  // АНИМАЦИИ БЕЗ ДВИЖКА (решение автора 09.10.2026): кадр экрана → типы с anim сами решают, что сменилось к этому моменту.
  // Движок не будится; кадр оверлея (геометрия) — только когда тикает движок.
  Overlay.prototype._animTypes = function (now) { let w = 0; for (const T of TYPE_LIST) if (T.anim) w += T.anim(this, now) | 0; return w; };
  Overlay.prototype.animTick = function () { if (this.layer) this._animTypes(this._now()); };
  // хочет ли слой кадров экрана мимо движка (внешний таймер не должен засыпать): крючок типа busy(ov) → true
  Overlay.prototype.animBusy = function () { if (!this.layer) return false; for (const T of TYPE_LIST) if (T.busy && T.busy(this)) return true; return false; };
  // ТИП 'sprite' — линия-спрайт (простой/составной ассет) и объект: геометрия → уровень и гашение → кадр → отсев → запись
  const SG = { mag: 0, nodeOp: 1, r: [0, 0, 0, 0] };   // скрэтч кадра спрайта: растяжение, прозрачность нод, прямоугольник
  Overlay.prototype._spriteFrame = function (s, A, ctx, op) {
    const cam = ctx.cam, tone = ctx.tone, now = ctx.now, vw = cam.vw, vh = cam.vh;
    const ok = this.kind[s] === KIND.LINK ? this._linkGeom(s, A, ctx) : this._objGeom(s, A, ctx);
    if (ok !== 1) return ok;
    // уровень текстуры и гашение при перерастяжении — по максимальному уровню ассета (решение автора)
    const mag = SG.mag;                          // экранных px на текстель полного пространства
    const need = mag * A.size[0];                // сторона уровня, при которой растяжение 1:1
    const rel = need / A.maxLod;                 // растяжение относительно максимального уровня
    if (rel > A.fadeStartK) op *= 1 - smooth((rel - A.fadeStartK) / Math.max(1e-6, A.fadeEndK - A.fadeStartK));
    op *= SG.nodeOp;
    const bb = this.aabb, o4 = s * 4, m = A.bleedPx;
    if (A.viewportFade && this.kind[s] === KIND.OBJ && this.bA[s] >= 0) {
      const area = this.e._view();
      const size = Math.max((bb[o4 + 2] - bb[o4]) / Math.max(1, area.w),
        (bb[o4 + 3] - bb[o4 + 1]) / Math.max(1, area.h));
      const [start, end] = A.viewportFade;
      op *= 1 - smooth(Math.min(1, Math.max(0, (size - start) / (end - start))));
    }
    if (!(op > 0.002)) return 0;
    const li = this._pickLod(A, this.lodI[s], need, tone);
    this.lodI[s] = li;
    if (li < 0) return 0;   // ни один уровень ещё не декодирован
    // кадр анимации
    let fi = 0;
    if (A.frames > 1) {
      const fps = this.fps[s] === this.fps[s] ? this.fps[s] : A.fps;
      const life = this.life[s];
      let f = (this.flags[s] & F.PULSE) && life > 0 ? Math.floor(((now - this.animT0[s]) / life) * A.frames) : Math.floor((now - this.animT0[s]) * fps);
      if (this.loop[s] || A.loop) { f %= A.frames; ctx.anim = true; } else { if (f < A.frames - 1) ctx.anim = true; f = f < 0 ? 0 : (f > A.frames - 1 ? A.frames - 1 : f); }
      fi = f;
    }
    this.frameI[s] = fi; this.opOut[s] = op;
    // отсев по экрану (AABB + запас), для огромных — точнее, по средней линии
    if (bb[o4] > vw + m || bb[o4 + 1] > vh + m || bb[o4 + 2] < -m || bb[o4 + 3] < -m) return 0;
    if (this.kind[s] === KIND.LINK && (bb[o4 + 2] - bb[o4]) * (bb[o4 + 3] - bb[o4 + 1]) > 9 * vw * vh && !this._curveOnScreen(s, A, -m, -m, vw + m, vh + m)) return 0;
    // запись в DOM только при изменении
    ctx.writes += this._write(s, A, li, fi, op, tone);
    return 1;
  };
  Overlay.prototype._hide = function (s) { this.flags[s] &= ~F.VIS; this._releaseTypes(s); };
  Overlay.prototype._lodReady = function (A, i, tone) {
    for (const p of A.parts) { const L = p.lods[i]; if (!L || !L.ok[p.tone || tone]) return false; }
    return true;
  };
  // уровень: наименьший без растяжения, с гистерезисом; неготовый не берётся — остаётся прежний или ближайший готовый
  Overlay.prototype._pickLod = function (A, cur, need, tone) {
    const L = A.lodList;
    let want = L.length - 1;
    if (cur >= 0 && cur < L.length && L[cur] >= need * 0.87 && (L[cur] < need * 2.3 || cur === 0)) want = cur;   // гистерезис
    else for (let i = 0; i < L.length; i++) if (L[i] >= need) { want = i; break; }
    if (this._lodReady(A, want, tone)) return want;
    if (cur >= 0 && cur < L.length && this._lodReady(A, cur, tone)) return cur;
    for (let d = 1; d < L.length; d++) {
      if (want + d < L.length && this._lodReady(A, want + d, tone)) return want + d;
      if (want - d >= 0 && this._lodReady(A, want - d, tone)) return want - d;
    }
    return -1;
  };
  // мировой прямоугольник тела → экранный; false — тело мертво или сменило жильца
  Overlay.prototype._bodyScreenRect = function (u, cam, dom, i, g, out4) {
    if (!(i >= 0) || !(u.flags[i] & 1) || (u.gen[i] | 0) !== g) return false;
    if (!dom.bodyWorldRect(u, i, out4)) return false;
    out4[0] = (out4[0] - cam.x) * cam.scale; out4[1] = (out4[1] - cam.y) * cam.scale;
    out4[2] = (out4[2] - cam.x) * cam.scale; out4[3] = (out4[3] - cam.y) * cam.scale;
    return true;
  };
  Overlay.prototype._culledBySize = function (u, i, r) {
    if (u.cls[i] === Graph.Universe.CLS.ROOM) return false;
    const C = this.cfg, sw = r[2] - r[0];
    return u.get_fact_morph(i) < C.beadViewUntil ? sw < (+C.beadCullPx || 0) : sw < (+C.lodCullPx || 0);
  };
  Overlay.prototype._bodyOp = function (u, i) { return u.cls[i] === Graph.Universe.CLS.ROOM ? 1 : u.get_fact_opacity(i); };
  // ЛИНИЯ: точки → внешний параллелограмм → стыки + параллакс → матрицы частей. 1 — ок, 0 — не рисовать, −1 — сирота.
  // КОНЦЫ ЛИНИИ (общие для линий-спрайтов и штриховых): ближайшие точки контуров нод со скруглениями, заглублением,
  // минимальной длиной и гистерезисом → this._E: cp — точки концов, ra/rb и qa/qb — прямоугольники и радиусы (экранные,
  // после заглубления), nodeOp — прозрачность нод. Возвращает экранную толщину T > 0; 0 — не рисовать; −1 — сирота.
  Overlay.prototype._ends = function (s, A, ctx) {
    const u = ctx.u, cam = ctx.cam, dom = ctx.dom;
    const G = Graph.OverlayGeom, E = this._E, ra = E.ra, rb = E.rb, cp = E.cp;
    const ptB = this.bB[s] < 0;   // конец B — мировая точка (вырожденный прямоугольник, без скруглений и отсева по размеру)
    if (!this._bodyScreenRect(u, cam, dom, this.bA[s], this.gA[s], ra)) return -1;
    if (ptB) { rb[0] = rb[2] = (this.wx[s] - cam.x) * cam.scale; rb[1] = rb[3] = (this.wy[s] - cam.y) * cam.scale; }
    else if (!this._bodyScreenRect(u, cam, dom, this.bB[s], this.gB[s], rb)) return -1;
    // СКРЫТАЯ НОДА — НЕТ ЛИНИИ (решение автора 08.10.2026): хотя бы один конец скрыт по размеру (те же пороги, что у
    // рендера: узелок уже beadCullPx, плашка уже lodCullPx) — линия не рисуется. За кадром — не «скрыта»: линия к ноде
    // за краем экрана остаётся.
    if (this._culledBySize(u, this.bA[s], ra) || (!ptB && this._culledBySize(u, this.bB[s], rb))) return 0;
    // КЛЮЧ КЭША КОНЦОВ (12.10.2026): мировые коробки обеих нод — до заглубления; сдвиг ≥ 1 px в масштабе своей комнаты
    // (мировой масштаб тела) — пересчитать. Пан и зум ключ не меняют: выбор пары концов от камеры не зависит.
    const wsA = Graph.math.getWorldScale(u, this.bA[s]), wsB = ptB ? 1 : Graph.math.getWorldScale(u, this.bB[s]);
    const kk = this._kk || (this._kk = new Float64Array(10)), ik = 1 / cam.scale;
    kk[0] = ra[0] * ik + cam.x; kk[1] = ra[1] * ik + cam.y; kk[2] = ra[2] * ik + cam.x; kk[3] = ra[3] * ik + cam.y;
    kk[4] = rb[0] * ik + cam.x; kk[5] = rb[1] * ik + cam.y; kk[6] = rb[2] * ik + cam.x; kk[7] = rb[3] * ik + cam.y;
    // толщина T (экранные px) — первой: от неё зависит заглубление концов
    // КОНЦЫ НЕ ЗАВИСЯТ ОТ КАМЕРЫ (жалоба автора 07.10.2026: при зуме/пане точки крепления перескакивали). Всё, что решает,
    // ГДЕ конец, — в мировых единицах (× scale · w меньшей ноды): заглубление и минимальная длина. Прежде minLenPx был
    // экранным — на зуме режим «дальние точки» включался/выключался и концы прыгали; заглубление шло от толщины с
    // экранным капом edgeMaxPx — концы ползли. Двигать концы может только движение нод (и смена их нарисованной формы).
    const wMin = Math.min(wsA, this._wsB(u, s));
    const k2s = cam.scale * wMin;   // мировые единицы уровня меньшей ноды → экранные px
    let T = this.thick[s], Tw = T;
    if (!this.thickScr[s]) {
      T = T * k2s; Tw = T;
      const cap = num(this.cfg.edgeMaxPx, Infinity); if (T > cap) T = cap;
    }
    // СКРУГЛЁННЫЕ УГЛЫ (запрос автора) — радиусы того, что нарисовано, в экранных px; нет скругления — нули.
    // ЗАГЛУБЛЕНИЕ (решение автора): контур сжимается внутрь на insetK·T, радиусы — на столько же; линия чуть заходит на ноду.
    // РАННЯЯ ОТСЕЧКА (12.10.2026): проекция линии только уводит точки от центра экрана (m ≥ 1) — точка за краем остаётся
    // за ним; обе коробки целиком за одним краем с запасом типа (ctx.cullPad: наибольшая полуширина спрайта при m = 1) —
    // линии на экране нет ни в каком виде. Дальше — без скруглений, ближайших точек и выборки концов.
    if (ctx.cullPad) {
      // толщина и масштаб — у КРУПНОГО конца (у него штрихи и полоса толще)
      const wMax = Math.max(wsA, wsB), pad = ctx.cullPad(this, s, A, T * wMax / wMin, cam.scale * wMax), vw = cam.vw, vh = cam.vh;
      if ((ra[2] < -pad && rb[2] < -pad) || (ra[0] > vw + pad && rb[0] > vw + pad) || (ra[3] < -pad && rb[3] < -pad) || (ra[1] > vh + pad && rb[1] > vh + pad)) return 0;
    }
    const qa = E.qa, qb = E.qb;
    if (dom.bodyCornerRadii(u, this.bA[s], qa)) { kk[8] = qa[0] + qa[1] + qa[2] + qa[3]; for (let q = 0; q < 4; q++) qa[q] *= cam.scale; } else { qa[0] = qa[1] = qa[2] = qa[3] = 0; kk[8] = 0; }
    if (!ptB && dom.bodyCornerRadii(u, this.bB[s], qb)) { kk[9] = qb[0] + qb[1] + qb[2] + qb[3]; for (let q = 0; q < 4; q++) qb[q] *= cam.scale; } else { qb[0] = qb[1] = qb[2] = qb[3] = 0; kk[9] = 0; }
    const ins = A.insetK * Tw;
    G.insetRoundRect(ra, qa, ins); if (!ptB) G.insetRoundRect(rb, qb, ins);
    G.closestRectPoints(ra[0], ra[1], ra[2], ra[3], rb[0], rb[1], rb[2], rb[3], cp);
    {   // точка в зоне скругления → на дугу угла, в направлении на противоположный конец (по нескруглённой паре)
      const ax = cp[0], ay = cp[1], bx = cp[2], by = cp[3];
      G.roundCorner(ra, qa, 1, ax, ay, bx, by, cp, 0);
      G.roundCorner(rb, qb, 1, bx, by, ax, ay, cp, 2);
    }
    // МИНИМАЛЬНАЯ ДЛИНА (решение автора): ближе minLenPx — подобрать другие точки кромок, не ближе minLenPx
    // ГИСТЕРЕЗИС (жалоба автора: линия металась между двумя парами): режим включается при d < minL, выключается при
    // d > 1.25·minL; внутри режима выбор тянется к прошлой паре — она хранится в долях прямоугольников нод (камера и
    // движение нод её не портят).
    const minL = (this.minLenI[s] === this.minLenI[s] ? this.minLenI[s] : A.minLenPx) * k2s;   // minLenPx — мировые единицы
    // кэш: ключ совпал (каждая величина — в пределах 1 px своей комнаты) — прошлый выбор, без выборки 48×48
    let hitC = false;
    if (minL > 0 && !ptB && this.farC[s]) {
      const K = this.farK, o = s * 10; hitC = true;
      for (let q = 0; q < 10 && hitC; q++) { const tol = q < 4 || q === 8 ? wsA : wsB; if (Math.abs(K[o + q] - kk[q]) >= tol) hitC = false; }
      if (hitC && this.farOn[s]) {
        const fa = this.farA, fb = this.farB, o2 = s * 2;
        cp[0] = ra[0] + fa[o2] * (ra[2] - ra[0]); cp[1] = ra[1] + fa[o2 + 1] * (ra[3] - ra[1]);
        cp[2] = rb[0] + fb[o2] * (rb[2] - rb[0]); cp[3] = rb[1] + fb[o2 + 1] * (rb[3] - rb[1]);
      }
    }
    if (minL > 0 && !ptB && !hitC) {
      { const K = this.farK, o = s * 10; for (let q = 0; q < 10; q++) K[o + q] = kk[q]; this.farC[s] = 1; }
      const d0 = Math.hypot(cp[2] - cp[0], cp[3] - cp[1]);
      if (this.farOn[s] ? d0 < minL * 1.25 : d0 < minL) {
        const fa = this.farA, fb = this.farB, o2 = s * 2, pv = E.pv;
        let prev = null;
        if (this.farOn[s]) {
          pv[0] = ra[0] + fa[o2] * (ra[2] - ra[0]); pv[1] = ra[1] + fa[o2 + 1] * (ra[3] - ra[1]);
          pv[2] = rb[0] + fb[o2] * (rb[2] - rb[0]); pv[3] = rb[1] + fb[o2 + 1] * (rb[3] - rb[1]);
          prev = pv;
        }
        if (G.farEnoughPoints(ra, qa, rb, qb, minL, cp, prev)) {
          this.farOn[s] = 1;
          fa[o2] = (cp[0] - ra[0]) / Math.max(1e-6, ra[2] - ra[0]); fa[o2 + 1] = (cp[1] - ra[1]) / Math.max(1e-6, ra[3] - ra[1]);
          fb[o2] = (cp[2] - rb[0]) / Math.max(1e-6, rb[2] - rb[0]); fb[o2 + 1] = (cp[3] - rb[1]) / Math.max(1e-6, rb[3] - rb[1]);
        } else this.farOn[s] = 0;
      } else this.farOn[s] = 0;
    }
    const Ax = cp[0], Ay = cp[1], Bx = cp[2], By = cp[3];
    const dl = Math.hypot(Bx - Ax, By - Ay);
    if (dl < 2) return 0;                                     // короче пары пикселей — нечего рисовать
    E.nodeOp = ptB ? this._bodyOp(u, this.bA[s]) : Math.min(this._bodyOp(u, this.bA[s]), this._bodyOp(u, this.bB[s]));
    return T;
  };
  Overlay.prototype._linkGeom = function (s, A, ctx) {
    const cam = ctx.cam, G = Graph.OverlayGeom, cp = this._E.cp;
    const T = this._ends(s, A, ctx);
    if (!(T > 0)) return T;
    SG.nodeOp = this._E.nodeOp;
    const Ax = cp[0], Ay = cp[1], Bx = cp[2], By = cp[3];
    const dl = Math.hypot(Bx - Ax, By - Ay);
    // поперечная плотность k: толщина T на участках вдоль AB (зажимы kMin/kMax по умолчанию выключены)
    const pA = A.points.A, pB = A.points.B;
    const along = dl / Math.hypot(pB[0] - pA[0], pB[1] - pA[1]);
    const kMin = this.kMinI[s] === this.kMinI[s] ? this.kMinI[s] : A.kMin, kMax = this.kMaxI[s] === this.kMaxI[s] ? this.kMaxI[s] : A.kMax;
    // kMax (решение автора 07.10.2026): если толщина потребовала бы раздуть S поперёк сильнее kMax·продольного —
    // толщину разрешено снизить. kMin по умолчанию выкл.
    let kk = T / A.strokeTex;
    if (kk < kMin * along) kk = kMin * along; if (kk > kMax * along) kk = kMax * along;
    const P = this._P, mat = this.mat, base = s * MAXP * 6;
    P.A = P.A || [0, 0]; P.B = P.B || [0, 0];
    P.A[0] = Ax; P.A[1] = Ay; P.B[0] = Bx; P.B[1] = By;
    if (A.joints.length) {
      // внешний параллелограмм (часть «целиком») переводит стыки в экран
      const om = this._om || (this._om = new Float32Array(6));
      if (!G.pinMatrix(pA[0], pA[1], pB[0], pB[1], Ax, Ay, Bx, By, kk, om)) return 0;
      for (const n of A.joints) { const q = P[n] || (P[n] = [0, 0]); G.apply(om, 0, A.points[n][0], A.points[n][1], q); }
      // ПАРАЛЛАКС (решения автора): стык уезжает от центра экрана, сила растёт с зумом; у каждого стыка своя «высота»
      // lift (доля высоты арки, 0..1): средние стыки подняты выше дальних — сдвиг плавнее, изломы мельче.
      // Сдвиг — перпендикулярно местной касательной (сосед слева → сосед справа, до сдвига), зажат долей
      // длины соседних сегментов. Сначала считаются все сдвиги, потом применяются — порядок обхода не влияет.
      const px = A.parallax;
      if (px) {
        const nj = A.joints.length, names = A.chain, sh = this._shBuf || (this._shBuf = new Float32Array(32));
        for (let j = 0; j < nj; j++) {
          const Pc = P[names[j + 1]], Pl = P[names[j]], Pr = P[names[j + 2]];
          const tx = Pr[0] - Pl[0], ty = Pr[1] - Pl[1], tl = Math.hypot(tx, ty) || 1;
          const lift = A.lift[j];
          const v = G.parallaxShift(Pc[0], Pc[1], cam.vw / 2, cam.vh / 2, px.f * lift * cam.scale, px.fsCap,
                                    px.axis === 'perp' ? tx / tl : NaN, px.axis === 'perp' ? ty / tl : NaN, this._s2);
          const l1 = Math.hypot(Pc[0] - Pl[0], Pc[1] - Pl[1]), l2 = Math.hypot(Pr[0] - Pc[0], Pr[1] - Pc[1]);
          const lim = px.maxShiftK * (l1 < l2 ? l1 : l2), sl = Math.hypot(v[0], v[1]), f = sl > lim && sl > 0 ? lim / sl : 1;
          sh[2 * j] = v[0] * f; sh[2 * j + 1] = v[1] * f;
        }
        for (let j = 0; j < nj; j++) { const q = P[names[j + 1]]; q[0] += sh[2 * j]; q[1] += sh[2 * j + 1]; }
      }
    }
    let mag = 0, x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    const c = this._s2b;
    for (let pi = 0; pi < A.parts.length; pi++) {
      const pt = A.parts[pi], o = base + pi * 6, F_ = P[pt.from], T_ = P[pt.to];
      const sub = this._sub || (this._sub = new Float32Array(6));
      if (!G.pinMatrix(pt.p0[0], pt.p0[1], pt.p1[0], pt.p1[1], F_[0], F_[1], T_[0], T_[1], kk, sub)) return 0;
      for (let q = 0; q < 6; q++) mat[o + q] = sub[q];
      const ms = G.maxScale(mat, o); if (ms > mag) mag = ms;
      const r = pt.rect;
      for (let q = 0; q < 4; q++) {
        G.apply(mat, o, r[0] + (q & 1 ? r[2] : 0), r[1] + (q & 2 ? r[3] : 0), c);
        if (c[0] < x0) x0 = c[0]; if (c[0] > x1) x1 = c[0]; if (c[1] < y0) y0 = c[1]; if (c[1] > y1) y1 = c[1];
      }
    }
    const bb = this.aabb, o4 = s * 4; bb[o4] = x0; bb[o4 + 1] = y0; bb[o4 + 2] = x1; bb[o4 + 3] = y1;
    SG.mag = mag;
    return 1;
  };
  // ОБЪЕКТ: позиция привязки + размер с лерпом «экранный ↔ мировой» (решение автора)
  Overlay.prototype._objGeom = function (s, A, ctx) {
    const u = ctx.u, cam = ctx.cam, dom = ctx.dom;
    let x, y, sc = cam.scale;
    SG.nodeOp = 1;
    if (this.bA[s] >= 0) {
      const r = SG.r;
      if (!this._bodyScreenRect(u, cam, dom, this.bA[s], this.gA[s], r)) return -1;
      x = r[0] + (r[2] - r[0]) * this.ancU[s]; y = r[1] + (r[3] - r[1]) * this.ancV[s];
      sc = this.flags[s] & F.NODE_WIDTH ? r[2] - r[0] : cam.scale * Graph.math.getWorldScale(u, this.bA[s]);
      SG.nodeOp = this._bodyOp(u, this.bA[s]);
    } else { x = (this.wx[s] - cam.x) * cam.scale; y = (this.wy[s] - cam.y) * cam.scale; }
    x += this.offX[s]; y += this.offY[s];
    const mul = this.flags[s] & F.NODE_WIDTH ? sc : 1 + (sc - 1) * this.worldK[s];
    const w = this.szW[s] * mul, h = this.szH[s] * mul;
    if (!(w > 0.5) || !(h > 0.5)) return 0;
    const W0 = A.size[0], H0 = A.size[1], mat = this.mat, o = s * MAXP * 6;
    mat[o] = w / W0; mat[o + 1] = 0; mat[o + 2] = 0; mat[o + 3] = h / H0;
    mat[o + 4] = x - A.pivot[0] * w; mat[o + 5] = y - A.pivot[1] * h;
    const bb = this.aabb, o4 = s * 4; bb[o4] = mat[o + 4]; bb[o4 + 1] = mat[o + 5]; bb[o4 + 2] = mat[o + 4] + w; bb[o4 + 3] = mat[o + 5] + h;
    SG.mag = Math.max(mat[o], mat[o + 3]);
    return 1;
  };
  // средняя линия частей в экранных координатах (скрэтч this._pt); возвращает число точек части pi
  Overlay.prototype._curveScreen = function (s, A, pi) {
    const pt = A.parts[pi], n = Math.min(pt.curveN, 128), o = s * MAXP * 6, m = this.mat, c = pt.curve, out = this._pt;
    for (let i = 0; i < n; i++) {
      const x = c[2 * i], y = c[2 * i + 1];
      out[2 * i] = m[o + pi * 6] * x + m[o + pi * 6 + 2] * y + m[o + pi * 6 + 4];
      out[2 * i + 1] = m[o + pi * 6 + 1] * x + m[o + pi * 6 + 3] * y + m[o + pi * 6 + 5];
    }
    return n;
  };
  Overlay.prototype._curveOnScreen = function (s, A, x0, y0, x1, y1) {
    for (let pi = 0; pi < A.parts.length; pi++) {
      if (A.parts[pi].backdrop) continue;     // фон повторяет линию — отсев по сегментам
      if (!A.parts[pi].curveN) return true;   // формы нет — честно не знаем, рисуем
      const n = this._curveScreen(s, A, pi);
      if (Graph.OverlayGeom.polylineHitsRect(this._pt, n, x0, y0, x1, y1)) return true;
    }
    return false;
  };
  // элемент части: px элемента (W×H уровня) → текстели rect → экран
  Overlay.prototype._write = function (s, A, li, fi, op, tone) {
    const v = this._acquireView(s, A.parts.length), m = this.mat, base = s * MAXP * 6;
    let w = 0;
    const ops = op >= 0.999 ? '' : op.toFixed(3);
    if (v.op !== ops) { v.w.style.opacity = ops; v.op = ops; w++; }   // прозрачность — на обёртке (нахлёст не светится дважды)
    for (let pi = 0; pi < A.parts.length; pi++) {
      const pt = A.parts[pi], L = pt.lods[li], P = v.parts[pi], o = base + pi * 6, r = pt.rect;
      const sx = r[2] / L.W, sy = r[3] / L.H;
      const a = m[o] * sx, b = m[o + 1] * sx, c = m[o + 2] * sy, d = m[o + 3] * sy;
      const e = m[o] * r[0] + m[o + 2] * r[1] + m[o + 4], f = m[o + 1] * r[0] + m[o + 3] * r[1] + m[o + 5];
      const tr = 'matrix(' + a.toFixed(5) + ',' + b.toFixed(5) + ',' + c.toFixed(5) + ',' + d.toFixed(5) + ',' + e.toFixed(2) + ',' + f.toFixed(2) + ')';
      if (P.tr !== tr) { P.el.style.transform = tr; P.tr = tr; w++; }
      const tn = pt.tone || tone;
      const src = typeof L.src === 'string' ? L.src : (L.src[tn] || L.src.w);
      const pop = pt.opacity != null && pt.opacity < 1 ? String(pt.opacity) : '';
      if (P.op !== pop) { P.el.style.opacity = pop; P.op = pop; w++; }
      const bg = 'url("' + src + '")';
      if (P.bg !== bg) { P.el.style.backgroundImage = bg; P.bg = bg; w++; }
      const cols = L.cols || 1, rows = L.rows || 1;
      const sz = L.W + 'x' + L.H + 'x' + cols + 'x' + rows;
      if (P.sz !== sz) {
        P.el.style.width = L.W + 'px'; P.el.style.height = L.H + 'px';
        P.el.style.backgroundSize = (cols * L.W) + 'px ' + (rows * L.H) + 'px';
        P.sz = sz; w++;
      }
      const bp = A.frames > 1 ? (-(fi % cols) * L.W) + 'px ' + (-Math.floor(fi / cols) * L.H) + 'px' : '0px 0px';
      if (P.bp !== bp) { P.el.style.backgroundPosition = bp; P.bp = bp; w++; }
    }
    return w;
  };

  // ── ПОПАДАНИЕ (план §9): векторно, только по видимым кликабельным ──
  // → { h, part, dist } | null. Линия — расстояние до средней линии частей ≤ hitPx; объект — hull или прямоугольник.
  // forHover — наведение: ловят и экземпляры с F.HOVER (тултип по наведению); hit.click — кликабелен ли пойманный
  Overlay.prototype.hitTest = function (sx, sy, forHover, owner = null) {
    let best = null;
    for (let n = 0; n < this.liveN; n++) {
      const s = this.live[n], fl = this.flags[s];
      if (!(fl & F.VIS) || !(this.e.overlayClickable || fl & F.CLICK || (forHover && (fl & F.HOVER)))) continue;
      const A = this.assets[this.asset[s]]; if (!A || !A.ready) continue;
      const T = TYPES[A.type]; if (!T || !T.hit) continue;
      const bb = this.aabb, o4 = s * 4, m = A.hitPx;
      if (sx < bb[o4] - m || sy < bb[o4 + 1] - m || sx > bb[o4 + 2] + m || sy > bb[o4 + 3] + m) continue;
      const h = this._handle(s);
      const click = this.e.overlayClickable?.(h, this.data.get(h), owner) ?? !!(fl & F.CLICK);
      if (!click && !(forHover && (fl & F.HOVER))) continue;
      const hit = T.hit(this, s, A, sx, sy, best, m);
      if (hit && hit.h === h) hit.click = click;
      best = hit;
    }
    return best;
  };
  Overlay.prototype._spriteHit = function (s, A, sx, sy, best, m) {
    if (this.kind[s] === KIND.LINK) {
      for (let pi = 0; pi < A.parts.length; pi++) {
        if (!A.parts[pi].curveN) continue;
        const cnt = this._curveScreen(s, A, pi), d = Graph.OverlayGeom.distToPolyline(sx, sy, this._pt, cnt);
        if (d <= m && (!best || d < best.dist)) best = { h: this._handle(s), part: pi, dist: d };
      }
    } else {
      const mt = this.mat, o = s * MAXP * 6;
      const uu = (sx - mt[o + 4]) / (mt[o] * A.size[0]), vv = (sy - mt[o + 5]) / (mt[o + 3] * A.size[1]);
      const inside = A.hull ? Graph.OverlayGeom.pointInPoly(uu, vv, A.hull, A.hull.length / 2) : (uu >= 0 && uu <= 1 && vv >= 0 && vv <= 1);
      if (inside) best = { h: this._handle(s), part: 0, dist: 0 };
    }
    return best;
  };
  // наведение: уведомить GUI о смене экземпляра под курсором
  Overlay.prototype.hover = function (hit, p, key = null) {
    const h = hit ? hit.h : -1;
    const old = this._hovers.get(key);
    if (!old && h < 0) return;
    if (old && old.h === h) {
      old.sx = p.sx; old.sy = p.sy;
      this._linkTipSync(old);
      return;
    }
    const last = () => [...this._hovers.values()].at(-1);
    const prev = last();
    if (old) { this._hovers.delete(key); old.tip?.el?.remove(); }
    if (h >= 0) {
      const q = { h, sx: p.sx, sy: p.sy, owner: p.owner ?? null };
      this._hovers.set(key, q);
      this._linkTipSync(q);
    }
    const next = last();
    if (this.e.onOverlayHover && prev?.h !== next?.h) {
      try { this.e.onOverlayHover(next?.h ?? -1, { data: next && this.data.get(next.h), sx: next?.sx ?? 0, sy: next?.sy ?? 0 }); }
      catch (e) { console.error('[Intergentum] onOverlayHover:', e); }
    }
  };
  Overlay.prototype.isHovered = function (h) {
    for (const q of this._hovers.values()) if (q.h === h) return true;
    return false;
  };
  // ── ПОДСКАЗКА ЛИНИИ (Д-23, 12.10.2026): addLink / set({ tooltip: 'текст' | null }) — линия ловит наведение и без
  // clickable (F.HOVER, как маркер с tooltip 'hover'); у курсора — общий тултип (вид режима рисования). Курсор не
  // меняется, если линия не кликабельна. В режиме рисования — свой тултип режима, подсказка линии не показывается.
  // Хранение разрежённое: Map слот → текст.
  Overlay.prototype._setLinkTip = function (s, t) {
    const M = this._ltip || (this._ltip = new Map());
    if (t == null || t === '') { M.delete(s); this.flags[s] &= ~F.HOVER; }
    else { M.set(s, String(t)); this.flags[s] |= F.HOVER; }
    for (const q of this._hovers.values()) if (this._slot(q.h) === s) this._linkTipSync(q);
  };
  Overlay.prototype._linkTipSync = function (q) {
    const txt = this._ltip?.get(this._slot(q.h));
    if (txt == null || this.e.draw?.get(q.owner) || this.e.overlayTipMuted?.(q.owner)) { q.tip?.hide(); return; }
    const tip = q.tip || (q.tip = new CursorTip(this.e));
    tip.show(txt, num(+this.cfg.drawTipMaxPx, 280));
    tip.place(q.sx, q.sy, num(+this.cfg.drawTipGapPx, 14), this._hovers);
  };
  Overlay.prototype.click = function (hit, p) {
    const s = this._slot(hit.h);
    if (s >= 0 && (this.flags[s] & F.CLICK)) { const A = this.assets[this.asset[s]], T = A && TYPES[A.type]; if (T && T.click) { try { T.click(this, s, A, hit); } catch (e) { console.error('[Intergentum] оверлей, клик типа:', e); } } }
    if (this.e.onOverlayClick) { try { this.e.onOverlayClick(hit.h, { owner: p.owner ?? null, data: this.data.get(hit.h), part: hit.part, sx: p.sx, sy: p.sy }); } catch (e) { console.error('[Intergentum] onOverlayClick:', e); } }
  };

  // ── ПОТОЛОК ПРОЗРАЧНОСТИ НАД НОДАМИ (сервис ядра; решение автора 08.10.2026: штрихи поверх текста мешают) ──
  // Над нодой самого детального LOD (карточка с содержимым) — ПОТОЛОК прозрачности (не множитель, уточнение автора):
  // op = min(op, cap), cap плавно от 1 вне ноды до cfg.overlayOverNodeOp внутри. Бледное (тень, расфокус) не трогается.
  // Ноды других LOD — без потолка. Переход плавный: полоса pad по обе стороны кромки, smoothstep. Прямоугольники таких
  // нод собираются раз в кадр (их на экране единицы–десятки: полный LOD = крупно), на запрос — K сравнений.
  Overlay.prototype._coverCollect = function (u, cam, dom) {
    const K0 = this._covK = 0, mx = +this.cfg.overlayOverNodeOp;
    this._covOn = mx < 1 && dom && dom.cards && dom.cards.size > 0;
    if (!this._covOn) return;
    const R = this._cov || (this._cov = new Float32Array(4 * 256)), r = this._covR || (this._covR = new Float64Array(4));
    let k = 0; const vw = cam.vw, vh = cam.vh;
    for (const [i, el] of dom.cards) {
      if (k >= 256) break;
      if (el._lod !== 0 || el.style.display === 'none' || !(u.flags[i] & 1) || !dom.bodyWorldRect(u, i, r)) continue;
      const x0 = (r[0] - cam.x) * cam.scale, y0 = (r[1] - cam.y) * cam.scale, x1 = (r[2] - cam.x) * cam.scale, y1 = (r[3] - cam.y) * cam.scale;
      if (x1 < 0 || y1 < 0 || x0 > vw || y0 > vh) continue;
      R[4 * k] = x0; R[4 * k + 1] = y0; R[4 * k + 2] = x1; R[4 * k + 3] = y1; k++;
    }
    this._covK = k; this._covMax = mx < 0 ? 0 : mx;
    if (!k) this._covOn = false;
  };
  // потолок прозрачности в экранной точке (x, y); pad — ширина полосы перехода, px
  Overlay.prototype._cover = function (x, y, pad) {
    if (!this._covOn) return 1;
    const R = this._cov, K = this._covK, mx = this._covMax, h = pad > 1 ? pad * 0.5 : 0.5;
    let f = 1;
    for (let k = 0; k < K; k++) {
      const o = 4 * k, d = Math.max(R[o] - x, x - R[o + 2], R[o + 1] - y, y - R[o + 3]);   // < 0 — внутри
      if (d >= h) continue;
      let t = (d + h) / (2 * h); t = t <= 0 ? 0 : t * t * (3 - 2 * t);
      const v = mx + (1 - mx) * t; if (v < f) f = v;
    }
    return f;
  };

  // ── НАД ПРИОРИТЕТНОЙ НОДОЙ (сервис ядра, решение автора 09.10.2026) ──
  // Экземпляр, который В ТЕКУЩЕЙ ПРОЕКЦИИ (как нарисован на экране) пересекает приоритетную ноду, плавно гаснет до
  // коэффициента (cfg.overlayPriorityOp, 0.4; на экземпляре — priorityOpacity; 1 — выкл.), иначе возвращается к 1.
  // Время перехода 1 ↔ коэффициент — cfg.overlayPriorityFadeMs. Множитель — к прозрачности экземпляра (а она — к каждому его
  // элементу). Пока множитель едет — кадр анимированный; доехал — дроссель покоя свободен. Пересечение решает тип
  // (overPriority — по своей нарисованной геометрии); проверка — после end (у маркеров поза после разводки).
  // Своя нода не считается: у линии — концы, выходящие из приоритетной, у объекта — привязанный к ней.
  Overlay.prototype._prioCollect = function (u, cam, dom) {
    const P = this._pr || (this._pr = { i: -1, r: [0, 0, 0, 0], on: false, t: 0 });
    const pb = u.get_priority_body ? u.get_priority_body() : -1;
    P.i = pb; P.on = pb >= 0 && this._bodyScreenRect(u, cam, dom, pb, u.gen[pb] | 0, P.r);
    // за экраном — пересекать на экране нечего
    if (P.on && (P.r[2] < 0 || P.r[3] < 0 || P.r[0] > cam.vw || P.r[1] > cam.vh)) P.on = false;
    return P;
  };
  // ЦЕНА (требование автора: минимум ресурсов): нет приоритетной на экране и никто не притушен — ноль работы; иначе на
  // экземпляр 4 сравнения AABB, точная проверка типа — только у задевших прямоугольник ноды.
  Overlay.prototype._prioStep = function (P, now) {
    // шаг не длиннее 1/30 с: первый кадр после сна движка (дроссель, до 0.5 с) не съедает переход разом (жалоба автора)
    const dt = Math.max(0, Math.min(1 / 30, now - (P.t || now))); P.t = now;
    if (!P.on && !this._prioDimN) return false;
    const ms = Math.max(1, num(+this.cfg.overlayPriorityFadeMs, 1000)), def = num(+this.cfg.overlayPriorityOp, 0.4);
    const r = P.r, bb = this.aabb;
    let moving = false, dimN = 0;
    for (let n = 0; n < this.liveN; n++) {
      const s = this.live[n];
      let tgt = 1;
      if (P.on && (this.flags[s] & F.VIS)) {
        const k = this.prioOp[s] === this.prioOp[s] ? this.prioOp[s] : def, o4 = s * 4;
        if (k < 1 && bb[o4] <= r[2] && bb[o4 + 2] >= r[0] && bb[o4 + 1] <= r[3] && bb[o4 + 3] >= r[1]) {
          const A = this.assets[this.asset[s]], T = A && TYPES[A.type];
          if (T && T.overPriority && T.overPriority(this, s, A, P)) tgt = k;
        }
      }
      // fadeMs — время ВСЕГО перехода 1 ↔ k (а не хода 0 ↔ 1): при k = 0.5 скорость вдвое ниже
      const m = this.prioM[s], k = this.prioOp[s] === this.prioOp[s] ? this.prioOp[s] : def, rate = dt * 1000 / ms * Math.max(0.05, 1 - k);
      if (m !== tgt) { this.prioM[s] = m < tgt ? Math.min(tgt, m + rate) : Math.max(tgt, m - rate); moving = true; }
      if (this.prioM[s] !== 1) dimN++;
    }
    this._prioDimN = dimN;
    return moving;
  };
  // ломаная (экранная) против прямоугольника приоритетной; trimA/trimB — отбросить начало/конец, пока они внутри
  // прямоугольника (линия выходит из самой приоритетной — это не пересечение)
  Overlay.prototype._polyOverPrio = function (pts, n, P, trimA, trimB) {
    const r = P.r, inR = (k) => pts[2 * k] >= r[0] && pts[2 * k] <= r[2] && pts[2 * k + 1] >= r[1] && pts[2 * k + 1] <= r[3];
    let a = 0, b = n - 1;
    if (trimA) while (a <= b && inR(a)) a++;
    if (trimB) while (b >= a && inR(b)) b--;
    if (b - a < 1) return false;
    for (let k = a; k < b; k++) if (Graph.OverlayGeom.segHitsRect(pts[2 * k], pts[2 * k + 1], pts[2 * k + 2], pts[2 * k + 3], r[0], r[1], r[2], r[3])) return true;
    return false;
  };

  // ── БЮДЖЕТ ЭЛЕМЕНТОВ (сервис ядра; решение автора 08.10.2026) ──
  // Страховка: на кадр не больше cfg.overlayBudget (2000) элементов основного слоя + теней + стрелок и cfg.overlayGlowCap
  // (300) спрайтов свечения. Типы сдают СПРОС в this._bd (sh — тени, mn — основные, ar — стрелки, gl — свечение,
  // hm — гистограмма прозрачности бледных основных < 0.5, hg — гистограмма яркости свечения) и читают РЕШЕНИЕ из
  // this._bud (sh — тени разрешены, thr — порог прозрачности основных, g — множитель периода, thrG — порог свечения;
  // счётчик свечений кадра — _bd.glN против _glowCap). Решение на кадр берётся по спросу прошлого кадра — один проход,
  // без второй геометрии; спрос меняется плавно, отставание на кадр не видно. Ступени, по порядку:
  //   1. тени снимаются целиком (возврат с запасом 10 % — не мигают на границе);
  //   2. снимаются самые прозрачные основные — по порогу прозрачности из гистограммы, но не выше 0.5: видные не снимаются;
  //   3. период пунктира × g у всех линий кадра (штрихов в g раз меньше) — аварийный режим, перескакивает; g с
  //      гистерезисом (+10 % запаса, вниз — только когда спрос упал на 25 %).
  // Свечение: порог яркости из гистограммы — сияют только самые яркие 300; волна теряет плавный край, но идёт.
  Overlay.prototype._budgetBegin = function () {
    const D = this._bd || (this._bd = { sh: 0, mn: 0, ar: 0, gl: 0, hm: new Float64Array(HB), hg: new Int32Array(HB), glN: 0 });
    D.sh = D.mn = D.ar = D.gl = D.glN = D.drawn = 0; D.hm.fill(0); D.hg.fill(0);
    if (!this._bud) this._bud = { sh: true, thr: 0, g: 1, thrG: 0 };
    // жёсткий кап свечения на кадр: порог по гистограмме отбирает самых ярких, счётчик добивает пограничную корзину
    // (при насыщении все волны дают 1 — в одну корзину)
    this._glowCap = +this.cfg.overlayGlowCap || 300;
  };
  Overlay.prototype._budgetEnd = function () {
    const D = this._bd, B = this._bud; if (!D || !B) return;
    const C = this.cfg, BUD = +C.overlayBudget || 2000, GC = +C.overlayGlowCap || 300;
    const mnR = D.mn, shR = D.sh, need = D.ar + mnR + shR;   // спрос сырой (как при g = 1)
    if (B.sh && need > BUD) B.sh = false; else if (!B.sh && need < BUD * 0.9) B.sh = true;   // ступень 1
    let faint = 0; for (let i = 0; i < HB; i++) faint += D.hm[i];
    const room = BUD - D.ar - (B.sh ? shR : 0);
    let thr = 0, gNew = 1;
    if (mnR > room) {
      if (mnR - faint <= room) {   // ступень 2: срезать снизу по прозрачности, сколько нужно
        let cut = mnR - room, acc = 0, i = 0;
        for (; i < HB && acc < cut; i++) acc += D.hm[i];
        thr = 0.5 * i / HB;
      } else {                      // ступень 3: все бледные сняты, остальное — период
        thr = 0.5;
        gNew = Math.max(1, (mnR - faint) / Math.max(1, room));
      }
    }
    B.thr = thr;
    if (gNew > B.g) B.g = gNew * 1.1; else if (gNew < B.g / 1.25) B.g = gNew > 1 ? gNew * 1.1 : 1;
    // свечение: порог яркости — сверху вниз по гистограмме, пока не набралось GC
    let thrG = 0;
    if (D.gl > GC) { let acc = 0, i = HB - 1; for (; i >= 0; i--) { acc += D.hg[i]; if (acc > GC) break; } thrG = i / HB; }   // пограничная корзина входит, лишнее режет счётчик
    B.thrG = thrG;
    const S = this.stats; S.оверлейСпрос = Math.round(need); S.оверлейТени = B.sh ? 1 : 0; S.оверлейПорог = +thr.toFixed(2); S.оверлейПериод = +B.g.toFixed(2); S.свечениеСпрос = D.gl; S.свечениеПорог = +thrG.toFixed(2);
  };

  // ── РЕЕСТР ТИПОВ ──
  // Тип регистрируется один раз на страницу (код без состояния); состояние — на экземпляре Overlay.
  Overlay.defineType = function (name, impl) {
    impl.name = name;
    const prev = TYPES[name];
    if (prev) TYPE_LIST.splice(TYPE_LIST.indexOf(prev), 1);
    TYPES[name] = impl; TYPE_LIST.push(impl);
    return impl;
  };
  Overlay.TYPES = TYPES;
  Overlay.LAYERS = LAYERS;
  Overlay.BUDGET_BINS = HB;
  Overlay.defineType('sprite', {
    frame: (ov, s, A, ctx, op) => ov._spriteFrame(s, A, ctx, op),
    hit: (ov, s, A, sx, sy, best, m) => ov._spriteHit(s, A, sx, sy, best, m),
    release: (ov, s) => ov._releaseView(s),
    detach: (ov) => { ov._viewPool.length = 0; },
    overPriority: (ov, s, A, P) => {
      if (ov.kind[s] === KIND.LINK) {
        for (let pi = 0; pi < A.parts.length; pi++) {
          const pt = A.parts[pi]; if (pt.backdrop || !pt.curveN) continue;
          const n = ov._curveScreen(s, A, pi);
          if (ov._polyOverPrio(ov._pt, n, P, pt.from === 'A' && ov.bA[s] === P.i, pt.to === 'B' && ov.bB[s] === P.i)) return true;
        }
        return false;
      }
      if (ov.bA[s] === P.i) return false;
      const bb = ov.aabb, o4 = s * 4, r = P.r;
      return bb[o4] <= r[2] && bb[o4 + 2] >= r[0] && bb[o4 + 1] <= r[3] && bb[o4 + 3] >= r[1];
    },
    getBackdrop: (ov, A) => { for (const p of A.parts) if (p.backdrop) return p.opacity; return null; },
    setBackdrop: (ov, A, x) => { for (const p of A.parts) if (p.backdrop) p.opacity = x; }
  });

  Overlay.KIND = KIND;
  Overlay.F = F;
  Graph.Overlay = Overlay;
})();
