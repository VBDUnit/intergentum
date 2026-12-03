// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · linkforce.js — Д-42 · ДОПОЛНЕНИЕ УКЛАДКИ ДЕРЕВА ПО СВЯЗЯМ (TZ_D42_v3_gibridnaya_ukladka.md, решения автора 09–10.11).

   Укладка — по-прежнему дерево (contour.js). Связи меняют её только в двух местах, оба — внутри расчёта мест укладки,
   в том же скоупе целей и в том же такте, что дерево. Состояния между перекладками нет: старт всегда от дерева.
     такт 1 · order()  — порядок сиблингов: связанные между собой дети одного родителя встают в шеренге подряд;
     такт 2 · island() — пружины по связям: двигаются ТОЛЬКО тела со связями (внутри комнаты), их поддеревья едут с ними
                         (слот ребёнка — относительно родителя). Все остальные стоят на местах дерева и служат препятствиями.
   Связей в комнате нет / механика выключена → обе функции выходят на первой проверке; укладка бит-в-бит дерево.
   Вложенные комнаты решаются раньше внешних (порядок островов — demiurge.relayoutForest); снаружи комната — ящик.
   Межкомнатные связи не учитываются (решение автора). Буферы — типизированные массивы, выделяются при росте ёмкости. */
(function () {
  const Graph = window.Intergentum.graph;
  if (Graph.__loaded_linkforce) return;
  Graph.__loaded_linkforce = 1;
  const F_FLOAT = 128;

  const REG = new WeakMap();
  function regOf(u) {
    let s = REG.get(u);
    if (!s) { s = { keys: null, n: 0, cap: 0, ordCur: 0, a: new Int32Array(0) }; grow(s, 64); REG.set(u, s); }
    if (s.cap < u.cap) {
      const c = u.cap;
      s.rs = new Int32Array(c + 1); s.rp = new Int32Array(c + 1);          // CSR связей по комнатам: [rs[R], rs[R+1])
      s.springCount = new Int32Array(c);
      s.ordHead = new Int32Array(c); s.ordNext = new Int32Array(c); s.ordStamp = new Int32Array(c);
      s.uf = new Int32Array(c); s.ufStamp = new Int32Array(c); s.emStamp = new Int32Array(c); s.plist = new Int32Array(c);
      s.bk = new Int32Array(c); s.bkStamp = new Int32Array(c); s.bkCur = 0;
      s.ordCur = 0;
      const F = (n) => new Float64Array(n), I = (n) => new Int32Array(n);
      s.B = { idx: I(c), par: I(c), own: I(c), anc: I(c), mi: I(c), col: new Uint8Array(c),
        sx: F(c), sy: F(c), hw: F(c), hh: F(c), px: F(c), py: F(c), dx: F(c), dy: F(c), gx: F(c), gy: F(c),
        owned: I(c), ownedN: 0, mv: I(c), fx: F(c), fy: F(c), Dx: F(c), Dy: F(c),
        adjS: I(c + 1), stk: I(c + 8), kids: I(c),
        cnt: I(16), start: I(16), items: I(16), cell: I(c), big: I(c), mark: I(c), markCur: 0 };
      s.cap = c;
    }
    return s;
  }
  // ленты связей (их может быть больше, чем тел): a/b/w/lr — связи такта; ta/tb/tw — рабочие (раскладка, остров); adjL — соседи
  function grow(s, n) {
    if (s.a.length >= n) return;
    let c = Math.max(64, s.a.length); while (c < n) c *= 2;
    s.a = new Int32Array(c); s.b = new Int32Array(c); s.w = new Float64Array(c); s.lr = new Int32Array(c);
    s.ta = new Int32Array(c); s.tb = new Int32Array(c); s.tw = new Float64Array(c); s.adjL = new Int32Array(2 * c);
    s.spring = new Uint8Array(c); s.tspring = new Uint8Array(c);
  }
  // буферы решателя v4 (растут при нехватке; в итерациях аллокаций нет). ne — оценка числа пар.
  function v4buf(s, n, ne) {
    let F = s.V4;
    if (!F || F.cap < n) {
      const c = Math.max(n, 256), D = (k) => new Float64Array(k), I = (k) => new Int32Array(k);
      F = s.V4 = { cap: c, pcap: 0, Tx: D(c), Ty: D(c), X: D(c), Y: D(c), NX: D(c), NY: D(c), g: D(c), lsum: D(c),
        act: new Uint8Array(c), dep: I(c), lh: I(c), ln: I(16), pS: I(c + 1), fp: I(c + 1),
        degN: I(c), hd: D(c), hp: I(c), hst: I(c), hq: I(c), hcur: 0, gn: I(c), gh: I(16), gmask: 15 };
    }
    if (F.ln.length < 2 * s.a.length) F.ln = new Int32Array(2 * s.a.length);
    if (F.pcap < ne) {
      const c = Math.max(ne, 1024), D = (k) => new Float64Array(k), I = (k) => new Int32Array(k);
      F.PA = I(c); F.PB = I(c); F.PD = D(c); F.PW = D(c); F.PBt = D(c);
      F.pO = I(2 * c); F.pDd = D(2 * c); F.pWw = D(2 * c); F.pBb = D(2 * c); F.PL = new Float64Array(c); F.pLk = new Float64Array(2 * c); F.pcap = c;
    }
    return F;
  }
  function stats(u) {
    return u.stats.linkForce || (u.stats.linkForce = { островов: 0, итераций: 0, мс: 0, мсМакс: 0, движимых: 0, капов: 0, таймаутов: 0, наложенийОсталось: 0, переставлено: 0, безВыигрыша: 0 });
  }
  // ключи связей хозяина (engine.setLinks) — общие на мир
  function setKeys(u, L) { regOf(u).keys = L; }
  function hasLinks(u) { return u.cfg.linkLayoutEnabled && !!REG.get(u)?.keys?.length; }

  // участник связи: живое тело-нода прямо в комнате (не комната, не узелок, не парящее, не оторванное)
  function eligible(u, i) {
    return i >= 0 && (u.flags[i] & 1) && !(u.flags[i] & F_FLOAT) && u.cls[i] !== Graph.Universe.CLS.ROOM &&
      !(u.get_target_morph(i) < 0.5) && !(u.detached && u.detached[i]) && u.roomIdx[i] >= 0;
  }
  // На такт укладки: ключи → индексы; только связи с обоими концами в одной комнате; CSR по комнатам.
  function prepare(u, demiurge) {
    const s = regOf(u), CFG = u.cfg, L = s.keys; s.n = 0;
    if (!CFG.linkLayoutEnabled || !L || !L.length) { s.gEp = (s.gEp | 0) + 1; return; }   // шаг 4: прошлое недействительно
    grow(s, L.length);
    const res = (k) => {
      if (k.charCodeAt(0) === 97) return demiurge.bodyOfActivity(k.slice(2));          // 'a:'
      const d = k.indexOf('.'), i = +k.slice(2, d), g = +k.slice(d + 1);
      return i >= 0 && i < u.count && (u.flags[i] & 1) && (u.gen[i] | 0) === g ? i : -1;
    };
    const rs = s.rs, springs = s.springCount;
    rs.fill(0, 0, u.count + 1); springs.fill(0, 0, u.count);
    let n = 0;
    for (let q = 0; q < L.length; q++) {
      const ia = res(L[q][0]), ib = res(L[q][1]);
      if (ia === ib || !eligible(u, ia) || !eligible(u, ib) || u.roomIdx[ia] !== u.roomIdx[ib]) continue;
      const spring = !(CFG.lineageHeads && u.lineagePath(ia, ib));
      // Родословная исключает пружину. Порядок сиблингов по-прежнему учитывает их связь.
      if (!spring && u.parentIdx[ia] !== u.parentIdx[ib]) continue;
      const r = u.roomIdx[ia];
      s.a[n] = ia; s.b[n] = ib; s.w[n] = L[q][2]; s.lr[n] = r; s.spring[n] = spring;
      if (spring) springs[r]++;
      rs[r + 1]++; n++;
    }
    s.n = n;
    if (s.roomEp) {
      // Прошлые места острова действуют лишь пока на острове остаются силовые пары.
      for (let r = 0; r < u.count && r < s.roomEp.length; r++) {
        if (s.roomHasPairs[r] && !springs[r]) s.roomEp[r]++;
      }
    }
    const roomHasPairs = s.roomHasPairs?.length >= u.count ? s.roomHasPairs : (s.roomHasPairs = new Uint8Array(u.cap));
    for (let r = 0; r < u.count; r++) roomHasPairs[r] = springs[r] > 0;
    if (!n) return;
    for (let r = 0; r < u.count; r++) rs[r + 1] += rs[r];
    // раскладка по комнатам (устойчивая: порядок внутри комнаты — порядок setLinks, он отсортирован)
    const ta = s.ta, tb = s.tb, tw = s.tw, ts = s.tspring, pos = s.rp;
    for (let r = 0; r <= u.count; r++) pos[r] = rs[r];
    for (let q = 0; q < n; q++) { const r = s.lr[q], p = pos[r]++; ta[p] = s.a[q]; tb[p] = s.b[q]; tw[p] = s.w[q]; ts[p] = s.spring[q]; }
    for (let q = 0; q < n; q++) { s.a[q] = ta[q]; s.b[q] = tb[q]; s.w[q] = tw[q]; s.spring[q] = ts[q]; }
  }

  // ── ТАКТ 1 · ПОРЯДОК СИБЛИНГОВ ──
  // Дети одного родителя, связанные между собой (связь прямо между сиблингами, транзитивно), встают подряд: группа
  // занимает место своего первого члена в исходном порядке, остальные — в исходном порядке. kf/kn — обход сиблингов
  // укладчика (ориентация уже в них). → объект порядка (head/next/stamp/cur) или null (порядок не меняется).
  function find(s, x) { while (s.uf[x] !== x) { s.uf[x] = s.uf[s.uf[x]]; x = s.uf[x]; } return x; }
  function order(u, R, kf, kn) {
    const CFG = u.cfg;
    if (!CFG.linkLayoutEnabled || CFG.linkLayoutSiblingOrder === false) return null;
    const s = regOf(u); if (!s.n) return null;
    const q0 = s.rs[R], q1 = s.rs[R + 1]; if (q1 <= q0) return null;
    const cur = ++s.ordCur; let pn = 0, any = 0;
    for (let q = q0; q < q1; q++) {
      const a = s.a[q], b = s.b[q], p = u.parentIdx[a];
      if (p < 0 || p !== u.parentIdx[b]) continue;
      if (s.ufStamp[a] !== cur) { s.ufStamp[a] = cur; s.uf[a] = a; }
      if (s.ufStamp[b] !== cur) { s.ufStamp[b] = cur; s.uf[b] = b; }
      const ra = find(s, a), rb = find(s, b); if (ra !== rb) s.uf[rb] = ra;
      if (s.ordStamp[p] !== cur) { s.ordStamp[p] = cur; s.plist[pn++] = p; }
    }
    if (!pn) return null;
    const kids = s.B.kids;
    for (let t = 0; t < pn; t++) {
      const p = s.plist[t]; let k = 0;
      for (let c = kf(p); c >= 0; c = kn(c)) kids[k++] = c;
      let last = -1, head = -1;
      const emit = (c) => { s.emStamp[c] = cur; if (last < 0) head = c; else s.ordNext[last] = c; last = c; };
      for (let a = 0; a < k; a++) {
        const c = kids[a]; if (s.emStamp[c] === cur) continue;
        if (s.ufStamp[c] !== cur) { emit(c); continue; }
        const r = find(s, c);
        for (let b = a; b < k; b++) { const d = kids[b]; if (s.emStamp[d] !== cur && s.ufStamp[d] === cur && find(s, d) === r) emit(d); }
      }
      if (last >= 0) s.ordNext[last] = -1;
      s.ordHead[p] = head;
      for (let a = 0, c = head; c >= 0; a++, c = s.ordNext[c]) if (c !== kids[a]) { any++; break; }
    }
    stats(u).переставлено += any;
    return { head: s.ordHead, next: s.ordNext, stamp: s.ordStamp, cur };
  }

  // ── ТАКТ 2 · ПРУЖИНЫ ПО СВЯЗЯМ ──
  function hash01(i, g, k) { let h = Math.imul(i + 1, 374761393) ^ Math.imul(g + 7, 668265263) ^ Math.imul(k + 3, 2246822519); h = Math.imul(h ^ (h >>> 13), 1274126177); h ^= h >>> 16; return (h >>> 0) / 4294967296; }

  function island(u, R) {
    const CFG = u.cfg;
    if (!CFG.linkLayoutEnabled || CFG.linkLayoutForces === false) return;
    const s = regOf(u); if (!s.n || !s.springCount[R]) return;
    const q0 = s.rs[R], q1 = s.rs[R + 1];
    const t0 = performance.now(), B = s.B, CLSR = Graph.Universe.CLS.ROOM, V = CFG.layoutOrientation === 'v';
    const fl = u.flags, fc = u.firstChild, ns = u.nextSibling, rsc = u.rscale;
    // буфер острова: обход от тела комнаты в прямом порядке (родитель раньше детей); вложенная комната — лист-ящик
    // ── ШАГ 4: ПАМЯТЬ ПРОШЛОГО РЕЗУЛЬТАТА (тёплый старт, решение (а)) — по телу мира, в кадре острова. Действительна, если те же
    // поколение, комната, эпоха комнаты (сбрасывается, когда в комнате нет связей) и общая эпоха (выкл механики, ориентация).
    if (!s.pX || s.pX.length < u.count) {
      const c = Math.max(1024, u.count * 2), o = s.pX;
      const nX = new Float64Array(c), nY = new Float64Array(c), nG = new Int32Array(c).fill(-1), nR = new Int32Array(c).fill(-1), nE = new Int32Array(c), nGE = new Int32Array(c).fill(-1), nRE = new Int32Array(c);
      if (o) { nX.set(s.pX); nY.set(s.pY); nG.set(s.pG); nR.set(s.pR); nE.set(s.pE); nGE.set(s.pGE); nRE.set(s.roomEp); }
      s.pX = nX; s.pY = nY; s.pG = nG; s.pR = nR; s.pE = nE; s.pGE = nGE; s.roomEp = nRE;
    }
    if (s.ori !== V) { s.ori = V; s.gEp = (s.gEp | 0) + 1; }
    const bkCur = ++s.bkCur; let n = 0, sp = 0;
    const st = B.stk;
    for (let c = fc[R]; c >= 0; c = ns[c]) if ((fl[c] & 1) && !(fl[c] & F_FLOAT)) st[sp++] = c;   // корни острова: родитель в буфере −1
    while (sp > 0) {
      const i = st[--sp], k = n++;
      B.idx[k] = i; s.bk[i] = k; s.bkStamp[i] = bkCur;
      const p = u.parentIdx[i];
      B.par[k] = p >= 0 && s.bkStamp[p] === bkCur ? s.bk[p] : -1;
      const room = u.cls[i] === CLSR, sc = room ? 1 : (rsc[i] > 0 ? rsc[i] : 1);
      B.hw[k] = u.get_target_box_w(i) * sc * 0.5; B.hh[k] = u.get_target_box_h(i) * sc * 0.5;
      B.sx[k] = u.get_target_slot_x(i); B.sy[k] = u.get_target_slot_y(i);
      B.col[k] = room || !(u.get_target_morph(i) < 0.5) ? 1 : 0;
      B.dx[k] = 0; B.dy[k] = 0; B.mi[k] = -1;
      if (!room) for (let c = fc[i]; c >= 0; c = ns[c]) if ((fl[c] & 1) && !(fl[c] & F_FLOAT)) st[sp++] = c;
    }
    // ── v4 · STRESS MAJORIZATION (TZ_D42_v4_stress.md + дополнение исследования, шаг 1: правила 1–3, проекция роста) ──
    // Цель каждой пары — расстояние; нода за итерацию встаёт во взвешенное среднее «куда её хочет каждая пара» (Якоби).
    // Двигаются связанные, их предки до общего предка концов связи и поддеревья; остальные стоят ровно на местах дерева.
    const L0 = s.springCount[R], Fv = v4buf(s, n, 4 * n + 2 * L0 + Math.min(4 * L0 * L0, n * n) + 16);
    const Tx = Fv.Tx, Ty = Fv.Ty, X = Fv.X, Y = Fv.Y, act = Fv.act, dep = Fv.dep, lsum = Fv.lsum;
    let NX = Fv.NX, NY = Fv.NY, Xc = X, Yc = Y;
    // места дерева в кадре острова (корни — от тела комнаты), s̄ — средняя ДИАГОНАЛЬ (как на стенде исследования)
    let sbar = 0, nc = 0;
    for (let k = 0; k < n; k++) {
      const p = B.par[k];
      Tx[k] = (p < 0 ? 0 : Tx[p]) + B.sx[k]; Ty[k] = (p < 0 ? 0 : Ty[p]) + B.sy[k];
      dep[k] = p < 0 ? 0 : dep[p] + 1;
      Fv.g[k] = 2 * Math.sqrt(B.hw[k] * B.hw[k] + B.hh[k] * B.hh[k]);
      if (B.col[k]) { sbar += Fv.g[k]; nc++; }
      lsum[k] = 0; act[k] = 0;
    }
    sbar = nc ? sbar / nc : 1;
    // связи острова в буферных индексах
    const la = s.ta, lb = s.tb, lw = s.tw, cap = +CFG.linkWeightCap > 0 ? +CFG.linkWeightCap : 3;
    let L = 0;
    for (let q = q0; q < q1; q++) {
      if (!s.spring[q]) continue;
      const a = s.a[q], b = s.b[q]; if (s.bkStamp[a] !== bkCur || s.bkStamp[b] !== bkCur) continue;
      la[L] = s.bk[a]; lb[L] = s.bk[b]; lw[L] = Math.min(cap, s.w[q]); L++;
    }
    if (!L) { s.roomEp[R]++; return; }
    const wLink = CFG.wLink == null ? 3 : +CFG.wLink, wTree = CFG.wTree == null ? 1 : +CFG.wTree;
    const cLen = CFG.linkLenMul == null ? 1 : +CFG.linkLenMul;
    const bL = CFG.treeBeta == null ? 0.15 : +CFG.treeBeta, bU = CFG.treeBetaUnlinked == null ? 1 : +CFG.treeBetaUnlinked;
    // wLink = 0 — связи не действуют: дерево бит в бит (проверка плавности)
    if (!(wLink > 0)) { s.roomEp[R]++; return; }
    for (let l = 0; l < L; l++) { lsum[la[l]] += lw[l]; lsum[lb[l]] += lw[l]; }
    // активные: пути от концов связи вверх до общего предка (без него), затем поддеревья; корни острова — неподвижны
    for (let l = 0; l < L; l++) {
      let a = la[l], b = lb[l];
      while (a >= 0 && b >= 0 && dep[a] > dep[b]) { act[a] = 1; a = B.par[a]; }
      while (a >= 0 && b >= 0 && dep[b] > dep[a]) { act[b] = 1; b = B.par[b]; }
      while (a >= 0 && b >= 0 && a !== b) { act[a] = 1; act[b] = 1; a = B.par[a]; b = B.par[b]; }
    }
    let m = 0;
    for (let k = 0; k < n; k++) {
      const p = B.par[k];
      if (p >= 0 && act[p]) act[k] = 1;
      if (p < 0 || (u.detached && u.detached[B.idx[k]])) act[k] = 0;
      if (act[k]) m++;
    }
    if (!m) { s.roomEp[R]++; return; }
    // список связей по ноде (проверка «пара связана» — правило 1 раньше 2 и 3)
    const lh = Fv.lh, ln = Fv.ln; lh.fill(-1, 0, n);
    for (let l = 0; l < L; l++) { ln[2 * l] = lh[la[l]]; lh[la[l]] = 2 * l; ln[2 * l + 1] = lh[lb[l]]; lh[lb[l]] = 2 * l + 1; }
    const linkedTo = (i, j) => { for (let e = lh[i]; e >= 0; e = ln[e]) { const l = e >> 1; if ((e & 1 ? la[l] : lb[l]) === j) return true; } return false; };
    // пары: сначала список (концы, цель, вес, β), затем CSR по активным концам — обе стороны пары
    const PA = Fv.PA, PB = Fv.PB, PD = Fv.PD, PW = Fv.PW, PBt = Fv.PBt, PL = Fv.PL;
    let np = 0, lnk = 0;
    const addPair = (i, j, d, w, beta) => { if (!(d > 1e-9) || !(w > 0) || !(act[i] || act[j])) return; PA[np] = i; PB[np] = j; PD[np] = d; PW[np] = w; PBt[np] = beta; PL[np] = lnk; np++; };
    // ПОПРАВКА ХАБА (решение (в), §7 п. 6 исследования): цель «хаб–лист» × max(1, √deg/2), deg — число связей хаба;
    // linkHubOwnOnly — только если лист — ребёнок хаба. Вес связи — по исходной d* (не по растянутой).
    const degN = Fv.degN; degN.fill(0, 0, n);
    for (let l = 0; l < L; l++) { degN[la[l]]++; degN[lb[l]]++; }
    const hubOwn = CFG.linkHubOwnOnly !== false;
    const hubF = (a, b) => { const h = degN[a] >= degN[b] ? a : b, o = h === a ? b : a, dg = degN[h];
      if (hubOwn && B.par[o] !== h) return 1; return Math.max(1, Math.sqrt(dg) / 2); };
    const dsg = (a, b) => cLen * (Fv.g[a] + Fv.g[b]) / 2;
    for (let l = 0; l < L; l++) {   // правило 1: связь, цель d* · хаб, вес wLink·λ / d*²
      const a = la[l], b = lb[l], d0 = dsg(a, b), hf = hubF(a, b);
      lnk = hf; addPair(a, b, d0 * hf, wLink * lw[l] / (d0 * d0), 0); lnk = 0;
    }
    for (let k = 0; k < n; k++) {   // правила 2, 3: родитель и дед — расстояние как в дереве, вес κ / min(d, s̄)² (Б-1), + вектор β
      const p = B.par[k]; if (p < 0) continue;
      const lk = lsum[k] > 0;
      if (!linkedTo(k, p)) { const d = Math.hypot(Tx[k] - Tx[p], Ty[k] - Ty[p]), dm = Math.min(d, sbar); addPair(k, p, d, wTree / (dm * dm), (lk || lsum[p] > 0) ? bL : bU); }
      const g = B.par[p];
      if (g >= 0 && !linkedTo(k, g)) { const d = Math.hypot(Tx[k] - Tx[g], Ty[k] - Ty[g]), dm = Math.min(d, sbar); addPair(k, g, d, 0.5 * wTree / (dm * dm), (lk || lsum[g] > 0) ? bL : bU); }
    }
    // ПРАВИЛО 4: пути по графу связей, ≤ linkHops шагов, рёбра весом d*·хаб (по диагоналям, как у исследования). Пара — только
    // если её не дали правила 1–3. Через хаб с числом связей > linkHubCap пути не идут (O(deg²)). Источник — меньший индекс.
    { const H = CFG.linkHops == null ? 3 : +CFG.linkHops, hubCap = CFG.linkHubCap == null ? 16 : +CFG.linkHubCap;
      if (H >= 2) {
        const hd = Fv.hd, hp = Fv.hp, hst = Fv.hst, hq = Fv.hq;
        const isTree = (i, j) => B.par[i] === j || B.par[j] === i || (B.par[j] >= 0 && B.par[B.par[j]] === i) || (B.par[i] >= 0 && B.par[B.par[i]] === j);
        for (let src = 0; src < n; src++) {
          if (lh[src] < 0) continue;
          const cur = ++Fv.hcur; let qn = 0;
          hst[src] = cur; hd[src] = 0; hp[src] = 0; hq[qn++] = src;
          // по слоям шагов: Беллман–Форд с ограничением числа рёбер (графы малые)
          for (let step = 1; step <= H; step++) {
            const qn0 = qn;
            for (let z = 0; z < qn0; z++) {
              const v = hq[z]; if (hp[v] !== step - 1) continue;
              if (v !== src && degN[v] > hubCap) continue;
              for (let e = lh[v]; e >= 0; e = ln[e]) {
                const l = e >> 1, w2 = e & 1 ? la[l] : lb[l], dv = hd[v] + dsg(v, w2) * hubF(v, w2);
                if (hst[w2] !== cur) { hst[w2] = cur; hd[w2] = dv; hp[w2] = step; hq[qn++] = w2; }
                else if (dv < hd[w2] - 1e-9 && hp[w2] >= step) { hd[w2] = dv; hp[w2] = step; }
              }
            }
          }
          for (let z = 0; z < qn; z++) {
            const t = hq[z]; if (t <= src || hp[t] < 2) continue;
            if (linkedTo(src, t) || isTree(src, t)) continue;
            const d = hd[t]; addPair(src, t, d, wLink / (d * d), 0);
          }
        }
      }
    }
    const pS = Fv.pS, pO = Fv.pO, pDd = Fv.pDd, pWw = Fv.pWw, pBb = Fv.pBb, pLk = Fv.pLk;
    pS.fill(0, 0, n + 1);
    for (let q = 0; q < np; q++) { if (act[PA[q]]) pS[PA[q] + 1]++; if (act[PB[q]]) pS[PB[q] + 1]++; }
    for (let k = 0; k < n; k++) pS[k + 1] += pS[k];
    { const fp = Fv.fp; for (let k = 0; k <= n; k++) fp[k] = pS[k];
      for (let q = 0; q < np; q++) {
        const a = PA[q], b = PB[q];
        if (act[a]) { const e = fp[a]++; pO[e] = b; pDd[e] = PD[q]; pWw[e] = PW[q]; pBb[e] = PBt[q]; pLk[e] = PL[q]; }
        if (act[b]) { const e = fp[b]++; pO[e] = a; pDd[e] = PD[q]; pWw[e] = PW[q]; pBb[e] = PBt[q]; pLk[e] = PL[q]; }
      } }
    // d* ПО НАПРАВЛЕНИЮ (linkLenMode 'dir', ответ исследования к шагу 1): только у связей (правило 1), по текущему направлению пары —
    // для высоких карточек шаг шеренги ≈ d*, крайних тянет. d = (w_a + w_b)/2·|cos| + (h_a + h_b)/2·|sin| + g·(|cos| + |sin|),
    // g = margin·(s_a + s_b)/2, s = √(w·h). Вес связи — прежний (по диагоналям), меняется только цель.
    const dirD = CFG.linkLenMode === 'dir', gM = CFG.linkColliderMargin == null ? 0.25 : +CFG.linkColliderMargin;
    const dirLen = (a, b, dx, dy, r) => {
      if (!(r > 1e-9)) return cLen * (Fv.g[a] + Fv.g[b]) / 2;
      const c = Math.abs(dx) / r, sn = Math.abs(dy) / r;
      return cLen * ((B.hw[a] + B.hw[b]) * c + (B.hh[a] + B.hh[b]) * sn + gM * (2 * Math.sqrt(B.hw[a] * B.hh[a]) + 2 * Math.sqrt(B.hw[b] * B.hh[b])) / 2 * (c + sn));
    };
    // ── ШАГ 3: НЕПЕРЕСЕЧЕНИЕ + ПРАВИЛА 5, 6 ЧЕРЕЗ СЕТКУ (§5 ТЗ, отступ — вариант 1) ──
    // Сетка — хеш по ячейкам (типизированные массивы, без аллокаций в итерации), пересобирается каждую итерацию: n мал.
    // Ячейка не меньше наибольшего радиуса взаимодействия — 3×3 соседних ячеек хватает. Узелки (col = 0) не участвуют.
    const wOv = CFG.wOv == null ? 3 : +CFG.wOv, wU = CFG.wU == null ? 0.3 : +CFG.wU, kU = CFG.unlinkedMul == null ? 1.3 : +CFG.unlinkedMul;
    let maxG = 0; for (let k = 0; k < n; k++) if (B.col[k] && Fv.g[k] > maxG) maxG = Fv.g[k];
    const cs = Math.max(1e-6, maxG * Math.max(1 + 2 * gM, kU) * 1.05), ics = 1 / cs;
    let gsz = 16; while (gsz < 2 * n) gsz <<= 1;
    if (Fv.gh.length < gsz) Fv.gh = new Int32Array(gsz);
    const gh = Fv.gh, gn = Fv.gn, gmask = gsz - 1;
    const gkey = (cx, cy) => (Math.imul(cx, 92837111) ^ Math.imul(cy, 689287499)) & gmask;
    const gridBuild = (XX, YY) => { gh.fill(-1, 0, gsz);
      for (let k = 0; k < n; k++) { if (!B.col[k]) continue; const h = gkey(Math.floor(XX[k] * ics), Math.floor(YY[k] * ics)); gn[k] = gh[h]; gh[h] = k; } };
    const sq = Fv.sq || (Fv.sq = new Float64Array(n)); if (sq.length < n) Fv.sq = new Float64Array(n);
    const SQ = Fv.sq; for (let k = 0; k < n; k++) SQ[k] = 2 * Math.sqrt(B.hw[k] * B.hh[k]);   // √(w·h) в полных размерах
    // пара в правилах 1–4 (есть в списке k) — правила 5, 6 её не трогают
    const inPairs = (k, j) => { for (let e = pS[k]; e < pS[k + 1]; e++) if (pO[e] === j) return true; return false; };
    const wnOf = (k) => wLink * lsum[k];
    // минимум центров по направлению (c, s): размеры + отступ; связанная — без отступа; «не дальше, чем в дереве», если пара
    // слабо связана (ovTarget стенда исследования: у неактивного конца — min(полный, расстояние в дереве))
    const ovMin = (k, j, c, sn) => {
      const lk = linkedTo(k, j), pad = lk ? 0 : gM * (SQ[k] + SQ[j]);
      const full = (B.hw[k] + B.hw[j]) * c + (B.hh[k] + B.hh[j]) * sn + pad * (c + sn);
      if (lk) return full;
      const td = Math.hypot(Tx[k] - Tx[j], Ty[k] - Ty[j]), base = full < td ? full : td;
      if (!act[k] || !act[j]) return base;
      const al = Math.min(1, Math.max(wnOf(k), wnOf(j)));
      return base + al * (full - base);
    };
    // напряжение (мера приёмки): Σ w·(r − d)² + β·w·|Δ − Δдерева|², без якоря и без непересечения (А-6)
    let fX = Tx, fY = Ty;
    const stressOf = (XX, YY) => {
      let e = 0;
      for (let q = 0; q < np; q++) {
        const a = PA[q], b = PB[q], dx = XX[a] - XX[b], dy = YY[a] - YY[b], rr = Math.sqrt(dx * dx + dy * dy);
        // 'dir': цель связи берётся по направлению ИТОГА (fx, fy) для обоих замеров — сравнение одной функцией (иначе дерево
        // меряется своей целью, итог — своей, и «не хуже дерева» отклоняет верный результат)
        let tgt = PD[q];
        if (dirD && PL[q] > 0) { const ex = fX[a] - fX[b], ey = fY[a] - fY[b]; tgt = dirLen(a, b, ex, ey, Math.sqrt(ex * ex + ey * ey)) * PL[q]; }
        const r = rr - tgt;
        e += PW[q] * r * r;
        if (PBt[q] > 0) { const ex = dx - (Tx[a] - Tx[b]), ey = dy - (Ty[a] - Ty[b]); e += PW[q] * PBt[q] * (ex * ex + ey * ey); }
      }
      return e;
    };
    // итерации Якоби + проекция роста; стоп — «спокойно solverCalmIters подряд» и не раньше solverMinIt (А-4);
    // таймаут — только страховка: недосчитанный X не пишется (А-1)
    // старт: X⁰ = прошлое у активных с действительным прошлым, иначе дерево; якорь — к нему же (у кого нет — к дереву)
    const AX = Fv.AX || (Fv.AX = new Float64Array(Fv.Tx.length)), AY = Fv.AY || (Fv.AY = new Float64Array(Fv.Tx.length));
    if (AX.length < n) { Fv.AX = new Float64Array(Fv.Tx.length); Fv.AY = new Float64Array(Fv.Tx.length); }
    const aX = Fv.AX, aY = Fv.AY, gen = u.gen, rEp = s.roomEp[R], gE = s.gEp | 0, warmOn = CFG.linkWarmStart !== false;
    let warm = 0;
    for (let k = 0; k < n; k++) {
      const i = B.idx[k];
      if (warmOn && act[k] && s.pG[i] === (gen ? gen[i] | 0 : 0) && s.pR[i] === R && s.pE[i] === rEp && s.pGE[i] === gE) { aX[k] = s.pX[i]; aY[k] = s.pY[i]; warm++; }
      else { aX[k] = Tx[k]; aY[k] = Ty[k]; }
      Xc[k] = aX[k]; Yc[k] = aY[k];
    }
    const mu0 = CFG.mu0 == null ? 1 : +CFG.mu0, muK = mu0 / (sbar * sbar);
    const ws = rsc[B.idx[0]] > 0 ? rsc[B.idx[0]] : 1;
    const stop = (CFG.solverStopPx == null ? 0.05 : +CFG.solverStopPx) * ws;   // 0.05 — не останавливаться на плато
    const omg = CFG.solverOmega == null ? 0.7 : +CFG.solverOmega;
    const maxIt = CFG.solverMaxIt == null ? 300 : +CFG.solverMaxIt, calmN = CFG.solverCalmIters == null ? 20 : +CFG.solverCalmIters;
    const minIt = warm > 0 ? (CFG.solverMinItWarm == null ? 60 : +CFG.solverMinItWarm) : (CFG.solverMinItCold == null ? 20 : +CFG.solverMinItCold), tmo = CFG.solverTimeoutMs == null ? 100 : +CFG.solverTimeoutMs;
    const ST = stats(u);
    let it = 0, calm = 0, timedOut = false, capped = true;
    // ОТЛАДКА (стенд): u._lfDbg = {} → пары каждого активного на первой итерации и итог решателя (до записи). Выкл — одна проверка на остров.
    const DBG = u._lfDbg || null;
    if (DBG) { DBG.pairs = []; DBG.sbar = sbar;
      for (let k = 0; k < n; k++) { if (!act[k]) continue;
        for (let e = pS[k]; e < pS[k + 1]; e++) { const j = pO[e], dx = Tx[k] - Tx[j], dy = Ty[k] - Ty[j], r = Math.hypot(dx, dy) || 1, w = pWw[e], d = pDd[e];
          DBG.pairs.push({ k: B.idx[k], j: B.idx[j], d, r, w, beta: pBb[e], cx: w * (Tx[j] + d * dx / r - Tx[k]), cy: w * (Ty[j] + d * dy / r - Ty[k]) }); } } }
    let muT = muK;
    for (; it < maxIt; it++, muT *= 0.9) {
      if ((it & 15) === 15 && performance.now() - t0 > tmo) { timedOut = true; capped = false; break; }
      gridBuild(Xc, Yc);
      for (let k = 0; k < n; k++) {
        if (!act[k]) { NX[k] = Tx[k]; NY[k] = Ty[k]; continue; }
        let sx = 0, sy = 0, den = 0;
        const xk = Xc[k], yk = Yc[k];
        for (let e = pS[k]; e < pS[k + 1]; e++) {
          const j = pO[e]; let dx = xk - Xc[j], dy = yk - Yc[j], r = Math.sqrt(dx * dx + dy * dy);
          if (r < 1e-9) { dx = hash01(k, j, 1) - 0.5; dy = hash01(j, k, 2) - 0.5; r = Math.sqrt(dx * dx + dy * dy) || 1; }
          const w = pWw[e], d = dirD && pLk[e] > 0 ? dirLen(k, j, dx, dy, r) * pLk[e] : pDd[e];
          sx += w * (Xc[j] + d * dx / r); sy += w * (Yc[j] + d * dy / r); den += w;
          const bt = pBb[e]; if (bt > 0) { const wv = w * bt; sx += wv * (Xc[j] + Tx[k] - Tx[j]); sy += wv * (Yc[j] + Ty[k] - Ty[j]); den += wv; }
        }
        if (B.col[k]) {
          const cx0 = Math.floor(xk * ics), cy0 = Math.floor(yk * ics);
          for (let gy = -1; gy <= 1; gy++) for (let gx = -1; gx <= 1; gx++) {
            for (let j = gh[gkey(cx0 + gx, cy0 + gy)]; j >= 0; j = gn[j]) {
              if (j === k) continue;
              const jx = Math.floor(Xc[j] * ics), jy = Math.floor(Yc[j] * ics);
              if (jx !== cx0 + gx || jy !== cy0 + gy) continue;   // коллизия хеша — чужая ячейка, её обойдём своим ключом
              let dx = xk - Xc[j], dy = yk - Yc[j], r = Math.sqrt(dx * dx + dy * dy);
              if (r < 1e-9) { dx = hash01(k, j, 1) - 0.5; dy = hash01(j, k, 2) - 0.5; r = Math.sqrt(dx * dx + dy * dy) || 1; }
              const c = Math.abs(dx) / r, sn = Math.abs(dy) / r;
              // непересечение — для всех пар
              const dm = ovMin(k, j, c, sn);
              if (r < dm) { const w = wOv / (dm * dm); sx += w * (Xc[j] + dm * dx / r); sy += w * (Yc[j] + dm * dy / r); den += w; }
              // правила 5, 6 — односторонние, только у пар вне 1–4
              if (inPairs(k, j)) continue;
              const td = Math.hypot(Tx[k] - Tx[j], Ty[k] - Ty[j]);
              let d6;
              if (lsum[k] > 0 || lsum[j] > 0) { const al = Math.min(1, Math.max(wnOf(k), wnOf(j))), d5 = kU * (Fv.g[k] + Fv.g[j]) / 2; d6 = td + al * (d5 - td); }
              else d6 = td;
              if (r < d6 && d6 > 1e-9) { const w = wU / (d6 * d6); sx += w * (Xc[j] + d6 * dx / r); sy += w * (Yc[j] + d6 * dy / r); den += w; }
            }
          }
        }
        if (muT > 1e-12 * muK) { sx += muT * aX[k]; sy += muT * aY[k]; den += muT; }   // тающий якорь μ(t) = mu0·0.9^t/s̄²
        if (den > 0) { NX[k] = sx / den; NY[k] = sy / den; } else { NX[k] = xk; NY[k] = yk; }
        // затухание шага (исследование, ответ по хабу): X ← X + ω·(NX − X) — гасит колебание Якоби с периодом 2
        NX[k] = xk + omg * (NX[k] - xk); NY[k] = yk + omg * (NY[k] - yk);
      }
      // «ребёнок не ближе к родителю по оси роста, чем в дереве»: родители раньше детей (порядок буфера)
      for (let k = 0; k < n; k++) {
        if (!act[k]) continue; const p = B.par[k]; if (p < 0) continue;
        if (V) { const mn = NY[p] + (Ty[k] - Ty[p]); if (NY[k] < mn) NY[k] = mn; }
        else { const mn = NX[p] + (Tx[k] - Tx[p]); if (NX[k] < mn) NX[k] = mn; }
      }
      let mx = 0;
      for (let k = 0; k < n; k++) { if (!act[k]) continue; const a = Math.abs(NX[k] - Xc[k]), b = Math.abs(NY[k] - Yc[k]); if (a > mx) mx = a; if (b > mx) mx = b; }
      { const t1 = Xc; Xc = NX; NX = t1; const t2 = Yc; Yc = NY; NY = t2; }
      calm = mx < stop ? calm + 1 : 0;
      if (calm >= calmN && it + 1 >= minIt) { it++; capped = false; break; }
    }
    // ФИНАЛ: развести остаток (как separate() стенда исследования) — по меньшей оси перекрытия, с зазором linkSepPadPx (мир
    // уровня острова); активный против неподвижного едет целиком, два активных — пополам; затем проекция роста.
    if (CFG.linkSepFinal !== false) {
      const PADs = (CFG.linkSepPadPx == null ? 10 : +CFG.linkSepPadPx) * ws;
      let ovr = 0;
      for (let pass = 0; pass < 8; pass++) {
        gridBuild(Xc, Yc); let any = 0;
        for (let k = 0; k < n; k++) {
          if (!act[k] || !B.col[k]) continue;
          const cx0 = Math.floor(Xc[k] * ics), cy0 = Math.floor(Yc[k] * ics);
          for (let gy = -1; gy <= 1; gy++) for (let gx = -1; gx <= 1; gx++) {
            for (let j = gh[gkey(cx0 + gx, cy0 + gy)]; j >= 0; j = gn[j]) {
              if (j === k || (act[j] && j < k)) continue;
              const dx = Xc[j] - Xc[k], dy = Yc[j] - Yc[k];
              const ox = B.hw[k] + B.hw[j] + PADs - Math.abs(dx), oy = B.hh[k] + B.hh[j] + PADs - Math.abs(dy);
              if (ox <= 0 || oy <= 0) continue;
              any++;
              const fk = act[j] ? 0.5 : 1, fj = act[j] ? 0.5 : 0;
              if (ox < oy) { const sg = dx > 0 ? 1 : dx < 0 ? -1 : (hash01(k, j, 3) > 0.5 ? 1 : -1); Xc[k] -= sg * ox * fk; Xc[j] += sg * ox * fj; }
              else { const sg = dy > 0 ? 1 : dy < 0 ? -1 : (hash01(j, k, 4) > 0.5 ? 1 : -1); Yc[k] -= sg * oy * fk; Yc[j] += sg * oy * fj; }
            }
          }
        }
        for (let k = 0; k < n; k++) {
          if (!act[k]) continue; const p = B.par[k]; if (p < 0) continue;
          if (V) { const mn = Yc[p] + (Ty[k] - Ty[p]); if (Yc[k] < mn) Yc[k] = mn; }
          else { const mn = Xc[p] + (Tx[k] - Tx[p]); if (Xc[k] < mn) Xc[k] = mn; }
        }
        ovr = any; if (!any) break;
      }
      ST.финалНаложений = ovr;
    }
    fX = Xc; fY = Yc;
    const e0 = stressOf(Tx, Ty), e1 = stressOf(Xc, Yc);
    if (DBG) { DBG.out = []; for (let k = 0; k < n; k++) DBG.out.push({ i: B.idx[k], act: act[k], tx: Tx[k], ty: Ty[k], x: Xc[k], y: Yc[k] }); }
    const keep = !timedOut && e1 <= e0 + 1e-9 * (1 + e0);
    if (keep) for (let k = 0; k < n; k++) {
      if (!act[k]) continue; const p = B.par[k];
      u.set_target_slot(B.idx[k], Xc[k] - (p < 0 ? 0 : Xc[p]), Yc[k] - (p < 0 ? 0 : Yc[p]));
      { const i = B.idx[k]; s.pX[i] = Xc[k]; s.pY[i] = Yc[k]; s.pG[i] = gen ? gen[i] | 0 : 0; s.pR[i] = R; s.pE[i] = rEp; s.pGE[i] = gE; }
      if (u.wake) u.wake(B.idx[k]);
    }
    const ms = performance.now() - t0;
    ST.островов++; ST.итераций += it; ST.мс += ms; if (ms > ST.мсМакс) ST.мсМакс = ms;
    ST.движимых += m; ST.активных = m; ST.тёплых = warm; ST.пар = np; ST.стрессДерево = e0; ST.стрессИтог = e1; ST.sbar = sbar; ST.итерацийПоследний = it;
    if (!keep && !timedOut) ST.безВыигрыша++;
    if (capped) ST.капов++;
    if (timedOut) { ST.таймаутов++; console.warn('[Intergentum] linkforce: таймаут такта 2, комната ' + R + ' (' + ms.toFixed(1) + ' мс)'); }
  }

  Graph.LinkForce = { setKeys, hasLinks, prepare, order, island, _regOf: regOf };
})();
