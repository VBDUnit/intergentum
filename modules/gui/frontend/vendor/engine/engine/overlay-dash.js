// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* R26 · ШТРИХОВАЯ ЛИНИЯ — второй вид линии слоя оверлея.

   Не составной спрайт и не трансформируемый див: траектория — вектор (кубическая Безье между концами, выход из ноды
   перпендикулярно её кромке, ручка «изгиб»), по ней раскладываются штрихи — каждый отдельный элемент, поворот +
   растяжение вдоль своих осей (без перекоса, толщина ровная). Три слоя — три неподвижных экранных контейнера, общие
   для всех линий: ТЕНИ (снизу) → ЛИНИИ → СВЕЧЕНИЕ (сверху).

   3D (решение автора): у каждой точки траектории есть высота z над плоскостью графа — арка 4·t·(1−t) по длине дуги.
   Камера над плоскостью на D = D₀/s; ζ = f·z·s (f = z_max/D₀ — «высота» стиля), увеличение проекции m = 1/(1−ζ).
   Отсюда всё сразу, без отдельных правил:
     • положение — проекция от центра экрана: P' = C + (P − C)·m (параллакс; на отдалении m → 1);
     • размер — штрихи раскладываются равными периодами в ПЛОСКОСТИ, а проецируются концы каждого — длина, зазор и
       толщина в середине растут в m раз;
     • расфокус — фокус на плоскости графа; доля размытия b = min(1, (m − 1)/blurM) → кадр штриха (0 — чёткий);
     • прозрачность — × (1 − drop·b), в пике (drop = 0.5) вдвое.
   Тень — те же периоды в плоскости (z = 0): одинаковые штрихи, свой кадр размытия и прозрачность, без параллакса.
   Свечение — ВОЛНЫ (решение автора 08.10.2026): ov.glow(h, {dir}) пускает волну по линии в любую сторону; волн на
   линии сколько угодно, они СКЛАДЫВАЮТСЯ. У каждого штриха один спрайт свечения (светлый тон, самый размытый кадр,
   поверх штриха, независимо от темы); его прозрачность — сумма вкладов всех живых волн в позиции штриха, зажатая в 1.
   Эффектов (blur/shadow) нет — только выбор готового кадра.

   ТИП 'dash' (реформа 09.10.2026): регистрируется в реестре ядра (Overlay.defineType). Слои — общие слои ядра
   shadow / main / glow / arrow, тёплый кэш — слой warm; потолок над нодами (_cover) и бюджет (_bd/_bud) — сервисы ядра,
   сюда только сдаётся спрос и читается решение. Состояние линии на слоте — _dstA[s]; при выдаче слота заново — reset.
