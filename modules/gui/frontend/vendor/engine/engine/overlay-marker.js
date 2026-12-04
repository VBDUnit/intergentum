// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · МАРКЕР — указатель на цель, в том числе за краем экрана (решения автора 09.10.2026). Тип 'marker' слоя оверлея.

   Всё 2D, размер экранный и постоянный (зум камеры не влияет). Цель: тело (нода / узелок / комната — то, что нарисовано),
   мировая точка или вся сцена; точка внутри цели — доли (u, v) её прямоугольника.

   ПОЛОЖЕНИЕ — одно правило без стыка режимов (решение автора). Экран маркера — открытая часть холста (Д-14):
     • луч из центра открытой части C к точке цели P; точка — где луч входит в кромку цели (скругление — по дуге угла),
       отступив padding2 экранных px к C;
     • если эта точка за экраном, сжатым на padding, — её обрезает этот экран (пересечение луча с его границей): маркер
       у края по направлению на цель (наименьший поворот, как в Battlefield);
     • точка на экране и showInView выкл — маркера нет; центр экрана внутри цели (смотришь на неё) — маркера нет.
   ПОВОРОТ = angle + aim · угол луча C→P; aim: 1 — на цель, 0 — не поворачиваться, −1 — от цели в центр.
     В исходной картинке направление «на цель» — вправо (+x); pivot — точка картинки, которая встаёт в позицию и вокруг
     которой поворот (кончик стрелки, точка знака вопроса).
   МАСШТАБ ПО ДАЛЬНОСТИ: d — расстояние P за краем экрана в диагоналях; масштаб = lerp(1, zoomFar, smooth(min(d/2, 1))).
   РАЗВОДКА: маркеры у края с separate раздвигаются вдоль периметра экрана, чтобы не перекрывались (cfg.markerGapPx).
   ТУЛТИП: текст у торца textAt (хвост — внутрь экрана), продолжает линию pivot→textAt, поворачивается с маркером; в левой
     полуплоскости переворачивается на 180° (читается). Режимы 'off' | 'on' | 'hover'. Текст и цвет — на кадр или на экземпляр.
   КЛИК: перелёт камеры к цели (тело — flyTo([i]), точка — flyToPoint, сцена — общий план), затем onOverlayClick хозяина.
   ГАШЕНИЕ: появление и уход — плавно (fade, по умолчанию вкл, fadeMs 250).
   АНИМАЦИЯ БЕЗ ДВИЖКА: смена кадров и гашение — anim (каждый кадр экрана), движок не будится; геометрия — кадр оверлея.
   АВТО-МАРКЕР (cfg.overlayAutoMarker, по умолчанию вкл): когда ВСЕ корневые комнаты за экраном — маркер на центр сцены.
   Обычный экземпляр того же типа (when: 'allRootsOff') — этим правилом может пользоваться любой маркер.

   API:
     ov.defineMarkerStyle(name, { frames: [src | { src: строка | {w,b}, text, color }], interval: 0.5, size: [w, h],
                                  pivot: [u, v], textAt: [u, v], font, textGap: 6, hitPx: 4 })
     h = ov.addMarker({ target: id | индекс | { at: [x, y] } | 'scene', point: [0.5, 0.5], asset, angle: 0 (град), aim: 1,
                        padding: 24, padding2: 8, showInView: false, clickable: true, tooltip: 'off' | 'on' | 'hover',
                        text, color, zoomFar: 0.6, fade: true, fadeMs: 250, separate: true, when: null | 'allRootsOff',
                        size: [w, h], yieldHalf: false, opacity, data })
     yieldHalf — не показываться, если другой показанный маркер указывает в пределах ±90° (так устроен авто-маркер)
     ov.setMarker(h, { …те же поля… });  ov.remove(h)
*/
(function () {
  const Graph = window.Intergentum.graph;
  if (Graph.__loaded_overlay_marker) { console.warn('[Intergentum] модуль overlay-marker: повторное исполнение подавлено (П-1)'); return; }
  Graph.__loaded_overlay_marker = 1;
  const O = Graph.Overlay; if (!O) { console.error('[Intergentum] overlay-marker: нужен overlay.js'); return; }
  const P = O.prototype, F = O.F, KIND = O.KIND;
  const num = (v, d) => (typeof v === 'number' && v === v ? v : d);
  // шрифт тултипа — семейство с хоста (--eng-font-ui, запрос фронтенда Д-1), запасное — прежнее
  const SANS = 'var(--eng-font-ui, system-ui, -apple-system, "Segoe UI", "Helvetica Neue", sans-serif)';

  // ── СТИЛЬ ──
  P.defineMarkerStyle = function (name, d) {
    d = d || {};
    const i = this._assetIndex(name);
    const frames = (d.frames || []).map((f) => (typeof f === 'string' ? { src: f } : f)).map((f) => ({
      src: Graph.assetUrl(this.cfg, typeof f.src === 'string' ? { w: f.src, b: f.src } : f.src), text: f.text, color: f.color, ok: {}, img: {}
    }));
    if (!frames.length) throw new Error('[Intergentum] оверлей: у стиля маркера «' + name + '» нет кадров');
    const sz = d.size || [32, 32];
    const S = {
      name, ready: true, type: 'marker', frames, interval: Math.max(0.02, num(d.interval, 0.5)), W: sz[0], H: sz[1],
      pivot: d.pivot || [0.5, 0.5], textAt: d.textAt || [0, 0.5], font: d.font || ('12px ' + SANS), textGap: num(d.textGap, 6),
      hitPx: num(d.hitPx, 4), have: 0, need: 0, warm: null
    };
    // готовность — по onload (decode() в фоновом документе висит); маркер не рисуется, пока не загружены все кадры
    for (const f of frames) for (const tone in f.src) {
      S.need++;
      const im = new Image(); f.img[tone] = im;
      const done = () => { if (f.ok[tone]) return; f.ok[tone] = true; S.have++; if (this.e.wakeUpDude) this.e.wakeUpDude(); };
      im.onload = done; im.src = f.src[tone];
      if (im.complete && im.naturalWidth) done();
    }
    this.assets[i] = S;
    if (this.e.wakeUpDude) this.e.wakeUpDude();
    return i;
  };
  // тёплый кэш: все кадры в DOM по 1 px — смена кадра без повторного декодирования (как у штрихов)
  P._mkWarm = function (A) {
    if (A.warm && A.warm.parentNode === this.layers.warm) return;
    const box = document.createElement('div');
    box.style.cssText = 'position:absolute;left:0;top:0;width:1px;height:1px;overflow:hidden;opacity:0.01;pointer-events:none;';
    for (const f of A.frames) for (const tone in f.src) {
      const d = document.createElement('div');
      d.style.cssText = 'position:absolute;left:0;top:0;width:1px;height:1px;background-size:100% 100%;background-image:url("' + f.src[tone] + '");';
      box.appendChild(d);
    }
    this.layers.warm.appendChild(box);
    A.warm = box;
  };

  // ── СОСТОЯНИЕ СЛОТА ──
  P._mst = function (s) {
    const a = this._mkA || (this._mkA = []);
    return a[s] || (a[s] = { tk: '', o: null, t0: 0, x: 0, y: 0, a: 0, k: 1, offX: 0, offY: 0, ray: 0, opT: 0, op: 0, opI: 1, has: false, edge: false, pd: 0, ext: 0,
      v: null, lastT: 0, frame: -1, tipOn: false, tipText: null, tipColor: null, tipW: 0, tipH: 0 });
  };
  function opts(o, prev) {
    const p = prev || {};
    const g = (k, d) => (o[k] !== undefined ? o[k] : (p[k] !== undefined ? p[k] : d));
    return {
      angle: num(o.angle, p.angleDeg != null ? p.angleDeg : 0) * Math.PI / 180, angleDeg: num(o.angle, p.angleDeg != null ? p.angleDeg : 0),
      aim: num(g('aim', 1), 1), padding: num(g('padding', 24), 24), padding2: num(g('padding2', 8), 8), showInView: !!g('showInView', false),
      tooltip: g('tooltip', 'off'), text: g('text', undefined), color: g('color', undefined), zoomFar: num(g('zoomFar', 0.6), 0.6),
      fade: g('fade', true) !== false, fadeMs: Math.max(1, num(g('fadeMs', 250), 250)), separate: g('separate', true) !== false,
      when: g('when', null), size: g('size', null), yieldHalf: !!g('yieldHalf', false)
    };
  }
  P.addMarker = function (o) {
    o = o || {};
    let tk, bi = -1, bg = -1;
    if (o.target === 'scene') tk = 'scene';
    else if (o.target && typeof o.target === 'object' && o.target.at) tk = 'world';   // строка-id тоже имеет .at (String.prototype.at)
    else { const r = this._s2; if (!this._ref(o.target, r)) { console.warn('[Intergentum] оверлей.addMarker: нет цели', o.target); return -1; } tk = 'body'; bi = r[0]; bg = r[1]; }
    const s = this._alloc();
    this.kind[s] = KIND.OBJ;
    this.bA[s] = bi; this.gA[s] = bg; this.bB[s] = -1;
    if (tk === 'world') { this.wx[s] = o.target.at[0]; this.wy[s] = o.target.at[1]; }
    const pt = o.point || [0.5, 0.5]; this.ancU[s] = pt[0]; this.ancV[s] = pt[1];
    const st = this._mst(s);
    st.tk = tk; st.o = opts(o); st.t0 = this._now();
    if (st.o.tooltip === 'hover') this.flags[s] |= F.HOVER;
    if (o.clickable === undefined) o = Object.assign({}, o, { clickable: true });
    return this._common(s, o);
  };
  P.setMarker = function (h, o) {
    const s = this._slot(h); if (s < 0) return false;
    const st = this._mst(s); if (!st.o) return false;
    st.o = opts(o || {}, st.o);
    if (st.o.tooltip === 'hover') this.flags[s] |= F.HOVER; else this.flags[s] &= ~F.HOVER;
    if (o && o.point) { this.ancU[s] = o.point[0]; this.ancV[s] = o.point[1]; }
    st.frame = -1;   // текст/цвет — переписать
    this.set(h, o || {});
    return true;
  };

  // ── СЦЕНА: корневые комнаты на экране (раз в кадр) ──
  const SR = [0, 0, 0, 0];
  function sceneScan(ov, ctx) {
    const u = ctx.u, cam = ctx.cam, dom = ctx.dom, Sc = ov._mkScene || (ov._mkScene = { has: false, allOff: false, r: [0, 0, 0, 0] });
    const CLSR = Graph.Universe.CLS.ROOM, ord = u.get_root_order ? u.get_root_order() : [], V = ov._mkView;
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity, any = false, onScr = false;
    for (let k = 0; k < ord.length; k++) {
      const r = ord[k];
      if (!(r >= 0 && r < u.count) || !(u.flags[r] & 1) || u.cls[r] !== CLSR || !dom.bodyWorldRect(u, r, SR)) continue;
      const a0 = (SR[0] - cam.x) * cam.scale, b0 = (SR[1] - cam.y) * cam.scale, a1 = (SR[2] - cam.x) * cam.scale, b1 = (SR[3] - cam.y) * cam.scale;
      any = true;
      if (a0 < x0) x0 = a0; if (b0 < y0) y0 = b0; if (a1 > x1) x1 = a1; if (b1 > y1) y1 = b1;
      if (a1 >= V.x0 && b1 >= V.y0 && a0 <= V.x1 && b0 <= V.y1) onScr = true;
    }
    Sc.has = any; Sc.allOff = any && !onScr;
    Sc.r[0] = x0; Sc.r[1] = y0; Sc.r[2] = x1; Sc.r[3] = y1;
    return Sc;
  }

  // ── КАДР: поза (позиция, поворот, масштаб) и цель прозрачности; запись — в end (после разводки) ──
  const R = [0, 0, 0, 0], Q = [0, 0, 0, 0], Z4 = [0, 0, 0, 0];
  function markerFrame(ov, s, A, ctx, op) {
    if (A.have < A.need) return 0;
    ov._mkWarm(A);
    const V = ov._mkView, Cx = V.cx, Cy = V.cy;
    if (!(V.x1 > V.x0 && V.y1 > V.y0)) return 0;
    const st = ov._mst(s), o = st.o, cam = ctx.cam, G = Graph.OverlayGeom;
    st.opI = op; st.opC = op / (ctx.prioM > 0 ? ctx.prioM : 1);   // opC — для порога клика, без притушивания над приоритетной
    let want = 1, rad = Z4;
    if (st.tk === 'body') {
      if (!ov._bodyScreenRect(ctx.u, cam, ctx.dom, ov.bA[s], ov.gA[s], R)) return -1;
      if (ctx.dom.bodyCornerRadii(ctx.u, ov.bA[s], Q)) { for (let q = 0; q < 4; q++) Q[q] *= cam.scale; rad = Q; }
    } else if (st.tk === 'world') {
      const x = (ov.wx[s] - cam.x) * cam.scale, y = (ov.wy[s] - cam.y) * cam.scale;
      R[0] = R[2] = x; R[1] = R[3] = y;
    } else {
      const Sc = ov._mkScene && ov._mkSceneTick === ov._mkTick ? ov._mkScene : (ov._mkSceneTick = ov._mkTick, sceneScan(ov, ctx));
      if (!Sc.has) want = 0; else { R[0] = Sc.r[0]; R[1] = Sc.r[1]; R[2] = Sc.r[2]; R[3] = Sc.r[3]; }
    }
    if (want && o.when === 'allRootsOff') {
      const Sc = ov._mkScene && ov._mkSceneTick === ov._mkTick ? ov._mkScene : (ov._mkSceneTick = ov._mkTick, sceneScan(ov, ctx));
      if (!Sc.allOff) want = 0;
    }
    // ПОЗА СЧИТАЕТСЯ И ПРИ want = 0 (жалоба автора 09.10.2026: гаснущий маркер замирал в экранных координатах и на миг
    // оказывался над нодой): гаснущий едет вместе с целью, пока не погас. Нет луча (центр экрана в цели) — едет с целью,
    // держа последнее смещение от её точки.
    if (st.tk !== 'scene' || (ov._mkScene && ov._mkScene.has)) {
      const Px = R[0] + (R[2] - R[0]) * ov.ancU[s], Py = R[1] + (R[3] - R[1]) * ov.ancV[s];
      const dx = Px - Cx, dy = Py - Cy, L = Math.hypot(dx, dy);
      if (!(L > 1e-6) || (st.tk === 'body' && G.pointInRoundRect(Cx, Cy, R, rad))) {   // смотришь на цель — маркера нет
        want = 0;
        if (st.has) { st.x = Px + st.offX; st.y = Py + st.offY; st.edge = false; }
      } else {
        const ux = dx / L, uy = dy / L;
        let tb = 1;
        if (st.tk === 'body') { const t = G.rayRoundRectEnter(Cx, Cy, dx, dy, R, rad); if (t >= 0 && t <= 1) tb = t; }
        let qd = L * tb - o.padding2; if (qd < 0) qd = 0;
        let qx = Cx + ux * qd, qy = Cy + uy * qd, edge = false;
        const pd = Math.min(o.padding, V.maxPad), x0 = V.x0 + pd, y0 = V.y0 + pd, x1 = V.x1 - pd, y1 = V.y1 - pd;
        if (qx < x0 || qx > x1 || qy < y0 || qy > y1) {
          const te = G.rayRectExit(Cx, Cy, ux, uy, x0, y0, x1, y1);
          qx = Cx + ux * te; qy = Cy + uy * te; edge = true;
        } else if (!o.showInView && st.tk !== 'scene') want = 0;
        {
          st.x = qx; st.y = qy; st.edge = edge; st.pd = pd; st.offX = qx - Px; st.offY = qy - Py;
          st.ray = Math.atan2(dy, dx);
          st.a = o.angle + o.aim * st.ray;
          const ox = Math.max(V.x0 - Px, Px - V.x1, 0), oy = Math.max(V.y0 - Py, Py - V.y1, 0);
          let t = Math.hypot(ox, oy) / V.diag / 2; t = t > 1 ? 1 : t; t = t * t * (3 - 2 * t);
          st.k = 1 + (o.zoomFar - 1) * t;
          st.has = true;
        }
      }
    }
    st.opT = want ? 1 : 0;
    if (!o.fade) st.op = st.opT;
    if (!st.has) return 0;
    if (st.opT === 0 && st.op <= 0.002) return 0;
    ov._mkList.push(s);
    return 1;
  }

  // ── РАЗВОДКА У КРАЯ: вдоль периметра экрана, сжатого на padding (группы — по padding) ──
  function perim(x, y, x0, y0, x1, y1) {
    const W = x1 - x0, H = y1 - y0, dT = Math.abs(y - y0), dR = Math.abs(x - x1), dB = Math.abs(y - y1), dL = Math.abs(x - x0), m = Math.min(dT, dR, dB, dL);
    return m === dT ? x - x0 : (m === dR ? W + (y - y0) : (m === dB ? W + H + (x1 - x) : 2 * W + H + (y1 - y)));
  }
  function unperim(sp, x0, y0, x1, y1, out) {
    const W = x1 - x0, H = y1 - y0, L = 2 * (W + H);
    sp = ((sp % L) + L) % L;
    if (sp < W) { out[0] = x0 + sp; out[1] = y0; }
    else if (sp < W + H) { out[0] = x1; out[1] = y0 + sp - W; }
    else if (sp < 2 * W + H) { out[0] = x1 - (sp - W - H); out[1] = y1; }
    else { out[0] = x0; out[1] = y1 - (sp - 2 * W - H); }
    return out;
  }
  const SEP = [], XY = [0, 0];
  function separate(ov) {
    const V = ov._mkView, gap = num(+ov.cfg.markerGapPx, 6);
    const groups = new Map();
    for (const s of ov._mkList) {
      const st = ov._mkA[s]; if (!st.edge || !st.o.separate || st.opT === 0) continue;
      const A = ov.assets[ov.asset[s]], sz = st.o.size || [A.W, A.H];
      st.ext = Math.max(sz[0], sz[1]) * st.k + gap;
      let g = groups.get(st.pd); if (!g) groups.set(st.pd, g = []);
      g.push(s);
    }
    for (const [pd, g] of groups) {
      if (g.length < 2) continue;
      const x0 = V.x0 + pd, y0 = V.y0 + pd, x1 = V.x1 - pd, y1 = V.y1 - pd, Lp = 2 * (x1 - x0 + y1 - y0);
      SEP.length = 0;
      let need = 0;
      for (const s of g) { const st = ov._mkA[s]; SEP.push({ s, p: perim(st.x, st.y, x0, y0, x1, y1), e: st.ext }); need += st.ext; }
      if (need >= Lp) continue;   // не помещаются — без разводки
      SEP.sort((a, b) => a.p - b.p || a.s - b.s);
      const n = SEP.length;
      for (let it = 0; it < 32; it++) {
        let moved = false;
        for (let i = 0; i < n; i++) {
          const a = SEP[i], b = SEP[(i + 1) % n], want = (a.e + b.e) / 2;
          let d = b.p - a.p; if (i === n - 1) d += Lp;
          if (d < want - 1e-6) { const push = (want - d) / 2; a.p -= push; b.p += push; moved = true; }
        }
        if (!moved) break;
      }
      for (const q of SEP) { const st = ov._mkA[q.s]; unperim(q.p, x0, y0, x1, y1, XY); st.x = XY[0]; st.y = XY[1]; }
    }
  }

  // ── DOM ──
  function acquire(ov, s, A, now) {
    const st = ov._mkA[s];
    if (st.v) return st.v;
    const pool = ov._mkPool || (ov._mkPool = []);
    let v = pool.pop();
    if (!v) {
      const w = document.createElement('div');
      w.style.cssText = 'position:absolute;left:0;top:0;transform-origin:0 0;pointer-events:none;';
      const img = document.createElement('div');
      img.style.cssText = 'position:absolute;background-size:100% 100%;background-repeat:no-repeat;';
      const tip = document.createElement('div');
      tip.style.cssText = 'position:absolute;left:0;top:0;white-space:nowrap;transform-origin:0 0;line-height:1.25;display:none;';
      w.appendChild(img); w.appendChild(tip);
      v = { w, img, tip };
    }
    if (v.w.parentNode !== ov.layers.marker) ov.layers.marker.appendChild(v.w);
    v.w.style.display = ''; v.w.style.opacity = '0';
    v.tr = ''; v.opS = '0'; v.bg = ''; v.sz = ''; v.font = ''; v.tipTr = ''; v.tipShown = false; v.text = null; v.color = null;
    st.v = v; st.lastT = now; st.frame = -1; st.tipW = 0; st.tipH = 0;
    if (st.op > st.opT) st.op = st.opT;
    (ov._mkVis || (ov._mkVis = new Set())).add(s);
    return v;
  }
  function release(ov, s) {
    const st = ov._mkA && ov._mkA[s]; if (!st || !st.v) return;
    st.v.w.style.display = 'none';
    (ov._mkPool || (ov._mkPool = [])).push(st.v);
    st.v = null; st.op = 0;
    if (ov._mkVis) ov._mkVis.delete(s);
  }
  // локальные величины стиля: размер, якорь тултипа относительно pivot и направление «наружу» от торца
  function geomOf(A, st, out) {
    const sz = st.o.size || [A.W, A.H], W = sz[0], H = sz[1];
    const ax = (A.textAt[0] - A.pivot[0]) * W, ay = (A.textAt[1] - A.pivot[1]) * H;
    out.W = W; out.H = H; out.ax = ax; out.ay = ay; out.da = Math.abs(ax) + Math.abs(ay) > 1e-6 ? Math.atan2(ay, ax) : Math.PI;
    return out;
  }
  const GQ = { W: 0, H: 0, ax: 0, ay: 0, da: 0 };
  function writePose(ov, s, A) {
    const st = ov._mkA[s], v = st.v, g = geomOf(A, st, GQ);
    let w = 0;
    const tr = 'translate(' + st.x.toFixed(2) + 'px,' + st.y.toFixed(2) + 'px) rotate(' + st.a.toFixed(5) + 'rad) scale(' + st.k.toFixed(4) + ')';
    if (v.tr !== tr) { v.w.style.transform = tr; v.tr = tr; w++; }
    const sz = g.W + 'x' + g.H + ':' + A.pivot[0] + ',' + A.pivot[1];
    if (v.sz !== sz) {
      const is = v.img.style;
      is.left = (-A.pivot[0] * g.W) + 'px'; is.top = (-A.pivot[1] * g.H) + 'px'; is.width = g.W + 'px'; is.height = g.H + 'px';
      v.sz = sz; w++;
    }
    if (v.font !== A.font) { v.tip.style.font = A.font; v.font = A.font; st.tipW = 0; w++; }
    // тултип: продолжает линию pivot→textAt; в левой полуплоскости — на 180° (читается), занимая то же место
    const flip = Math.cos(st.a + g.da) < 0, gp = A.textGap;
    const tt = 'translate(' + g.ax.toFixed(2) + 'px,' + g.ay.toFixed(2) + 'px) rotate(' + (flip ? g.da + Math.PI : g.da).toFixed(5) + 'rad) ' +
      (flip ? 'translate(-100%,-50%) translate(' + (-gp) + 'px,0)' : 'translate(' + gp + 'px,-50%)');
    if (v.tipTr !== tt) { v.tip.style.transform = tt; v.tipTr = tt; w++; }
    // AABB для отсева попадания — круг, накрывающий картинку и тултип
    const Rr = (Math.hypot(g.W, g.H) + (st.tipOn ? Math.hypot(g.ax, g.ay) + gp + st.tipW : 0)) * st.k, bb = ov.aabb, o4 = s * 4;
    bb[o4] = st.x - Rr; bb[o4 + 1] = st.y - Rr; bb[o4 + 2] = st.x + Rr; bb[o4 + 3] = st.y + Rr;
    return w;
  }
  // кадр спрайта, тултип, гашение — без геометрии (зовётся каждый кадр экрана)
  function animOne(ov, s, A, now, tone) {
    const st = ov._mkA[s], v = st.v, o = st.o;
    let w = 0;
    const dt = now - st.lastT; st.lastT = now;
    if (o.fade && st.op !== st.opT) {
      const step = dt * 1000 / o.fadeMs;
      st.op = st.op < st.opT ? Math.min(st.opT, st.op + step) : Math.max(st.opT, st.op - step);
    }
    const opv = st.op * st.opI, os = opv >= 0.999 ? '' : (opv <= 0.002 ? '0' : opv.toFixed(3));
    if (v.opS !== os) { v.w.style.opacity = os; v.opS = os; w++; }
    // now кадра (метка кадра экрана) бывает чуть раньше st.t0 (взят _now() позже в том же кадре): отрицательный
    // промежуток дал бы кадр -1 и пустой f — считаем от нуля
    const N = A.frames.length, fi = N > 1 ? Math.floor(Math.max(0, now - st.t0) / A.interval) % N : 0;
    if (fi !== st.frame) {
      st.frame = fi;
      const f = A.frames[fi], src = f.src[tone] || f.src.w;
      const bg = 'url("' + src + '")';
      if (v.bg !== bg) { v.img.style.backgroundImage = bg; v.bg = bg; w++; }
    }
    const f = A.frames[fi];
    const text = o.text != null ? String(o.text) : (f.text != null ? String(f.text) : '');
    const color = o.color || f.color || 'var(--eng-text, #e8dcc4)';
    const on = !!text && (o.tooltip === 'on' || (o.tooltip === 'hover' && ov._hoverH === ov._handle(s)));
    if (on !== v.tipShown) { v.tip.style.display = on ? '' : 'none'; v.tipShown = on; w++; }
    st.tipOn = on;
    if (on) {
      if (v.text !== text) { v.tip.textContent = text; v.text = text; st.tipW = 0; w++; }
      if (v.color !== color) { v.tip.style.color = color; v.color = color; w++; }
      if (!st.tipW) { st.tipW = v.tip.offsetWidth; st.tipH = v.tip.offsetHeight; }   // замер — только при смене текста/шрифта
    }
    return w;
  }

  O.defineType('marker', {
    prepare: (ov) => {
      ov._mkTick = (ov._mkTick | 0) + 1;
      // Снимок открытой части один на кадр. Камера и цели проецируются в координаты всего холста.
      const view = ov.e._view(), V = ov._mkView || (ov._mkView = {});
      V.x0 = view.x; V.y0 = view.y; V.x1 = view.x + view.w; V.y1 = view.y + view.h;
      V.cx = view.x + view.w / 2; V.cy = view.y + view.h / 2;
      V.diag = Math.hypot(view.w, view.h) || 1;
      V.maxPad = Math.max(0, Math.min(view.w, view.h) / 2 - 1);
      // АВТО-МАРКЕР «где всё»
      const C = ov.cfg;
      if (C.overlayAutoMarker !== false) {
        const name = C.overlayAutoMarkerStyle || 'intergentum-scene';
        if (!ov.assetByName.has(name) && C.overlayAutoMarkerSrc) {
          ov.defineMarkerStyle(name, { frames: C.overlayAutoMarkerSrc, interval: num(+C.markerAutoInterval, 0.5), size: [36, 28], pivot: [1, 0.5], textAt: [0, 0.5] });
        }
        if (!ov.isLive(ov._mkAutoH)) ov._mkAutoH = ov.addMarker({ target: 'scene', asset: name, clickable: true, when: 'allRootsOff', yieldHalf: true, data: { авто: 'сцена' } });
      } else if (ov.isLive(ov._mkAutoH)) { ov.remove(ov._mkAutoH); ov._mkAutoH = -1; }
    },
    begin: (ov) => { (ov._mkList || (ov._mkList = [])).length = 0; },
    frame: (ov, s, A, ctx, op) => markerFrame(ov, s, A, ctx, op),
    end: (ov, ctx) => {
      const L = ov._mkList; if (!L || !L.length) { ov.stats.маркеров = 0; return; }
      // УСТУПИТЬ (решение автора 09.10.2026, авто-маркер): есть другой показанный маркер, указывающий примерно туда же —
      // направление луча в пределах ±90° (полукруг) — этот не показывается
      for (const s of L) {
        const st = ov._mkA[s]; if (!st.o.yieldHalf || st.opT === 0) continue;
        for (const t of L) {
          if (t === s) continue;
          const q = ov._mkA[t]; if (q.opT === 0 || q.o.yieldHalf) continue;
          if (Math.cos(q.ray - st.ray) > 0) { st.opT = 0; break; }
        }
      }
      separate(ov);
      for (const s of L) {
        const st = ov._mkA[s]; if (!st.v && st.opT === 0 && st.op <= 0.002) continue;   // уступил, не успев показаться
        const A = ov.assets[ov.asset[s]]; acquire(ov, s, A, ctx.now); ctx.writes += writePose(ov, s, A);
      }
      ov.stats.маркеров = L.length;
    },
    // кадры нужны, пока есть показанный маркер (мигание кадров, гашение)
    busy: (ov) => !!(ov._mkVis && ov._mkVis.size),
    anim: (ov, now) => {
      const V = ov._mkVis; if (!V || !V.size) return 0;
      const tone = ov.e.dom && ov.e.dom.theme === 'light' ? 'b' : 'w';
      let w = 0;
      for (const s of V) { const A = ov.assets[ov.asset[s]]; if (A && A.type === 'marker') w += animOne(ov, s, A, now, tone); }
      return w;
    },
    hit: (ov, s, A, sx, sy, best, m) => {
      const st = ov._mkA && ov._mkA[s]; if (!st || !st.v || !(st.op * (st.opC == null ? st.opI : st.opC) > 0.5)) return best;
      const g = geomOf(A, st, GQ), c = Math.cos(st.a), sn = Math.sin(st.a), tx = sx - st.x, ty = sy - st.y;
      const lx = (c * tx + sn * ty) / st.k, ly = (-sn * tx + c * ty) / st.k, mm = m / st.k;
      let inside = lx >= -A.pivot[0] * g.W - mm && lx <= (1 - A.pivot[0]) * g.W + mm && ly >= -A.pivot[1] * g.H - mm && ly <= (1 - A.pivot[1]) * g.H + mm;
      if (!inside && st.tipOn && st.tipW > 0) {
        const vx = lx - g.ax, vy = ly - g.ay, cd = Math.cos(g.da), sd = Math.sin(g.da);
        const x2 = cd * vx + sd * vy, y2 = -sd * vx + cd * vy;
        inside = x2 >= A.textGap - mm && x2 <= A.textGap + st.tipW + mm && Math.abs(y2) <= st.tipH / 2 + mm;
      }
      return inside && (!best || best.dist > 0) ? { h: ov._handle(s), part: 0, dist: 0 } : best;
    },
    // над приоритетной: повёрнутая рамка картинки (как нарисована) пересекает прямоугольник ноды или лежит в нём
    overPriority: (ov, s, A, P) => {
      const st = ov._mkA && ov._mkA[s]; if (!st || !st.v) return false;
      const g = geomOf(A, st, GQ), c = Math.cos(st.a) * st.k, sn = Math.sin(st.a) * st.k, Q = ov._mkQ || (ov._mkQ = new Float32Array(10));
      const xs = [-A.pivot[0] * g.W, (1 - A.pivot[0]) * g.W], ys = [-A.pivot[1] * g.H, (1 - A.pivot[1]) * g.H], ord = [0, 0, 1, 0, 1, 1, 0, 1, 0, 0];
      for (let k = 0; k < 5; k++) { const lx = xs[ord[2 * k]], ly = ys[ord[2 * k + 1]]; Q[2 * k] = st.x + c * lx - sn * ly; Q[2 * k + 1] = st.y + sn * lx + c * ly; }
      const r = P.r, rcx = (r[0] + r[2]) / 2, rcy = (r[1] + r[3]) / 2, PIP = Graph.OverlayGeom.pointInPoly;
      // рамка внутри ноды (центр рамки в ноде) | кромки пересекаются | нода внутри рамки (центр ноды в рамке)
      const quadHit = () => { const cx = (Q[0] + Q[4]) / 2, cy = (Q[1] + Q[5]) / 2;
        return (cx >= r[0] && cx <= r[2] && cy >= r[1] && cy <= r[3]) || ov._polyOverPrio(Q, 5, P, false, false) || PIP(rcx, rcy, Q, 4); };
      if (quadHit()) return true;
      // ТУЛТИП, ВКЛЮЧЁННЫЙ НАПОСТОЯНКУ (решение автора 09.10.2026), — тоже часть маркера: его рамка в том же кадре маркера
      if (st.o.tooltip !== 'on' || !st.tipOn || !(st.tipW > 0)) return false;
      const cd = Math.cos(g.da), sd = Math.sin(g.da), x0 = A.textGap, x1 = A.textGap + st.tipW, hh = st.tipH / 2;
      const tx = [x0, x1, x1, x0, x0], ty = [-hh, -hh, hh, hh, -hh];
      for (let q = 0; q < 5; q++) { const lx = g.ax + cd * tx[q] - sd * ty[q], ly = g.ay + sd * tx[q] + cd * ty[q]; Q[2 * q] = st.x + c * lx - sn * ly; Q[2 * q + 1] = st.y + sn * lx + c * ly; }
      return quadHit();
    },
    click: (ov, s) => {
      const st = ov._mkA[s], e = ov.e;
      e._emitCameraUser && e._emitCameraUser('fly', null);   // Д-28: перелёт по щелчку человека
      if (st.tk === 'body') e.flyTo([ov.bA[s]]);
      else if (st.tk === 'world') e.flyToPoint(ov.wx[s], ov.wy[s]);
      else e.flyTo(null);
    },
    release: (ov, s) => release(ov, s),
    reset: (ov, s) => { const st = ov._mkA && ov._mkA[s]; if (st) { release(ov, s); st.has = false; st.op = 0; st.opT = 0; st.edge = false; st.o = null; st.tk = ''; } },
    detach: (ov) => { ov._mkPool = null; if (ov._mkVis) ov._mkVis.clear(); for (const A of ov.assets) if (A && A.type === 'marker') A.warm = null; }
  });
})();