*/
(function () {
  const R26 = (window.R26 = window.R26 || {});
  if (R26.__loaded_overlay_dash) { console.warn('[R26] модуль overlay-dash: повторное исполнение подавлено (П-1)'); return; }
  R26.__loaded_overlay_dash = 1;
  const O = R26.Overlay; if (!O) { console.error('[R26] overlay-dash: нужен overlay.js'); return; }
  const P = O.prototype;
  const num = (v, d) => (typeof v === 'number' && v === v ? v : d);
  const NS = 48;   // точек траектории

  // СТИЛЬ (план §14): json — описание кадров (line-d.json); opts — ритм, 3D, тень, свечение, изгиб.
  P.defineDashStyle = function (name, json, opts) {
    opts = opts || {};
    const i = this._assetIndex(name);
    // АТЛАСЫ (07.10.2026, жалоба автора на ~10 с до первой линии): 30 кадров одного уровня и тона — один лист 6×5 ячеек,
    // всего 8 файлов вместо 240. Кадр k — ячейка (k % cols, k / cols).
    const atlas = json.atlas.map((L) => ({ lod: L.lod, W: L.cell[0], H: L.cell[1], AW: L.size[0], AH: L.size[1], cols: L.cols, src: L.src, ok: {} })).sort((a, b) => a.lod - b.lod);
    const FN = json.count | 0;
    // СТРЕЛКА (07.10.2026): один кадр, всегда чёткий (концы линии всегда в фокусе), свои уровни текстур
    const arrow = json.arrow ? { F: 1, flow: true, upright: false, frame: json.arrow.frame, atlas: json.arrow.atlas.map((L) => ({ lod: L.lod, W: L.cell[0], H: L.cell[1], AW: L.size[0], AH: L.size[1], cols: L.cols, src: L.src, ok: {} })).sort((a, b) => a.lod - b.lod) } : null;
    // НАПРАВЛЕННЫЕ ШТРИХИ (решение автора 08.10.2026): торцы штриха намекают на поток. 'one' — штрих смотрит вправо (+x
    // кадра = от конца A к концу B), для обратного потока поворот на 180°; 'two' — в обе стороны. Только кадры 0..N−1
    // (N = 11): дальше размытие стирает разницу торцов — берутся общие кадры. Выбор по стрелкам линии: только B → 'one',
    // только A → 'one' + 180°, обе → 'two', нет → общий штрих.
    const sortA = (a) => a.sort((x, y) => x.lod - y.lod);
    const dir = json.dir ? { N: json.dir.count | 0, one: sortA(json.dir.one.atlas.map((L) => ({ lod: L.lod, W: L.cell[0], H: L.cell[1], AW: L.size[0], AH: L.size[1], cols: L.cols, src: L.src, ok: {} }))), two: sortA(json.dir.two.atlas.map((L) => ({ lod: L.lod, W: L.cell[0], H: L.cell[1], AW: L.size[0], AH: L.size[1], cols: L.cols, src: L.src, ok: {} }))) } : null;
    let allAtlas = arrow ? atlas.concat(arrow.atlas) : atlas;
    if (dir) allAtlas = allAtlas.concat(dir.one, dir.two);
    const S = {
      name, ready: true, type: 'dash', atlas, arrow, dir, allAtlas, F: FN, fsize: json.frame.size, core: json.frame.core,
      // ритм (решение автора 07.10.2026, нагрузка): зазор = штрих, штрих ×1.5 к прежнему → период 79 мировых
      // (07.10.2026, автор: штрих и зазор короче в 1.5 раза) период 79 → 52.7
      // (08.10.2026, автор) штрих 20 + зазор 20 → период 40; полоса гистерезиса — те же доли периода (0.63…1.57)
      dashGap: num(opts.dashGap, 1), pxPerDash: num(opts.pxPerDash, 40), perMin: num(opts.perMin, 25.3), perMax: num(opts.perMax, 62.8),
      minDash: num(opts.minDash, 4), maxDash: num(opts.maxDash, 100),
      // ЭКРАННЫЕ КАПЫ МЕЛОЧИ (решение автора 08.10.2026): на далёкой мелкой линии штрих не короче minDashPx и линия не
      // тоньше minThickPx на экране — у самого мелкого конца. Ниже порога штрих и зазор растут пропорционально (штрихов
      // меньше), толщина — до порога. Дёргается при зуме — на мелком это уместно (меньше микродивов, нет муара).
      overPad: num(opts.overPad, 1.5),
      unfoldFrame: num(opts.unfoldFrame, 10),   // кадр размытия, на котором раскукоживание торцевых штрихов полное   // полоса перехода «над нодой» — в длинах штриха на экране
      minDashPx: num(opts.minDashPx, 3), minThickPx: num(opts.minThickPx, 1),
      curvature: num(opts.curvature, 0.08),   // прогиб дуги в плоскости, доля |AB| (тень и основа линии)
      have: { w: 0, b: 0 }, need: { w: 0, b: 0 },
      // ВЫСОТА АРКИ (решение автора 07.10.2026): z = heightK · длина линии в своём мире, зажата в [zMin, zMax] (свои мировые
      // единицы — во вложенной комнате всё ×w). Камера над плоскостью на camD/scale мировых единиц.
      heightK: num(opts.heightK, 0.2), zMin: num(opts.zMin, 10), zMax: num(opts.zMax, 2000), camD: num(opts.camD, 1000), fsCap: num(opts.fsCap, 0.99), blurM: num(opts.blurM, 0.5), drop: num(opts.drop, 0.5),
      // тень (решение автора 08.10.2026): светлая тема 10 %, тёмная 20 %
      // (08.10.2026, автор) тёмная 29 %, кадр размытия 18; светлая 20 %
      shadow: Object.assign({ frame: 18, opacityLight: 0.20, opacityDark: 0.29 }, opts.shadow || {}),
      // волна свечения: peak — яркость гребня, ms — пробег по всей линии, width — полуширина гребня (доля длины линии)
      // (08.10.2026, автор: колокол; пробег 900 мс, пик 100 %) width — σ гауссианы в долях длины, sigmaPer — σ не меньше стольких
      // периодов пунктира (на коротких линиях колокол накрывает несколько штрихов, а не мигает по одному)
      // Все поля — умолчания стиля; любое переопределяется в opts.glow стиля или в ov.glow(h, {...}) на отдельную волну.
      // frame (кадр размытия спрайта свечения) и scale (во сколько раз спрайт больше штриха) — свойства стиля, не волны:
      // спрайт у штриха один, яркость — сумма всех волн.
      // tail (08.10.2026, автор: встречные волны читаются как разворот) — хвост кометы: отношение ширины колокола СЗАДИ к
      // ширине СПЕРЕДИ по ходу волны; 1 — симметричный колокол, 3 — крутой фронт и длинный хвост. Общая ширина та же.
      glow: Object.assign({ frame: FN - 1, peak: 1, ms: 900, width: 0.12, sigmaPer: 1.2, scale: 2, arrowThick: 2.5, tail: 1 }, opts.glow || {}),
      // общие с линиями-спрайтами поля (концы, клик, толщина)
      hitPx: num(opts.hitPx, 6), bleedPx: num(opts.bleedPx, 40), minLenPx: num(opts.minLenPx, 80), insetK: num(opts.insetK, 1),
      parts: [], joints: [], points: {}, maxLod: 0
    };
    // предзагрузка и декодирование всех кадров (без мигания на смене кадра/уровня)
    for (const L of allAtlas) L.src = R26.assetUrl(this.cfg, L.src);   // cfg.assetsBase — один раз, при определении
    for (const L of allAtlas) for (const tone in L.src) S.need[tone]++;
    for (const L of allAtlas) for (const tone in L.src) {
      // готовность — по ПЕРВОМУ из сигналов: onload или decode(). Только decode() нельзя: в скрытом/неотрисованном
      // документе он висит бесконечно (замер верификатора 07.10.2026 — картинки загружены, линий нет).
      const im = new Image(); (L.img || (L.img = {}))[tone] = im;
      const done = () => { if (L.ok[tone]) return; L.ok[tone] = true; S.have[tone]++; if (this.e.wakeUpDude) this.e.wakeUpDude(); };
      im.onload = done;
      im.src = L.src[tone];
      if (im.complete && im.naturalWidth) done();
      if (im.decode) im.decode().then(done, () => {});
    }
    this.assets[i] = S;
    if (this.e.wakeUpDude) this.e.wakeUpDude();
    return i;
  };
  // ── НАКОНЕЧНИКИ (Д-16, 12.10.2026) — отдельно от стиля, подходят к любому штриховому стилю ──
  // json — тот же формат, что секция arrow атласа стиля: { frame: { size: [w, h], core: { p0, p1, thick } },
  //   atlas: [{ lod, cell: [w, h], size: [W, H], cols, src: { w, b } }] }; core p0 → p1 — от ОСТРИЯ (у конца линии) к хвосту,
  //   thick — толщина линии в px кадра (масштаб наконечника = толщина линии у конца / thick).
  // opts.upright — стоит прямо (не поворачивается по линии; центр — на середине core); opts.flow — направляет штрихи (по
  //   умолчанию: поворачиваемый — да, прямой — нет). Объявить можно до или после линий, которые на него ссылаются.
  P.defineHead = function (name, json, opts) {
    opts = opts || {};
    const k = this._headIdx(name); if (k <= 0) { console.warn('[R26] оверлей.defineHead: имя', name, 'занято'); return -1; }
    const atlas = json.atlas.map((L) => ({ lod: L.lod, W: L.cell[0], H: L.cell[1], AW: L.size[0], AH: L.size[1], cols: L.cols || 1, src: L.src, ok: {} })).sort((a, b) => a.lod - b.lod);
    const upright = !!opts.upright;
    const H = { name, F: 1, frame: json.frame, atlas, allAtlas: atlas, upright, flow: opts.flow != null ? !!opts.flow : !upright, glow: opts.glow != null ? !!opts.glow : !upright, ready: true };
    for (const L of atlas) {
      L.src = R26.assetUrl(this.cfg, L.src);
      for (const tone in L.src) {
        const im = new Image(); (L.img || (L.img = {}))[tone] = im;
        const done = () => { if (L.ok[tone]) return; L.ok[tone] = true; if (this.e.wakeUpDude) this.e.wakeUpDude(); };
        im.onload = done; im.src = L.src[tone];
        if (im.complete && im.naturalWidth) done();
        if (im.decode) im.decode().then(done, () => {});
      }
    }
    this._heads[k] = H;
    if (this.e.wakeUpDude) this.e.wakeUpDude();
    return k;
  };
  P.loadHead = function (name, url, opts) {
    this._headIdx(name);
    url = R26.assetUrl(this.cfg, url);
    return fetch(url).then((r) => { if (!r.ok) throw new Error(url + ': ' + r.status); return r.json(); })
      .then((json) => this.defineHead(name, json, opts))
      .catch((e) => { console.error('[R26] оверлей: наконечник «' + name + '» не загружен:', e); throw e; });
  };
  // наконечник конца: −1 — нет; 0 — стрелка стиля (если у стиля она есть); ≥ 1 — свой (ещё не объявлен — нет)
  P._headOf = function (A, k) { if (k < 0) return null; if (k === 0) return A.arrow || null; const H = this._heads && this._heads[k]; return H || null; };
  P.loadDashStyle = function (name, url, opts) {
    this._assetIndex(name);
    url = R26.assetUrl(this.cfg, url);
    return fetch(url).then((r) => { if (!r.ok) throw new Error(url + ': ' + r.status); return r.json(); })
      .then((json) => this.defineDashStyle(name, json, opts))
      .catch((e) => { console.error('[R26] оверлей: стиль «' + name + '» не загружен:', e); throw e; });
  };
  // ВОЛНА СВЕЧЕНИЯ: o.dir — 'forward' | 1 (от from к to, по умолчанию) или 'back' | −1; o.ms, o.peak, o.width — поверх стиля.
  // Волны не заменяют друг друга — добавляются в список линии и складываются.
  P.glow = function (h, o) {
    const s = this._slot(h); if (s < 0) return false;
    // Д-43: связь нарисована наконечниками на родословной — блик бежит по рёбрам пути (вместо волны по штрихам)
    if (this.cfg.lineageHeads && this.lgN[s] > 0) {
      if (this.cfg.lineageGlow === false) return false;
      const A0 = this.assets[this.asset[s]], ms = num(o && o.ms, num(A0 && A0.glow && A0.glow.ms, 900));
      (this._lgPulses || (this._lgPulses = [])).push({ s, g: this.slotGen[s], t0: this._now(), dur: Math.max(0.05, ms / 1000), dir: o && (o.dir === 'back' || o.dir === -1) ? -1 : 1, rec: null });
      if (this.e.wakeUpDude) this.e.wakeUpDude();
      return true;
    }
    const A = this.assets[this.asset[s]], G0 = A && A.glow ? A.glow : {}, st = this._dst(s);
    o = o || {};
    const dir = o.dir === 'back' || o.dir === -1 ? -1 : 1;
    st.waves.push({ t0: this._now(), dur: Math.max(0.01, num(o.ms, num(G0.ms, 900)) / 1000), peak: num(o.peak, num(G0.peak, 1)), w: Math.max(0.001, num(o.width, num(G0.width, 0.12))),
      sp: Math.max(0, num(o.sigmaPer, num(G0.sigmaPer, 1.2))), tl: Math.max(0.1, num(o.tail, num(G0.tail, 1))), dir });
    if (this.e.wakeUpDude) this.e.wakeUpDude();
    return true;
  };
  // спрайт свечения крупнее штриха в k раз — масштаб вокруг центра кадра (fw/2, fh/2): M' = M · S
  const GM = new Float32Array(6);
  function glowMat(m, k, fw, fh) {
    if (!(k > 0) || k === 1) return m;
    const cx = fw / 2 * (1 - k), cy = fh / 2 * (1 - k);
    GM[0] = m[0] * k; GM[1] = m[1] * k; GM[2] = m[2] * k; GM[3] = m[3] * k;
    GM[4] = m[4] + m[0] * cx + m[2] * cy; GM[5] = m[5] + m[1] * cx + m[3] * cy;
    return GM;
  }
  // ПОВОРОТ ВОЛНОЙ (светлая тема, решение автора 08.10.2026): вклад волны в штрих — доля пройденного колокола (интеграл
  // гауссианы, 0 → 1, пока гребень проходит штрих) × 180°. Волны складываются; сумма берётся по модулю 180° — спрайт
  // штриха симметричный, 180° ≡ 0 (это и есть «дошёл до 180 — резко в 0»; модуль вместо зажима: при наложении волн и
  // смерти первой угол не отскакивает назад). Отжившая волна даёт ровно 180 ≡ 0 — снятие не видно.
  function erf(x) { const sg = x < 0 ? -1 : 1; x = Math.abs(x); const t = 1 / (1 + 0.3275911 * x);
    return sg * (1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.exp(-x * x)); }
  function waveTurn(W, now, u, perU) {
    let sum = 0;
    for (let k = 0; k < W.length; k++) {
      const v = W[k], p = (now - v.t0) / v.dur; if (p < 0 || p > 1) continue;
      const sMin = v.sp * perU, sg = v.w > sMin ? v.w : sMin, c = -3 * sg + p * (1 + 6 * sg), x = (v.dir > 0 ? u : 1 - u);
      sum += 0.5 * (1 + erf((c - x) / (sg * Math.SQRT2)));
    }
    return Math.PI * (sum - Math.floor(sum));
  }
  // поворот экранной матрицы штриха на угол a вокруг его центра (cx, cy): M' = R·M, сдвиг — R·(t − c) + c
  const RM = new Float32Array(6);
  // + равномерный масштаб k вокруг того же центра: M' = k·R·M
  function xfMat(m, a, k, cx, cy) {
    if (!a && k === 1) return m;
    const c = Math.cos(a) * k, s = Math.sin(a) * k, tx = m[4] - cx, ty = m[5] - cy;
    RM[0] = c * m[0] - s * m[1]; RM[1] = s * m[0] + c * m[1]; RM[2] = c * m[2] - s * m[3]; RM[3] = s * m[2] + c * m[3];
    RM[4] = c * tx - s * ty + cx; RM[5] = s * tx + c * ty + cy;
    return RM;
  }
  // РАЗДУВАНИЕ С ОТДЕЛЬНОЙ ТОЛЩИНОЙ (решение автора 09.10.2026): равномерное ×k удваивает и толщину, но штрих
  // 20×1.5 px растёт на 20 px в длину и на 1.5 px в толщину — глазу видна только длина. Поэтому вдоль оси штриха
  // (ux, uy) — kL, поперёк — kT, вокруг центра: S = kT·I + (kL − kT)·u·uᵀ; затем поворот a. M' = R·S·M.
  const SM = new Float32Array(6);
  function xfMat2(m, a, kL, kT, ux, uy, cx, cy) {
    if (kL === kT) return xfMat(m, a, kL, cx, cy);
    const d = kL - kT, s00 = kT + d * ux * ux, s01 = d * ux * uy, s11 = kT + d * uy * uy;
    const c = Math.cos(a), sn = Math.sin(a), r00 = c * s00 - sn * s01, r01 = c * s01 - sn * s11, r10 = sn * s00 + c * s01, r11 = sn * s01 + c * s11;
    const tx = m[4] - cx, ty = m[5] - cy;
    SM[0] = r00 * m[0] + r01 * m[1]; SM[1] = r10 * m[0] + r11 * m[1]; SM[2] = r00 * m[2] + r01 * m[3]; SM[3] = r10 * m[2] + r11 * m[3];
    SM[4] = r00 * tx + r01 * ty + cx; SM[5] = r10 * tx + r11 * ty + cy;
    return SM;
  }
  // сумма вкладов волн в точке u ∈ [0,1] вдоль линии (u — доля длины «в своём мире»). Колокол — гауссиана
  // exp(−x²/2σ²), σ = max(width, sMin) (sMin — от периода пунктира этой линии); центр бежит плавно от −3σ до 1+3σ,
  // так что колокол въезжает и выезжает целиком. Яркость каждого штриха — непрерывная функция времени.
  function waveSum(W, now, u, perU) {
    let sum = 0;
    for (let k = 0; k < W.length; k++) {
      const v = W[k], p = (now - v.t0) / v.dur; if (p < 0 || p > 1) continue;
      // комета: σ спереди sf, сзади sb, sf + sb = 2σ; центр — от −3·sf (фронт ещё не въехал) до 1 + 3·sb (хвост целиком уехал)
      const sMin = v.sp * perU, sg = v.w > sMin ? v.w : sMin, tl = v.tl || 1, sf = 2 * sg / (1 + tl), sb = sf * tl;
      const c = -3 * sf + p * (1 + 3 * sf + 3 * sb), x = (v.dir > 0 ? u : 1 - u) - c, sx = x > 0 ? sf : sb;
      sum += v.peak * Math.exp(-x * x / (2 * sx * sx));
    }
    return sum > 1 ? 1 : sum;
  }
  P._dst = function (s) {
    const d = this._dstA || (this._dstA = []);
    return d[s] || (d[s] = { sh: [], mn: [], gl: [], ar: [], poly: new Float32Array(2 * NS), waves: [] });
  };
  // элементы штриховых линий: слой ядра по ключу состояния (sh/mn/gl/ar) и свои пулы на каждый слой
  const LK = { sh: 'shadow', mn: 'main', gl: 'glow', ar: 'arrow' };
  P._dashPools = function () { return this._dpool || (this._dpool = { sh: [], mn: [], gl: [], ar: [] }); };
  // ТЁПЛЫЙ КЭШ КАДРОВ (жалоба автора 07.10.2026: при каждом приближении размытые штрихи «прогружались» заново). Браузер
  // держит раскодированную картинку, пока она ОТРИСОВЫВАЕТСЯ; кадр, не показанный какое-то время, выгружается и при
  // следующем появлении штрих пустует, пока картинка снова декодируется. Аналог BitmapCache: каждый кадр каждого уровня
  // и тона постоянно лежит в DOM одним элементом 1×1 px с прозрачностью 0.01 в углу слоя — всегда отрисован, всегда
  // в памяти; штрихи показывают ту же картинку, повторного декодирования нет.
  P._dashWarm = function (A) {
    if (A.warm && A.warm.parentNode === this.layers.warm) return;
    const box = document.createElement('div');
    box.style.cssText = 'position:absolute;left:0;top:0;width:1px;height:1px;overflow:hidden;opacity:0.01;pointer-events:none;';
    for (const L of A.allAtlas) for (const tone in L.src) {
      const d = document.createElement('div');
      d.style.cssText = 'position:absolute;left:0;top:0;width:' + L.AW + 'px;height:' + L.AH + 'px;transform-origin:0 0;transform:scale(' + (1 / L.AW) + ',' + (1 / L.AH) + ');background-size:100% 100%;background-image:url("' + L.src[tone] + '");';
      box.appendChild(d);
    }
    this.layers.warm.appendChild(box);
    A.warm = box;
  };
  P._dashRelease = function (s, from) {
    const st = this._dstA && this._dstA[s]; if (!st) return;
    const pool = this._dashPools();
    for (const k of ['sh', 'mn', 'gl', 'ar']) {
      const arr = st[k], f = from && from[k] != null ? from[k] : 0;
      for (let j = f; j < arr.length; j++) { arr[j].el.style.display = 'none'; pool[k].push(arr[j]); }
      arr.length = Math.min(arr.length, f);
    }
  };
  P._dashEl = function (st, k, j) {
    let r = st[k][j];
    if (!r) {
      r = this._dashPools()[k].pop();
      if (!r) {
        const el = document.createElement('div');
        el.style.cssText = 'position:absolute;left:0;top:0;transform-origin:0 0;background-repeat:no-repeat;pointer-events:none;';
        this.layers[LK[k]].appendChild(el);
        r = { el, tr: '', bg: '', sz: '', ps: '', op: '' };
      }
      r.el.style.display = '';
      st[k][j] = r;
    }
    return r;
  };

  // нормаль кромки скруглённого прямоугольника в точке (наружу)
  function edgeNormal(rc, rad, px, py, out) {
    const x0 = rc[0], y0 = rc[1], x1 = rc[2], y1 = rc[3];
    for (let c = 0; c < 4; c++) {
      const r = rad[c]; if (!(r > 0.5)) continue;
      const sx = c === 0 || c === 3 ? 1 : -1, sy = c < 2 ? 1 : -1;
      const cx = (sx > 0 ? x0 : x1) + sx * r, cy = (sy > 0 ? y0 : y1) + sy * r;
      if ((px - cx) * sx <= 0 && (py - cy) * sy <= 0) {
        let dx = px - cx, dy = py - cy, l = Math.hypot(dx, dy);
        if (!(l > 1e-6)) { dx = -sx; dy = -sy; l = Math.SQRT2; }
        out[0] = dx / l; out[1] = dy / l; return out;
      }
    }
    const d0 = Math.abs(px - x0), d1 = Math.abs(x1 - px), d2 = Math.abs(py - y0), d3 = Math.abs(y1 - py), m = Math.min(d0, d1, d2, d3);
    out[0] = m === d0 ? -1 : m === d1 ? 1 : 0; out[1] = m === d0 || m === d1 ? 0 : (m === d2 ? -1 : 1);
    return out;
  }

  // бюджет элементов и потолок над нодами — сервисы ядра (overlay.js: _bd/_bud, _cover)
  const HB = O.BUDGET_BINS;
  // ── КАДР ЭКЗЕМПЛЯРА: геометрия + запись. 1 — нарисован, 0 — нечего, −1 — сирота ──
  P._dashFrame = function (s, A, ctx, op) {
    const u = ctx.u, cam = ctx.cam, tone = ctx.tone, now = ctx.now;
    // общий множитель всех штриховых линий (HUD «линии», cfg.overlayDashOpacity) — к прозрачности экземпляра
    op *= this.cfg.overlayDashOpacity == null ? 1 : +this.cfg.overlayDashOpacity;
    // ЗАГРУЗКА (жалоба автора: штрихи появлялись по одному): линия не рисуется, пока не декодированы ВСЕ кадры её тона и
    // тёмного тона тени — появляется целиком.
    if (A.have[tone] < A.need[tone] || A.have.b < A.need.b || A.have.w < A.need.w) return 0;   // w — ещё и свечение
    this._dashWarm(A);
    ctx.cullPad = dashCullPad;
    const T = this._ends(s, A, ctx);
    ctx.cullPad = null;
    if (!(T > 0)) { const st0 = this._dstA && this._dstA[s]; if (st0 && st0.hv) st0.hv.fill(0); return T; }   // не нарисована — не кликабельна
    const cp = this._E.cp;
    const Ax = cp[0], Ay = cp[1], Bx = cp[2], By = cp[3], dl = Math.hypot(Bx - Ax, By - Ay);
    op *= this._E.nodeOp;
    // ТРАЕКТОРИЯ В ПЛОСКОСТИ (07.10.2026): пологая дуга-парабола, прогиб curvature·|AB| поперёк AB. Сторона прогиба — по
    // порядку id нод (детерминированно, не зависит от зума и камеры). Прежняя Безье с выходом ⊥ кромке скакала: на углу
    // ноды нормаль кромки разворачивается на 90°. Объёмный изгиб «от центра экрана» даёт проекция 3D ниже.
    const pl = this._pl || (this._pl = new Float32Array(2 * NS)), arc = this._arc || (this._arc = new Float32Array(NS));
    const sgn = this.bA[s] < this.bB[s] ? 1 : -1, bow = 2 * A.curvature * sgn;   // вершина квадратичной Безье = ½ контрольного смещения
    const cx = (Ax + Bx) / 2 - (By - Ay) * bow, cy = (Ay + By) / 2 + (Bx - Ax) * bow;
    for (let i = 0; i < NS; i++) {
      const t = i / (NS - 1), m1 = 1 - t, a = m1 * m1, b = 2 * m1 * t, d = t * t;
      pl[2 * i] = a * Ax + b * cx + d * Bx; pl[2 * i + 1] = a * Ay + b * cy + d * By;
      arc[i] = i ? arc[i - 1] + Math.hypot(pl[2 * i] - pl[2 * i - 2], pl[2 * i + 1] - pl[2 * i - 1]) : 0;
    }
    const L = arc[NS - 1]; if (!(L > 2)) { const st0 = this._dstA && this._dstA[s]; if (st0 && st0.hv) st0.hv.fill(0); return 0; }
    const Cx = cam.vw / 2, Cy = cam.vh / 2, cap = A.fsCap;
    // ВЛОЖЕННОСТЬ (решение автора 07.10.2026): во вложенной комнате всё меньше в её мировой масштаб w (на уровень ×½).
    // w(t) — лерп мировых масштабов концевых нод вдоль линии; на него умножаются высота z (расфокус и параллакс у
    // вложенного конца начинаются вдвое позже) и толщина штриха (тоньше, длина та же). Связь двух нод одного уровня — w
    // постоянный; разных — плавный переход от конца к концу.
    // МИР ШТРИХА (решение автора 07.10.2026, уточнение): уровень вложенности точки линии — дробный, ЛЕРП уровней концов;
    // её масштаб w(t) = 2^−уровень = wA^(1−t)·wB^t. Всё у штриха — длина, зазор, толщина, высота z (→ параллакс и
    // расфокус), стрелка — задано в единицах СВОЕГО мира, т.е. × w(t). Раскладка — равными периодами в «своей» длине
    // Λ(t) = ∫ ds/w: у внешнего конца штрихи длинные и редкие, к вложенному учащаются, укорачиваются, тоньшают.
    // Для w = степень двойки Λ и обратная к ней — точные формулы. Связь двух нод уровня 10 — та же линия уровня 0, ×1/1024.
    const wA = Math.max(1e-12, R26.math.getWorldScale(u, this.bA[s])), wB = Math.max(1e-12, this._wsB(u, s));
    const lr = Math.log(wA / wB), flat = Math.abs(lr) < 1e-6;
    const wOf = (t) => (flat ? wA : wA * Math.exp(-lr * t));
    const wMin = Math.min(wA, wB);
    let T1 = T / wMin;   // толщина на экране при w = 1 (T посчитан по меньшему w)
    if (T < A.minThickPx) T1 = A.minThickPx / wMin;   // кап толщины: мелкий конец не тоньше minThickPx
    const Lw = L / cam.scale;            // длина траектории в мировых единицах уровня 0
    const lamOf = (t) => (flat ? Lw * t / wA : Lw / wA * (Math.exp(lr * t) - 1) / lr);
    const tOf = (lam) => { const t = flat ? lam * wA / Lw : Math.log(1 + lam * wA * lr / Lw) / lr; return t < 0 ? 0 : (t > 1 ? 1 : t); };
    const Ltot = lamOf(1);   // длина «в своём мире»: не зависит ни от зума, ни от пана, ни от вложенности целиком
    // высота стиля × коэффициент линии (heightMul, 1 — как у стиля); 0 — плоская. Зажим [zMin, zMax] — тоже × коэффициент
    const hm = this.heightMul[s] === this.heightMul[s] ? this.heightMul[s] : 1;
    let zOwn = A.heightK * Ltot; zOwn = zOwn < A.zMin ? A.zMin : (zOwn > A.zMax ? A.zMax : zOwn); zOwn *= hm;
    const fs0 = zOwn * cam.scale / A.camD;
    const mOf = (t) => { let z = fs0 * wOf(t) * 4 * t * (1 - t); if (z > cap) z = cap; return 1 / (1 - z); };
    const OPMIN = 1 / 255;   // решение автора: штрих прозрачнее 1/255 не рисуется
    // точка плоскости по длине дуги (монотонный проход)
    let seg = 0;
    const at = (a, out) => {
      if (a <= 0) { out[0] = pl[0]; out[1] = pl[1]; return out; }
      while (seg < NS - 2 && arc[seg + 1] < a) seg++;
      const l = arc[seg + 1] - arc[seg], f = l > 0 ? (a - arc[seg]) / l : 0;
      out[0] = pl[2 * seg] + (pl[2 * seg + 2] - pl[2 * seg]) * f; out[1] = pl[2 * seg + 1] + (pl[2 * seg + 3] - pl[2 * seg + 1]) * f;
      return out;
    };
    // ломаная для клика и AABB — спроецированная
    const st = this._dst(s), poly = st.poly;
    // Д-37: геометрия линии в МИРЕ для ov.lineGeom / ov.scaleForBlur — концы, прогиб, высота «своего мира», масштабы концов.
    // Восемь чисел на нарисованную линию за кадр; кривую по ним крючок geom восстанавливает сам (квадратичная Безье
    // переносится в мир той же формулой — преобразование экран ↔ мир линейное).
    { const g = st.geo || (st.geo = new Float64Array(8)), k = cam.scale;
      g[0] = cam.x + Ax / k; g[1] = cam.y + Ay / k; g[2] = cam.x + Bx / k; g[3] = cam.y + By / k;
      g[4] = bow; g[5] = zOwn; g[6] = wA; g[7] = lr; }
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity, mMax = 1;
    // КЛИКАБЕЛЬНОСТЬ ПО ВИДИМОСТИ (решение автора 08.10.2026): точка ломаной кликабельна, если штрих в этом месте не
    // прозрачнее clickMinOp (0.5) — та же формула прозрачности, что у штриха (расфокус, падение за самым размытым кадром).
    const hv = st.hv || (st.hv = new Uint8Array(NS)), cMin = A.clickMinOp == null ? 0.5 : A.clickMinOp;
    const opC = op / (ctx.prioM > 0 ? ctx.prioM : 1);   // порог клика — без притушивания над приоритетной
    const opCdraw = opC;
    for (let i = 0; i < NS; i++) {
      const m = mOf(arc[i] / L); if (m > mMax) mMax = m;
      { let b = (m - 1) / A.blurM; if (b < 0) b = 0; const bc = b > 1 ? 1 : b; hv[i] = opC * (1 - A.drop * bc) * (b > 1 ? 1 / b : 1) >= cMin ? 1 : 0; }
      const ti = arc[i] / L, x = Cx + (Ax + (Bx - Ax) * ti - Cx) * m, y = Cy + (Ay + (By - Ay) * ti - Cy) * m;
      poly[2 * i] = x; poly[2 * i + 1] = y;
      if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y;
      const sx = pl[2 * i], sy = pl[2 * i + 1];   // тень — в плоскости
      if (sx < x0) x0 = sx; if (sx > x1) x1 = sx; if (sy < y0) y0 = sy; if (sy > y1) y1 = sy;
    }
    const pad = A.bleedPx + T1 * wMin * mMax * 10, bb = this.aabb, o4 = s * 4;
    bb[o4] = x0 - pad; bb[o4 + 1] = y0 - pad; bb[o4 + 2] = x1 + pad; bb[o4 + 3] = y1 + pad;
    const vw = cam.vw, vh = cam.vh;
    if (bb[o4] > vw || bb[o4 + 1] > vh || bb[o4 + 2] < 0 || bb[o4 + 3] < 0) { this._dashRelease(s); return 0; }
    // раскладка: равные периоды в плоскости
    // число штрихов — по МИРОВОЙ длине (жалоба автора: при зуме пунктир рябил — n менялось с экранной длиной)
    // ЧИСЛО ШТРИХОВ С ГИСТЕРЕЗИСОМ (решение автора 07.10.2026): у экземпляра своё n; период на экране вышел за
    // [perMin, perMax] — n сразу пересчитывается к L/pxPerDash; внутри полосы n не меняется (колебание ноды или зума у
    // порога не перекладывает пунктир). Сверху — кап maxDash.
    // (07.10.2026) длина — плоской дуги ТЕНИ в МИРОВЫХ единицах: не зависит ни от зума, ни от пана, ни от параллакса;
    // у линии ровно столько же штрихов, сколько у её тени. Пороги perMin/perMax/pxPerDash — мировые.
    let n = st.n | 0;
    const perNow = n > 0 ? Ltot / n : 0;
    if (!(n > 0) || (perNow > A.perMax && n < A.maxDash) || (perNow < A.perMin && n > A.minDash)) {
      n = Math.round(Ltot / A.pxPerDash); n = n < A.minDash ? A.minDash : (n > A.maxDash ? A.maxDash : n);
      st.n = n;
    }
    // СТРЕЛКИ: 1 — у начала (from), 2 — у конца (to). Длина стрелки на экране — по её пропорциям при толщине линии у
    // этого конца; штрихи раскладываются между стрелками (тень — так же, число штрихов то же).
    // НАКОНЕЧНИКИ (Д-16): у каждого конца свой (стрелка стиля или свой из defineHead); arw — концы с наконечником,
    // flw — концы, чей наконечник направляет штрихи (стрелка — да, часы — нет)
    const hA = this._headOf(A, this.headA[s]), hB = this._headOf(A, this.headB[s]);
    const arw = (hA ? 1 : 0) | (hB ? 2 : 0), flw = (hA && hA.flow ? 1 : 0) | (hB && hB.flow ? 2 : 0);
    const hK = (H) => { const c = H.frame.core; return Math.hypot(c.p1[0] - c.p0[0], c.p1[1] - c.p0[1]) / c.thick; };
    // длина наконечника в своём мире: экранная hK·T1·w_конца, делённая на cam.scale·w_конца
    const lamA = Math.min(hA ? hK(hA) * T1 / cam.scale : 0, Ltot * 0.45), lamB = Math.min(hB ? hK(hB) * T1 / cam.scale : 0, Ltot * 0.45);
    const tA1 = tOf(lamA), tB1 = tOf(Ltot - lamB);
    // кап длины штриха на экране: штрих у мелкого конца = dlen·wMin·scale (параллакс только увеличивает) ≥ minDashPx.
    // Не пишется в st.n — гистерезис мирового n остаётся; при приближении штрихов снова сколько положено.
    const Lfree = Ltot - lamA - lamB;
    { const perNeed = A.minDashPx * (A.dashGap + 1) / A.dashGap / (wMin * cam.scale);
      if (Lfree / n < perNeed) { const nS = Math.max(1, Math.floor(Lfree / perNeed)); if (nS < n) { n = nS; this.stats.штриховСрезано = (this.stats.штриховСрезано | 0) + 1; } } }
    // бюджет, ступень 3: период × g у всех линий кадра (st.n не трогается — при снятии бюджета пунктир прежний)
    const BU = this._bud, DM = this._bd;
    // спрос считается по СЫРОМУ n (до ×g и до правила «1–2 штриха не рисуются»): иначе срезка сама гасит свой спрос
    // и решение качается кадр к кадру (замер верификатора 08.10.2026). g0 — во сколько раз штрихов кадра меньше сырого.
    const nRaw = n;
    if (BU && BU.g > 1) { const nG = Math.max(1, Math.floor(n / BU.g)); if (nG < n) n = nG; }
    const g0 = nRaw / n;
    const per = Lfree / n, dlen = per * A.dashGap / (A.dashGap + 1);
    const sMin = Ltot > 0 ? per / Ltot : 0;   // период пунктира в долях длины — для σ_min = sigmaPer · период
    const F = A.F, core = A.core, fw = A.fsize[0], fh = A.fsize[1];
    // ИЗОТРОПНОЕ РАЗМЫТИЕ (решение автора 08.10.2026): чем размытее кадр, тем ближе масштаб поперёк к масштабу вдоль
    // (исходная пропорция кадра) — размытие не растягивается по одной оси. Лерп по b² (b — доля размытия кадра 0…1):
    // слабое размытие почти не утолщает, самое размытое — пропорционально.
    const coreLen = Math.hypot(core.p1[0] - core.p0[0], core.p1[1] - core.p0[1]);
    const isoK = (kT, ax, ay, bx, by, bf) => { const kL = Math.hypot(bx - ax, by - ay) / coreLen, w = bf * bf; return kL > kT ? kT + (kL - kT) * w : kT; };
    const G = R26.OverlayGeom, mat = this._dm || (this._dm = new Float32Array(6));
    const p = this._dp || (this._dp = [0, 0]), q = this._dq || (this._dq = [0, 0]);
    // волны: отжившие выкидываются; пока есть живая — кадр анимированный
    const W = st.waves;
    for (let k = W.length - 1; k >= 0; k--) if (now - W[k].t0 > W[k].dur) W.splice(k, 1);
    if (W.length) ctx.anim = true;
    // светлая тема: свечение белым не видно на светлом фоне → волна поворачивает штрихи (A.glow.light: 'turn' | 'glow')
    // (08.10.2026, автор: поворот не читается как сигнал) умолчание — 'pump': штрих раздувается колоколом
    const lightMode = A.glow.light || 'pump';
    const turn = W.length > 0 && tone === 'b' && lightMode !== 'glow';
    // тёмная тема (решение автора 08.10.2026): блик + раздувание вместе. A.glow.darkPump = false → только блик.
    const pumpDark = W.length > 0 && tone === 'w' && A.glow.darkPump !== false;
    const pumpK = A.glow.pumpScale == null ? 2 : A.glow.pumpScale;
    const pumpT = A.glow.pumpThick == null ? 3 : A.glow.pumpThick;   // толщина на пике волны (автор 09.10.2026)
    const shTone = 'b', counts = { sh: 0, mn: 0, gl: 0, ar: 0 };
    // направление штрихов по стрелкам (см. defineDashStyle): arw — 1 стрелка у A, 2 — у B
    const DIR = A.dir && flw ? A.dir : null, dAt = DIR ? (flw === 3 ? DIR.two : DIR.one) : null, dRot = flw === 1 ? Math.PI : 0;
    seg = 0;
    // 1–2 ШТРИХА — НЕ РИСУЮТСЯ (решение автора 08.10.2026): остаются только стрелки (и клик по ломаной); тень тоже.
    const nDraw = n <= (A.minDrawDash == null ? 2 : A.minDrawDash) ? 0 : n;
    if (!nDraw && nRaw > (A.minDrawDash == null ? 2 : A.minDrawDash) && DM) { DM.mn += nRaw; DM.sh += nRaw; }   // срезано бюджетом — спрос остаётся
    // штрихов нет — кликабельны только участки стрелок (и только если видны)
    if (!nDraw) for (let i = 0; i < NS; i++) { const t = arc[i] / L; if (!((arw & 1) && t <= tA1) && !((arw & 2) && t >= tB1)) hv[i] = 0; else if (opC < cMin) hv[i] = 0; }
    for (let j = 0; j < nDraw; j++) {
      const l0 = lamA + j * per + (per - dlen) / 2, l1 = l0 + dlen;
      const ta = tOf(l0), tb = tOf(l1), tm = tOf((l0 + l1) / 2), a0 = ta * L, a1 = tb * L;
      at(a0, p); const p0x = p[0], p0y = p[1]; at(a1, q);
      // тень: плоскость, одинаковые штрихи
      const Tt = T1 * wOf(tm);   // толщина у этого штриха — по масштабу его места на линии
      // ОТСЕВ ПО ШТРИХУ: штрих (с полями под размытие) целиком за экраном — элемента нет
      const padS = Tt * fh / core.thick;
      const offS = Math.max(p0x, q[0]) < -padS || Math.min(p0x, q[0]) > vw + padS || Math.max(p0y, q[1]) < -padS || Math.min(p0y, q[1]) > vh + padS;
      const padC = A.overPad * Math.hypot(q[0] - p0x, q[1] - p0y);   // полоса перехода над нодой — overPad штриха
      // ТЕНЬ ВЫСОКИХ ШТРИХОВ (решение автора 08.10.2026): высота штриха над плоскостью (свои мировые единицы) от
      // shadow.hFrom (50) до shadow.hTo (400) — тень размывается к самому размытому кадру и гаснет; выше hTo тени нет.
      const hS = zOwn * 4 * tm * (1 - tm), hF = A.shadow.hFrom == null ? 50 : A.shadow.hFrom, hT = A.shadow.hTo == null ? 400 : A.shadow.hTo;
      let sH = hT > hF ? (hS - hF) / (hT - hF) : (hS >= hT ? 1 : 0); sH = sH < 0 ? 0 : (sH > 1 ? 1 : sH); sH = sH * sH * (3 - 2 * sH);
      const shF = Math.round(A.shadow.frame + (F - 1 - A.shadow.frame) * sH);
      let opS = op * (tone === 'w' ? A.shadow.opacityDark : A.shadow.opacityLight) * (1 - sH);
      { const cS = this._cover((p0x + q[0]) / 2, (p0y + q[1]) / 2, padC); if (opS > cS) opS = cS; }
      // РАЗДУВАНИЕ ВОЛНОЙ (светлая тема, решение автора 08.10.2026): масштаб штриха по обеим осям вокруг центра =
      // 1 + (pumpScale − 1)·Σ колоколов (зажато в 1), т.е. до ×2 на гребне и обратно; тень — вместе со штрихом.
      // 'turn' — прежний поворот (оставлен переключателем).
      const uM = (l0 + l1) / 2 / Ltot;
      const ang = turn && lightMode === 'turn' ? waveTurn(W, now, uM, sMin) : 0;
      const wP = (turn && lightMode === 'pump') || pumpDark ? waveSum(W, now, uM, sMin) : 0;
      const pk = 1 + (pumpK - 1) * wP, pt = 1 + (pumpT - 1) * wP;
      if (!offS && opS >= OPMIN && DM) DM.sh += g0;
      if (!offS && opS >= OPMIN && (!BU || BU.sh) && G.pinMatrix(core.p0[0], core.p0[1], core.p1[0], core.p1[1], p0x, p0y, q[0], q[1], isoK(Tt / core.thick, p0x, p0y, q[0], q[1], shF / (F - 1)), mat))
        { const dl = Math.hypot(q[0] - p0x, q[1] - p0y) || 1;
          this._dashPut(st, 'sh', counts.sh++, A, shF, xfMat2(mat, ang, pk, pt, (q[0] - p0x) / dl, (q[1] - p0y) / dl, (p0x + q[0]) / 2, (p0y + q[1]) / 2), opS, shTone, fw, fh); }
      // линия: проекция концов своими m, толщина × m середины
      const ma = mOf(ta), mb = mOf(tb), mm = mOf(tm);
      // ЛИНИЯ (решение автора 07.10.2026): основа — ПРЯМАЯ AB, изгиб даёт только проекция от центра экрана: в центре
      // экрана линия прямая, правее — гнётся вправо, левее — влево. Дуга в плоскости — у одной тени.
      let Px = Cx + (Ax + (Bx - Ax) * ta - Cx) * ma, Py = Cy + (Ay + (By - Ay) * ta - Cy) * ma;
      let Qx = Cx + (Ax + (Bx - Ax) * tb - Cx) * mb, Qy = Cy + (Ay + (By - Ay) * tb - Cy) * mb;
      const padM = padS * mm;
      if (Math.max(Px, Qx) < -padM || Math.min(Px, Qx) > vw + padM || Math.max(Py, Qy) < -padM || Math.min(Py, Qy) > vh + padM) continue;
      // РАСФОКУС (оптика, решение автора 07.10.2026): только по z штриха — фокус на плоскости графа, чем ближе к камере,
      // тем размытее (m − 1). Концы линии на плоскости (z = 0) — чёткие сами. Дальше самого размытого кадра — падает
      // прозрачность (×1/b, непрерывно от b = 1).
      let b = (mm - 1) / A.blurM; if (b < 0) b = 0;
      const bc0 = b > 1 ? 1 : Math.round(b * (F - 1)) / (F - 1);   // доля размытия ВЫБРАННОГО кадра
      // РАСКУКОЖИВАНИЕ (решение автора 09.10.2026): штрих, смотрящий почти торцом в камеру, на экране короче своей
      // толщины — палится спрайт. С размытием длина тянется к N = max(длина, 2·толщина на экране); вес — линейно по
      // кадру размытия: кадр 0 — 0, кадр A.unfoldFrame (10, автор 09.10.2026) и дальше — полное. Нормальные штрихи
      // (длина ≥ 2·толщины) не меняются.
      const fiU = Math.round(bc0 * (F - 1)), uF = A.unfoldFrame > 0 ? A.unfoldFrame : 10, wU = fiU >= uF ? 1 : fiU / uF;
      if (wU > 0) {
        const dx = Qx - Px, dy = Qy - Py, len = Math.hypot(dx, dy), Nn = 2 * Tt * mm;
        if (len < Nn) {
          const tgt = len + (Nn - len) * wU, mx = (Px + Qx) / 2, my = (Py + Qy) / 2;
          let ux, uy;
          if (len > 1e-6) { ux = dx / len; uy = dy / len; } else { const bl = Math.hypot(Bx - Ax, By - Ay) || 1; ux = (Bx - Ax) / bl; uy = (By - Ay) / bl; }
          Px = mx - ux * tgt / 2; Py = my - uy * tgt / 2; Qx = mx + ux * tgt / 2; Qy = my + uy * tgt / 2;
        }
      }
      if (!G.pinMatrix(core.p0[0], core.p0[1], core.p1[0], core.p1[1], Px, Py, Qx, Qy, isoK(Tt * mm / core.thick, Px, Py, Qx, Qy, bc0), mat)) continue;
      const cvM = this._cover((Px + Qx) / 2, (Py + Qy) / 2, A.overPad * Math.hypot(Qx - Px, Qy - Py));
      const bc = b > 1 ? 1 : b, fade = b > 1 ? 1 / b : 1, opM = Math.min(op * (1 - A.drop * bc) * fade, cvM);
      if (opM >= OPMIN && DM) { DM.mn += g0; if (opM < 0.5) DM.hm[(opM * 2 * HB) | 0] += g0; }
      if (opM >= OPMIN && (!BU || opM >= BU.thr)) {
        const fiM = Math.round(bc * (F - 1)), dS = DIR && fiM < DIR.N ? DIR : null;
        const dl = Math.hypot(Qx - Px, Qy - Py) || 1;
        this._dashPut(st, 'mn', counts.mn++, A, fiM, xfMat2(mat, dS ? ang + dRot : ang, pk, pt, (Qx - Px) / dl, (Qy - Py) / dl, (Px + Qx) / 2, (Py + Qy) / 2), opM, tone, fw, fh, dS ? dAt : null);
      }
      const ge = W.length && !turn ? Math.min(op * waveSum(W, now, (l0 + l1) / 2 / Ltot, sMin), cvM) : 0;
      if (ge >= OPMIN && DM) { DM.gl++; DM.hg[Math.min(HB - 1, (ge * HB) | 0)]++; }
      if (ge >= OPMIN && (!BU || (ge >= BU.thrG && DM.glN++ < this._glowCap))) this._dashPut(st, 'gl', counts.gl++, A, A.glow.frame, glowMat(xfMat(mat, 0, pk, (Px + Qx) / 2, (Py + Qy) / 2), A.glow.scale, fw, fh), ge, 'w', fw, fh);
    }
    // стрелки: остриё — в конце линии, хвост — по линии внутрь на длину стрелки (та же проекция, что у штрихов)
    if (arw) {
      for (let e = 0; e < 2; e++) {
        const H = e ? hB : hA; if (!H) continue;
        const AF = H.frame, fwA = AF.size[0], fhA = AF.size[1], ARc = AF.core;
        if (H !== A.arrow) this._dashWarm(H);   // свой наконечник — тёплый кэш (стрелку стиля держит стиль)
        const t1 = e ? tB1 : tA1, len = (e ? 1 - t1 : t1) * L; if (!(len > 0.5)) continue;
        const m1 = mOf(t1);
        const tipX = e ? Bx : Ax, tipY = e ? By : Ay;
        const tlX = Cx + (Ax + (Bx - Ax) * t1 - Cx) * m1, tlY = Cy + (Ay + (By - Ay) * t1 - Cy) * m1;
        const Te = T1 * (e ? wB : wA);
        if (Math.max(tipX, tlX) < -len || Math.min(tipX, tlX) > vw + len || Math.max(tipY, tlY) < -len || Math.min(tipY, tlY) > vh + len) continue;
        if (H.upright) {   // прямо: без поворота, середина core — на середине участка наконечника
          const k = Te / ARc.thick, mx = (ARc.p0[0] + ARc.p1[0]) / 2, my = (ARc.p0[1] + ARc.p1[1]) / 2;
          mat[0] = k; mat[1] = 0; mat[2] = 0; mat[3] = k; mat[4] = (tipX + tlX) / 2 - mx * k; mat[5] = (tipY + tlY) / 2 - my * k;
        } else if (!G.pinMatrix(ARc.p0[0], ARc.p0[1], ARc.p1[0], ARc.p1[1], tipX, tipY, tlX, tlY, Te / ARc.thick, mat)) continue;
        if (DM) DM.ar++;
        const cvA = this._cover((tipX + tlX) / 2, (tipY + tlY) / 2, A.overPad * len);
        const opA = op < cvA ? op : cvA;
        // стрелка в раздувании волной НЕ участвует (автор 08.10.2026: попробовали — выглядит нелепо); блик — да
        if (opA >= OPMIN) this._dashPut(st, 'ar', counts.ar++, H, 0, mat, opA, tone, fwA, fhA);
        if (H.glow === false) continue;   // прямой наконечник (часы) — без свечения
        // свечение стрелки (08.10.2026): тот же размытый спрайт свечения, что у штрихов, натянут от острия до хвоста,
        // толщина — arrowThick × толщина линии у конца; яркость — сумма волн в точке конца
        const geA = W.length && !turn ? Math.min(op * waveSum(W, now, e ? 1 : 0, sMin), cvA) : 0;
        if (geA >= OPMIN && DM) { DM.gl++; DM.hg[Math.min(HB - 1, (geA * HB) | 0)]++; }
        if (geA >= OPMIN && (!BU || (geA >= BU.thrG && DM.glN++ < this._glowCap)) && G.pinMatrix(core.p0[0], core.p0[1], core.p1[0], core.p1[1], tlX, tlY, tipX, tipY, Te * A.glow.arrowThick / core.thick, mat))
          this._dashPut(st, 'gl', counts.gl++, A, A.glow.frame, glowMat(mat, A.glow.scale, fw, fh), geA, 'w', fw, fh);
      }
    }
    this._dashRelease(s, counts);
    return counts.mn || counts.ar ? 1 : 0;
  };
  // один штрих: уровень текстуры по растяжению, запись только при изменении
  P._dashPut = function (st, k, j, A, fi, m, op, tone, fw, fh, atO) {
    fi = fi < 0 ? 0 : (fi >= A.F ? A.F - 1 : fi);
    const at = atO || A.atlas, need = R26.OverlayGeom.maxScale(m, 0) * fw;
    let L = null;
    for (let i = 0; i < at.length; i++) if (at[i].ok[tone] && (at[i].lod >= need * 0.9 || i === at.length - 1)) { L = at[i]; break; }
    if (!L) return;
    const r = this._dashEl(st, k, j), sx = fw / L.W, sy = fh / L.H;
    const tr = 'matrix(' + (m[0] * sx).toFixed(5) + ',' + (m[1] * sx).toFixed(5) + ',' + (m[2] * sy).toFixed(5) + ',' + (m[3] * sy).toFixed(5) + ',' + m[4].toFixed(2) + ',' + m[5].toFixed(2) + ')';
    if (r.tr !== tr) { r.el.style.transform = tr; r.tr = tr; }
    const bg = L.src[tone];
    if (r.bg !== bg) { r.el.style.backgroundImage = 'url("' + bg + '")'; r.bg = bg; }
    // ключ — ячейка И размер листа: у направленных листов (6×2) та же ячейка, что у общего (6×5), но другой
    // background-size; без листа в ключе после смены листа кадры брались не с той строки (мерцание, сдвиг вверх-вниз)
    const sz = L.W + 'x' + L.H + ':' + L.AW + 'x' + L.AH;
    if (r.sz !== sz) { r.el.style.width = L.W + 'px'; r.el.style.height = L.H + 'px'; r.el.style.backgroundSize = L.AW + 'px ' + L.AH + 'px'; r.sz = sz; }
    const ps = -(fi % L.cols) * L.W + 'px ' + -((fi / L.cols) | 0) * L.H + 'px';
    if (r.ps !== ps) { r.el.style.backgroundPosition = ps; r.ps = ps; }
    const os = op >= 0.999 ? '' : op.toFixed(3);
    if (r.op !== os) { r.el.style.opacity = os; r.op = os; }
  };
  P._dashHit = function (s, A, sx, sy) {
    const st = this._dstA && this._dstA[s]; if (!st) return Infinity;
    // только участки, где оба конца отрезка ломаной видимы (st.hv), — бледное и невидимое мимо
    const P2 = st.poly, hv = st.hv;
    let best = Infinity;
    for (let i = 0; i + 1 < NS; i++) {
      if (hv && !(hv[i] && hv[i + 1])) continue;
      const ax = P2[2 * i], ay = P2[2 * i + 1], bx = P2[2 * i + 2], by = P2[2 * i + 3], dx = bx - ax, dy = by - ay, l2 = dx * dx + dy * dy;
      let t = l2 > 0 ? ((sx - ax) * dx + (sy - ay) * dy) / l2 : 0; t = t < 0 ? 0 : (t > 1 ? 1 : t);
      const d = Math.hypot(sx - ax - dx * t, sy - ay - dy * t); if (d < best) best = d;
    }
    return best;
  };
  // ЗАПАС РАННЕЙ ОТСЕЧКИ (12.10.2026; _ends): наибольшая полуширина спрайта линии при m = 1 — с запасом на всё, что его
  // раздувает: высота кадра штриха (поперёк), изотропное размытие (поперёк → до длины штриха), раздувание волной (×3
  // поперёк, ×2 вдоль), свечение (×2), стрелка. Проекция только уводит от центра экрана, поэтому m сюда не входит:
  // точка за краем на d уходит за край на d·m, а полуширина растёт тоже в m раз.
  function dashCullPad(ov, s, A, T, k) {
    const Tt = Math.max(T, A.minThickPx || 0), across = Tt * A.fsize[1] / A.core.thick, along = A.pxPerDash * k;
    return A.bleedPx + 6 * across + 4 * along;
  }
  // ══ Д-43 · НАКОНЕЧНИКИ НА ЛИНИИ РОДОСЛОВНОЙ (TZ_D43_nakonechniki_na_rodoslovnoy.md) ══
  // Связь между предком и потомком одной комнаты, на пути между ними только узелки (или никого), — дуга не рисуется,
  // наконечники ставит цикл рёбер (dom._edges) на концах рёбер пути. Здесь: путь каждой связи и пометки рёбрам —
  // каждый кадр оверлея при включённом режиме: O(рёбер) на индекс «ребро в тело» + ≤ 16 шагов на связь, без аллокаций.
  P._lineagePrep = function (u, dom, cam) {
    const CFG = this.cfg, N = u.count, E = u.edgeCount, CLSR = R26.Universe.CLS.ROOM;
    this._lgWasOn = true;
    let ein = this._lgIn; if (!ein || ein.length < N) ein = this._lgIn = new Int32Array(Math.max(N, 1024));
    ein.fill(-1, 0, N);
    for (let e = 0; e < E; e++) { const a = u.edgeSrc[e], b = u.edgeDst[e]; if (a >= 0 && b >= 0) ein[b] = e; }
    if (!dom._ehBits || dom._ehBits.length < E) { const c = Math.max(E * 2, 256); const nb = new Uint8Array(c); if (dom._ehBits) nb.set(dom._ehBits); dom._ehBits = nb; dom._ehH = dom._ehH || []; dom._ehList = dom._ehList || new Int32Array(64); }
    const EB = dom._ehBits, EH = dom._ehH;
    for (let k = 0; k < (dom._ehN | 0); k++) { const e = dom._ehList[k]; EB[e] = 0; EH[2 * e] = EH[2 * e + 1] = null; }
    dom._ehN = 0;
    const hideThin = CFG.edgeThick * cam.scale < CFG.edgeMinThick, emAny = dom._emAny();
    const lgE = this.lgE;
    // от потомка вверх по входящим рёбрам до предка; промежуточные — только узелки; путь — в lgE[s·16 …] (от потомка)
    const walk = (s, desc, anc) => {
      let v = desc, k = 0;
      while (k < 16) {
        const e = ein[v]; if (e < 0) return 0;
        if (emAny && dom._emModeOf(u, v) !== 0) return 0;   // ребро скрыто режимом линии к эмиттеру — дуга
        lgE[s * 16 + k++] = e;
        const p = u.edgeSrc[e];
        if (p === anc) return k;
        if (!(u.flags[p] & 1) || u.cls[p] === CLSR || !u.is_bead(p)) return 0;   // живая нода или комната посередине — дуга
        v = p;
      }
      return 0;
    };
    const mark = (e, side, H) => { if (!EB[e]) { if (dom._ehN >= dom._ehList.length) { const l = new Int32Array(dom._ehList.length * 2); l.set(dom._ehList); dom._ehList = l; } dom._ehList[dom._ehN++] = e; } EB[e] |= side ? 2 : 1; EH[2 * e + side] = H; };
    for (let n = 0; n < this.liveN; n++) {
      const s = this.live[n]; this.lgN[s] = 0;
      if (this.kind[s] !== 1 || hideThin || !this.arrow[s]) continue;
      const a = this.bA[s], b = this.bB[s];
      if (a < 0 || b < 0 || !(u.flags[a] & 1) || !(u.flags[b] & 1) || (u.gen[a] | 0) !== this.gA[s] || (u.gen[b] | 0) !== this.gB[s]) continue;
      if (u.roomIdx[a] !== u.roomIdx[b] || u.cls[a] === CLSR || u.cls[b] === CLSR) continue;   // межкомнатные и комнаты — дуга
      const A = this.assets[this.asset[s]]; if (!A || !A.ready || A.type !== 'dash') continue;
      const hA = this._headOf(A, this.headA[s]), hB = this._headOf(A, this.headB[s]);
      if ((this.headA[s] >= 0 && !hA) || (this.headB[s] >= 0 && !hB)) continue;   // наконечник ещё не загружен — дуга
      let k = walk(s, b, a), up = 1;
      if (!k) { k = walk(s, a, b); up = 0; }
      if (!k) continue;
      this.lgN[s] = k; this.lgUp[s] = up;
      // бит 4 — ребро на пути связи (своя непрозрачность lineageLinkOpacity); наконечники — биты 1/2
      for (let q = 0; q < k; q++) { const e = lgE[s * 16 + q]; if (!EB[e]) { if (dom._ehN >= dom._ehList.length) { const l = new Int32Array(dom._ehList.length * 2); l.set(dom._ehList); dom._ehList = l; } dom._ehList[dom._ehN++] = e; } EB[e] |= 4; }
      // получатель — конец с наконечником. Потомок: бит 2 его входящего ребра; предок: бит 1 выходящего ребра пути
      const desc = up ? b : a;
      for (let side = 0; side < 2; side++) {
        const H = side ? hB : hA; if (!H) continue;
        const end = side ? b : a;
        if (end === desc) mark(lgE[s * 16], 1, H); else mark(lgE[s * 16 + k - 1], 0, H);
        if (H !== A.arrow) this._dashWarm(H);
      }
      this._dashWarm(A);
    }
  };
  P._lineageOff = function (dom) {
    this._lgWasOn = false;
    if (dom._ehBits) for (let k = 0; k < (dom._ehN | 0); k++) { const e = dom._ehList[k]; dom._ehBits[e] = 0; dom._ehH[2 * e] = dom._ehH[2 * e + 1] = null; }
    dom._ehN = 0;
    for (let n = 0; n < this.liveN; n++) this.lgN[this.live[n]] = 0;
    if (this._lgPulses) { for (const P0 of this._lgPulses) if (P0.rec && P0.rec.el.parentNode) P0.rec.el.parentNode.removeChild(P0.rec.el); this._lgPulses.length = 0; }
  };
  // наконечник ребра: остриё (tx, ty) — ровно на грани получателя, хвост (lx, ly); T — экранная толщина. Атлас, уровень и
  // запись — тот же _dashPut, что у стрелок дуги (одна логика).
  P._lgHeadPut = function (rec, H, tx, ty, lx, ly, T, op, tone) {
    const AF = H.frame, c = AF.core, mat = this._lgM || (this._lgM = new Float32Array(6));
    if (!R26.OverlayGeom.pinMatrix(c.p0[0], c.p0[1], c.p1[0], c.p1[1], tx, ty, lx, ly, T / c.thick, mat)) return false;
    const st = this._lgSt || (this._lgSt = { ar: [null], gl: [null] }); st.ar[0] = rec;
    this._dashPut(st, 'ar', 0, H, 0, mat, op, tone, AF.size[0], AF.size[1]);
    return true;
  };
  // длина наконечника на экране при толщине T
  P._lgHeadLen = function (H, T) { const c = H.frame.core; return Math.hypot(c.p1[0] - c.p0[0], c.p1[1] - c.p0[1]) / c.thick * T; };
  // блики по родословной: зовёт dom._edges после цикла рёбер (концы рёбер этого кадра). Один спрайт на импульс.
  P._lgPulseDraw = function (dom, fr, tone) {
    const L = this._lgPulses; if (!L || !L.length) return;
    const now = this._now(), HX1 = dom._eHX1, HY1 = dom._eHY1, HX2 = dom._eHX2, HY2 = dom._eHY2, HST = dom._eHSt, HTH = dom._eHTh;
    const mat = this._lgM2 || (this._lgM2 = new Float32Array(6)), st = this._lgSt || (this._lgSt = { ar: [null], gl: [null] });
    for (let q = L.length - 1; q >= 0; q--) {
      const P0 = L[q], s = P0.s, t = (now - P0.t0) / P0.dur;
      const dead = t >= 1 || !(this.flags[s] & 1) || this.slotGen[s] !== P0.g || !(this.lgN[s] > 0);
      if (dead) { if (P0.rec && P0.rec.el.parentNode) P0.rec.el.parentNode.removeChild(P0.rec.el); L.splice(q, 1); continue; }
      const k = this.lgN[s], A = this.assets[this.asset[s]];
      let all = true, tot = 0, T = 0;
      for (let j = 0; j < k; j++) { const e = this.lgE[s * 16 + j]; if (HST[e] !== fr) { all = false; break; } tot += Math.hypot(HX2[e] - HX1[e], HY2[e] - HY1[e]); if (HTH[e] > T) T = HTH[e]; }
      if (!all || !(tot > 1) || !A || !A.glow) { if (P0.rec && P0.rec.el.parentNode) P0.rec.el.parentNode.removeChild(P0.rec.el); continue; }
      // от отправителя к получателю: путь в lgE — от потомка к предку; рёбра идут предок → потомок
      const fromAnc = (P0.dir > 0) === (this.lgUp[s] === 1);
      let want = (fromAnc ? t : 1 - t) * tot, px = 0, py = 0, dx = 1, dy = 0;
      for (let j = k - 1; j >= 0; j--) {
        const e = this.lgE[s * 16 + j], l = Math.hypot(HX2[e] - HX1[e], HY2[e] - HY1[e]);
        if (want <= l || j === 0) { const f = l > 0 ? Math.min(1, want / l) : 0; px = HX1[e] + (HX2[e] - HX1[e]) * f; py = HY1[e] + (HY2[e] - HY1[e]) * f; dx = (HX2[e] - HX1[e]) / (l || 1); dy = (HY2[e] - HY1[e]) / (l || 1); break; }
        want -= l;
      }
      if (!P0.rec) { const el = document.createElement('div'); el.style.cssText = 'position:absolute;left:0;top:0;transform-origin:0 0;background-repeat:no-repeat;pointer-events:none;'; P0.rec = { el, tr: '', bg: '', sz: '', ps: '', op: '' }; }
      if (P0.rec.el.parentNode !== dom.edgesLayer) dom.edgesLayer.appendChild(P0.rec.el);
      const core = A.core, Tg = Math.max(T, 1.5) * (A.glow.arrowThick || 1) * (+this.cfg.lineageHeadMul || 3), w = Math.max(10, Tg * 4);
      if (!R26.OverlayGeom.pinMatrix(core.p0[0], core.p0[1], core.p1[0], core.p1[1], px - dx * w / 2, py - dy * w / 2, px + dx * w / 2, py + dy * w / 2, Tg / core.thick, mat)) continue;
      const env = Math.min(1, 6 * t, 6 * (1 - t));
      st.gl[0] = P0.rec;
      this._dashPut(st, 'gl', 0, A, A.glow.frame, glowMat(mat, A.glow.scale, A.fsize[0], A.fsize[1]), env, 'w', A.fsize[0], A.fsize[1]);
    }
  };
  // попадание по связи в режиме наконечников: отрезки рёбер пути, нарисованные в последнем кадре
  P._lgHit = function (s, sx, sy) {
    const dom = this.e.dom; if (!dom || !dom._eHX1) return Infinity;
    const fr = dom._eHFrame, k = this.lgN[s];
    let best = Infinity;
    for (let j = 0; j < k; j++) {
      const e = this.lgE[s * 16 + j]; if (dom._eHSt[e] !== fr) continue;
      const ax = dom._eHX1[e], ay = dom._eHY1[e], dx = dom._eHX2[e] - ax, dy = dom._eHY2[e] - ay, l2 = dx * dx + dy * dy;
      let t = l2 > 0 ? ((sx - ax) * dx + (sy - ay) * dy) / l2 : 0; t = t < 0 ? 0 : (t > 1 ? 1 : t);
      const d = Math.hypot(sx - ax - dx * t, sy - ay - dy * t) - dom._eHTh[e] / 2; if (d < best) best = d;
    }
    return best;
  };
  // AABB экземпляра в режиме наконечников — по рёбрам пути прошлого кадра (для отсева попадания)
  P._lgAabb = function (s, dom) {
    const bb = this.aabb, o4 = s * 4; let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    if (dom && dom._eHX1) for (let j = 0; j < this.lgN[s]; j++) { const e = this.lgE[s * 16 + j]; if (dom._eHSt[e] !== dom._eHFrame) continue;
      x0 = Math.min(x0, dom._eHX1[e], dom._eHX2[e]); y0 = Math.min(y0, dom._eHY1[e], dom._eHY2[e]); x1 = Math.max(x1, dom._eHX1[e], dom._eHX2[e]); y1 = Math.max(y1, dom._eHY1[e], dom._eHY2[e]); }
    if (x0 === Infinity) { bb[o4] = bb[o4 + 1] = 1e9; bb[o4 + 2] = bb[o4 + 3] = -1e9; return; }
    const pad = 12; bb[o4] = x0 - pad; bb[o4 + 1] = y0 - pad; bb[o4 + 2] = x1 + pad; bb[o4 + 3] = y1 + pad;
  };
  // ── ТИП 'dash' В РЕЕСТРЕ ЯДРА ──
  O.defineType('dash', {
    frame: (ov, s, A, ctx, op) => {
      if (ov.kind[s] !== O.KIND.LINK) return 0;
      // Д-43: связь на родословной — дуга не рисуется (элементы в пул), экземпляр видим для попадания
      if (ov.lgN[s] > 0 && ov.cfg.lineageHeads) { ov._dashRelease(s); ov._lgAabb(s, ctx.dom); return 1; }
      return ov._dashFrame(s, A, ctx, op);
    },
    hit: (ov, s, A, sx, sy, best, m) => {
      if (ov.kind[s] !== O.KIND.LINK) return best;
      const d = ov.lgN[s] > 0 && ov.cfg.lineageHeads ? ov._lgHit(s, sx, sy) : ov._dashHit(s, A, sx, sy);
      return d <= m && (!best || d < best.dist) ? { h: ov._handle(s), part: 0, dist: d } : best;
    },
    // над приоритетной: спроецированная ломаная линии (как нарисована), концы, выходящие из самой приоритетной, — не в счёт
    // точка дуги (Д-18): спроецированная ломаная кадра — NS точек по параметру кривой (0.5 — вершина)
    // Д-37.2: геометрия линии по последнему нарисованному кадру, МИРОВЫЕ единицы уровня 0. points — NS точек кривой в плоскости
    // (x, y) и высота дуги z над плоскостью (та, что даёт параллакс и расфокус: ζ = z·scale/camD); len — длина в плоскости.
    geom: (ov, s, A) => {
      const st = ov._dstA && ov._dstA[s], g = st && st.geo; if (!g) return null;
      const Ax = g[0], Ay = g[1], Bx = g[2], By = g[3], bow = g[4], zOwn = g[5], wA = g[6], lr = g[7];
      const cx = (Ax + Bx) / 2 - (By - Ay) * bow, cy = (Ay + By) / 2 + (Bx - Ax) * bow;
      const flat = Math.abs(lr) < 1e-6, pts = new Array(NS);
      let len = 0, px = Ax, py = Ay;
      for (let i = 0; i < NS; i++) {
        const t = i / (NS - 1), m1 = 1 - t, a = m1 * m1, b = 2 * m1 * t, d = t * t;
        const x = a * Ax + b * cx + d * Bx, y = a * Ay + b * cy + d * By;
        if (i) len += Math.hypot(x - px, y - py); px = x; py = y;
        pts[i] = { x, y, z: zOwn * (flat ? wA : wA * Math.exp(-lr * t)) * 4 * t * m1 };
      }
      return { points: pts, len, styleName: A.name };
    },
    // Д-37.3: масштаб камеры, при котором на вершине дуги доля размытия = b (0…1). b = (m − 1)/blurM, m = 1/(1 − ζ) →
    // ζ = 1 − 1/(1 + b·blurM); ζ = zTop·scale/camD → scale = ζ·camD/zTop. ζ зажат fsCap — дальше размытие не растёт.
    // null — линии не было в кадре, плоская (z = 0) или b ≤ 0.
    scaleForBlur: (ov, s, A, b) => {
      const st = ov._dstA && ov._dstA[s], g = st && st.geo; if (!g || !(b > 0)) return null;
      const zOwn = g[5], wA = g[6], lr = g[7], flat = Math.abs(lr) < 1e-6;
      let zTop = 0;
      for (let i = 1; i < NS - 1; i++) { const t = i / (NS - 1), z = zOwn * (flat ? wA : wA * Math.exp(-lr * t)) * 4 * t * (1 - t); if (z > zTop) zTop = z; }
      if (!(zTop > 0)) return null;
      let zeta = 1 - 1 / (1 + Math.min(1, b) * A.blurM); if (zeta > A.fsCap) zeta = A.fsCap;
      return zeta * A.camD / zTop;
    },
    pointAt: (ov, s, A, t) => {
      const st = ov._dstA && ov._dstA[s]; if (!st || !st.poly) return null;
      const P2 = st.poly, f = t * (NS - 1), i = Math.min(NS - 2, f | 0), k = f - i;
      return { x: P2[2 * i] + (P2[2 * i + 2] - P2[2 * i]) * k, y: P2[2 * i + 1] + (P2[2 * i + 3] - P2[2 * i + 1]) * k };
    },
    overPriority: (ov, s, A, P) => {
      const st = ov._dstA && ov._dstA[s]; if (!st || !st.poly) return false;
      return ov._polyOverPrio(st.poly, st.poly.length / 2, P, ov.bA[s] === P.i, ov.bB[s] === P.i);
    },
    release: (ov, s) => ov._dashRelease(s),
    // слот выдан заново: число штрихов (гистерезис), волны и кликабельность — от нового жильца, не от прошлого
    reset: (ov, s) => { const st = ov._dstA && ov._dstA[s]; if (st) { st.n = 0; st.waves.length = 0; st.hv && st.hv.fill(0); } },
    detach: (ov) => { ov._dpool = null; },
    getBackdrop: (ov, A) => (ov._dark() ? A.shadow.opacityDark : A.shadow.opacityLight),
    setBackdrop: (ov, A, x) => { if (ov._dark()) A.shadow.opacityDark = x; else A.shadow.opacityLight = x; },
    // ручки HUD: key — 'heightK' | 'blurM' | 'shadowFrame' | 'dashLen' | 'gapLen' | 'glowTail' | 'glowPeak' | 'overNode' | 'dashOp'
    // dashLen / gapLen (запрос автора 08.10.2026) — длина штриха и зазора в мировых единицах «своего мира» линии; хранятся
    // как период pxPerDash = штрих + зазор и отношение dashGap = штрих / зазор; полоса гистерезиса числа штрихов
    // [perMin, perMax] едет пропорционально периоду.
    getParam: (ov, A, key) => {
      if (key === 'shadowFrame') return A.shadow.frame;
      if (key === 'glowTail') return A.glow.tail;
      if (key === 'overNode') return ov.cfg.overlayOverNodeOp;
      if (key === 'dashOp') return ov.cfg.overlayDashOpacity == null ? 1 : ov.cfg.overlayDashOpacity;
      if (key === 'glowPeak') return A.glow.peak;
      if (key === 'dashLen') return A.pxPerDash * A.dashGap / (A.dashGap + 1);
      if (key === 'gapLen') return A.pxPerDash / (A.dashGap + 1);
      return A[key];
    },
    setParam: (ov, A, key, x) => {
      if (key === 'shadowFrame') A.shadow.frame = Math.round(x);
      else if (key === 'overNode') ov.cfg.overlayOverNodeOp = x;
      else if (key === 'dashOp') ov.cfg.overlayDashOpacity = x;
      else if (key === 'glowTail') A.glow.tail = x;   // новые волны (у живых — своё)
      else if (key === 'glowPeak') A.glow.peak = x;
      else if (key === 'dashLen' || key === 'gapLen') {
        let d = A.pxPerDash * A.dashGap / (A.dashGap + 1), g = A.pxPerDash / (A.dashGap + 1);
        if (key === 'dashLen') d = Math.max(0.5, x); else g = Math.max(0.5, x);
        const kMin = A.perMin / A.pxPerDash, kMax = A.perMax / A.pxPerDash;
        A.pxPerDash = d + g; A.dashGap = d / g; A.perMin = kMin * A.pxPerDash; A.perMax = kMax * A.pxPerDash;
        if (ov._dstA) for (const st of ov._dstA) if (st) st.n = 0;   // число штрихов — пересчитать заново
      } else A[key] = x;
    }
  });
})();
