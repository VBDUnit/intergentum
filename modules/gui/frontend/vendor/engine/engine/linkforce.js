// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* R26 · linkforce.js — Д-42 · ДОПОЛНЕНИЕ УКЛАДКИ ДЕРЕВА ПО СВЯЗЯМ (TZ_D42_v3_gibridnaya_ukladka.md, решения автора 09–10.11).

   Укладка — по-прежнему дерево (contour.js). Связи меняют её только в двух местах, оба — внутри расчёта мест укладки,
   в том же скоупе целей и в том же такте, что дерево. Состояния между перекладками нет: старт всегда от дерева.
     такт 1 · order()  — порядок сиблингов: связанные между собой дети одного родителя встают в шеренге подряд;
     такт 2 · island() — пружины по связям: двигаются ТОЛЬКО тела со связями (внутри комнаты), их поддеревья едут с ними
                         (слот ребёнка — относительно родителя). Все остальные стоят на местах дерева и служат препятствиями.
   Связей в комнате нет / механика выключена → обе функции выходят на первой проверке; укладка бит-в-бит дерево.
   Вложенные комнаты решаются раньше внешних (порядок островов — demiurge.relayoutForest); снаружи комната — ящик.
   Межкомнатные связи не учитываются (решение автора). Буферы — типизированные массивы, выделяются при росте ёмкости. */
(function () {
  const R26 = (window.R26 = window.R26 || {});
  if (R26.__loaded_linkforce) return;
  R26.__loaded_linkforce = 1;
  const F_FLOAT = 128;

  const REG = new WeakMap();
  function regOf(u) {
    let s = REG.get(u);
    if (!s) { s = { keys: null, n: 0, cap: 0, ordCur: 0, a: new Int32Array(0) }; grow(s, 64); REG.set(u, s); }
    if (s.cap < u.cap) {
      const c = u.cap;
      s.rs = new Int32Array(c + 1); s.rp = new Int32Array(c + 1);          // CSR связей по комнатам: [rs[R], rs[R+1])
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
  }
  function stats(u) {
    return u.stats.linkForce || (u.stats.linkForce = { островов: 0, итераций: 0, мс: 0, мсМакс: 0, движимых: 0, капов: 0, таймаутов: 0, наложенийОсталось: 0, переставлено: 0, безВыигрыша: 0 });
  }
  // ключи связей хозяина (engine.setLinks) — общие на мир
  function setKeys(u, L) { regOf(u).keys = L; }

  // участник связи: живое тело-нода прямо в комнате (не комната, не узелок, не парящее, не оторванное)
  function eligible(u, i) {
    return i >= 0 && (u.flags[i] & 1) && !(u.flags[i] & F_FLOAT) && u.cls[i] !== R26.Universe.CLS.ROOM &&
      !(u.get_target_morph(i) < 0.5) && !(u.detached && u.detached[i]) && u.roomIdx[i] >= 0;
  }
  // На такт укладки: ключи → индексы; только связи с обоими концами в одной комнате; CSR по комнатам.
  function prepare(u, demiurge) {
    const s = regOf(u), CFG = u.cfg, L = s.keys; s.n = 0;
    if (!CFG.linkLayoutEnabled || !L || !L.length) return;
    grow(s, L.length);
    const res = (k) => {
      if (k.charCodeAt(0) === 97) return demiurge.bodyOfActivity(k.slice(2));          // 'a:'
      const d = k.indexOf('.'), i = +k.slice(2, d), g = +k.slice(d + 1);
      return i >= 0 && i < u.count && (u.flags[i] & 1) && (u.gen[i] | 0) === g ? i : -1;
    };
    const rs = s.rs; rs.fill(0, 0, u.count + 1);
    let n = 0;
    for (let q = 0; q < L.length; q++) {
      const ia = res(L[q][0]), ib = res(L[q][1]);
      if (ia === ib || !eligible(u, ia) || !eligible(u, ib) || u.roomIdx[ia] !== u.roomIdx[ib]) continue;
      s.a[n] = ia; s.b[n] = ib; s.w[n] = L[q][2]; s.lr[n] = u.roomIdx[ia]; rs[u.roomIdx[ia] + 1]++; n++;
    }
    s.n = n;
    if (!n) return;
    for (let r = 0; r < u.count; r++) rs[r + 1] += rs[r];
    // раскладка по комнатам (устойчивая: порядок внутри комнаты — порядок setLinks, он отсортирован)
    const ta = s.ta, tb = s.tb, tw = s.tw, pos = s.rp;
    for (let r = 0; r <= u.count; r++) pos[r] = rs[r];
    for (let q = 0; q < n; q++) { const r = s.lr[q], p = pos[r]++; ta[p] = s.a[q]; tb[p] = s.b[q]; tw[p] = s.w[q]; }
    for (let q = 0; q < n; q++) { s.a[q] = ta[q]; s.b[q] = tb[q]; s.w[q] = tw[q]; }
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
    const s = regOf(u); if (!s.n) return;
    const q0 = s.rs[R], q1 = s.rs[R + 1]; if (q1 <= q0) return;
    const t0 = performance.now(), B = s.B, CLSR = R26.Universe.CLS.ROOM, V = CFG.layoutOrientation === 'v';
    const fl = u.flags, fc = u.firstChild, ns = u.nextSibling, rsc = u.rscale;
    // буфер острова: обход от тела комнаты в прямом порядке (родитель раньше детей); вложенная комната — лист-ящик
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
    // движимые: концы связей комнаты, кроме корней острова (их слот задаёт комната) — они остаются концами пружин
    let m = 0;
    for (let q = q0; q < q1; q++) for (let e = 0; e < 2; e++) {
      const i = e ? s.b[q] : s.a[q]; if (s.bkStamp[i] !== bkCur) continue;
      const k = s.bk[i]; if (B.mi[k] >= 0 || B.par[k] < 0) continue;
      B.mi[k] = m; B.mv[m++] = k;
    }
    if (!m) return;
    // владелец (ближайший движимый предок-или-сам) и ближайший движимый предок; список «чужих» тел — едут с владельцем
    let on = 0, sbar = 0, nc = 0;
    for (let k = 0; k < n; k++) {
      const p = B.par[k];
      B.anc[k] = p < 0 ? -1 : (B.mi[p] >= 0 ? p : B.anc[p]);
      B.own[k] = B.mi[k] >= 0 ? k : (p < 0 ? -1 : B.own[p]);
      if (B.own[k] >= 0) B.owned[on++] = k;
      if (B.col[k]) { sbar += B.hw[k] + B.hh[k]; nc++; }
    }
    B.ownedN = on;
    sbar = nc ? sbar / nc : 1;
    // положения: неподвижные — один раз
    for (let k = 0; k < n; k++) { const p = B.par[k]; B.px[k] = (p < 0 ? 0 : B.px[p]) + B.sx[k]; B.py[k] = (p < 0 ? 0 : B.py[p]) + B.sy[k]; }
    const placeOwned = () => { for (let t = 0; t < on; t++) { const k = B.owned[t], p = B.par[k]; B.px[k] = (p < 0 ? 0 : B.px[p]) + B.sx[k] + B.dx[k]; B.py[k] = (p < 0 ? 0 : B.py[p]) + B.sy[k] + B.dy[k]; } };
    // пады пары: поперёк роста — сумма padY (как зазор сиблингов дерева), вдоль роста — 0 (дерево по этой оси пад не гарантирует)
    const padY = u.padY;
    for (let k = 0; k < n; k++) { const g = padY[B.idx[k]] || 0; if (V) { B.gx[k] = g; B.gy[k] = 0; } else { B.gx[k] = 0; B.gy[k] = g; } }
    // связи острова в буферных индексах + соседи движимых (CSR) для «не отталкивать связанных»
    let L = 0;
    const adjS = B.adjS, adjL = s.adjL, la = s.ta, lb = s.tb, lw = s.tw; adjS.fill(0, 0, m + 1);
    for (let q = q0; q < q1; q++) {
      const a = s.a[q], b = s.b[q]; if (s.bkStamp[a] !== bkCur || s.bkStamp[b] !== bkCur) continue;
      const ka = s.bk[a], kb = s.bk[b];
      la[L] = ka; lb[L] = kb; lw[L] = Math.min(+CFG.linkWeightCap > 0 ? +CFG.linkWeightCap : 3, s.w[q]); L++;
      if (B.mi[ka] >= 0) adjS[B.mi[ka] + 1]++;
      if (B.mi[kb] >= 0) adjS[B.mi[kb] + 1]++;
    }
    for (let t = 0; t < m; t++) adjS[t + 1] += adjS[t];
    { const fillp = s.rp; for (let t = 0; t <= m; t++) fillp[t] = adjS[t];
      for (let l = 0; l < L; l++) { const ma = B.mi[la[l]], mb = B.mi[lb[l]]; if (ma >= 0) adjL[fillp[ma]++] = lb[l]; if (mb >= 0) adjL[fillp[mb]++] = la[l]; } }

    // сетка неподвижных препятствий (их места не меняются весь такт)
    const cellSz = 2 * sbar, inv = 1 / cellSz;
    let H = 16; while (H < 2 * n) H <<= 1;
    if (B.cnt.length < H + 1) { B.cnt = new Int32Array(H + 1); B.start = new Int32Array(H + 1); }
    const cnt = B.cnt, start = B.start; cnt.fill(0, 0, H + 1);
    const hk = (cx, cy) => (Math.imul(cx, 73856093) ^ Math.imul(cy, 19349663)) & (H - 1);
    let nb = 0, ni = 0;
    const cellsOf = (k, fn) => {
      const x0 = Math.floor((B.px[k] - B.hw[k] - B.gx[k]) * inv), x1 = Math.floor((B.px[k] + B.hw[k] + B.gx[k]) * inv);
      const y0 = Math.floor((B.py[k] - B.hh[k] - B.gy[k]) * inv), y1 = Math.floor((B.py[k] + B.hh[k] + B.gy[k]) * inv);
      for (let cy = y0; cy <= y1; cy++) for (let cx = x0; cx <= x1; cx++) fn(hk(cx, cy));
    };
    const spanBig = (k) => (B.hw[k] + B.gx[k]) * 2 * inv > 4 || (B.hh[k] + B.gy[k]) * 2 * inv > 4;
    for (let k = 0; k < n; k++) {
      if (!B.col[k] || B.own[k] >= 0) continue;
      if (spanBig(k)) { B.big[nb++] = k; continue; }
      cellsOf(k, (h) => { cnt[h + 1]++; ni++; });
    }
    for (let h = 0; h < H; h++) cnt[h + 1] += cnt[h];
    if (B.items.length < ni) B.items = new Int32Array(Math.max(ni, 16));
    for (let h = 0; h <= H; h++) start[h] = cnt[h];
    for (let k = 0; k < n; k++) {
      if (!B.col[k] || B.own[k] >= 0 || spanBig(k)) continue;
      cellsOf(k, (h) => { B.items[start[h]++] = k; });
    }
    // контакт пары (a — с владельцем, b — любой коллайдер другого владельца): проникновение → сдвиг владельцев
    let conflicts = 0;
    const depthBias = CFG.linkContactDepthBias == null ? 2 : +CFG.linkContactDepthBias;
    const touch = (a, b) => {
      const oa = B.own[a], ob = B.own[b];
      if (oa === ob) return;
      const ddx = B.px[b] - B.px[a], ddy = B.py[b] - B.py[a];
      const ox = B.hw[a] + B.hw[b] + Math.max(B.gx[a], B.gx[b]) * 2 - Math.abs(ddx);
      const oy = B.hh[a] + B.hh[b] + Math.max(B.gy[a], B.gy[b]) * 2 - Math.abs(ddy);
      if (!(ox > 1e-6 && oy > 1e-6)) return;
      conflicts++;
      const share = ob >= 0 ? 0.5 : 1;
      // ось развода: поперёк роста предпочтительнее (вдоль роста владелец к родителю не пойдёт — клэмп — и уехал бы прочь)
      if (V ? (ox < oy * depthBias) : (ox * depthBias < oy)) { const sg = ddx > 0 || (ddx === 0 && a < b) ? 1 : -1, v = sg * ox * share; B.dx[oa] -= v; if (ob >= 0) B.dx[ob] += v; }
      else { const sg = ddy > 0 || (ddy === 0 && a < b) ? 1 : -1, v = sg * oy * share; B.dy[oa] -= v; if (ob >= 0) B.dy[ob] += v; }
    };
    const contactPass = () => {
      conflicts = 0;
      placeOwned();
      const mark = B.mark;
      for (let t = 0; t < on; t++) {
        const a = B.owned[t]; if (!B.col[a]) continue;
        const cur = ++B.markCur;
        cellsOf(a, (h) => { for (let p = cnt[h]; p < cnt[h + 1]; p++) { const b = B.items[p]; if (mark[b] === cur) continue; mark[b] = cur; touch(a, b); } });
        for (let q = 0; q < nb; q++) touch(a, B.big[q]);
        for (let t2 = t + 1; t2 < on; t2++) { const b = B.owned[t2]; if (B.col[b]) touch(a, b); }
      }
      clampDepth();
      return conflicts;
    };
    // «ребёнок не ближе к родителю, чем в дереве»: сдвиг вдоль роста только от родителя
    const clampDepth = () => { for (let t = 0; t < m; t++) { const k = B.mv[t]; if (V) { if (B.dy[k] < 0) B.dy[k] = 0; } else if (B.dx[k] < 0) B.dx[k] = 0; } };

    // константы — доли s̄ острова (во вложенных комнатах масштаб учтён сам)
    const Lr = (CFG.linkLenMul == null ? 1.5 : +CFG.linkLenMul) * sbar, kL = CFG.linkSpringK == null ? 0.06 : +CFG.linkSpringK;
    const kR = (CFG.repelK == null ? 0.33 : +CFG.repelK) * sbar * sbar, Rc = (CFG.repelRangeMul == null ? 7.5 : +CFG.repelRangeMul) * sbar;
    const aD = CFG.anchorLinkedDepth == null ? 0.004 : +CFG.anchorLinkedDepth, aS = CFG.anchorLinkedSib == null ? 0.002 : +CFG.anchorLinkedSib;
    const kick = (CFG.linkKick == null ? 0.1 : +CFG.linkKick) * sbar, cool = CFG.solverCool == null ? 0.988 : +CFG.solverCool;
    const maxIt = CFG.solverMaxIters == null ? 600 : +CFG.solverMaxIters, tmo = CFG.solverTimeoutMs == null ? 100 : +CFG.solverTimeoutMs;
    const passes = CFG.linkContactPasses == null ? 4 : +CFG.linkContactPasses;
    let T = 0.42 * sbar; const Tmin = 0.00035 * sbar, stopD = 0.0005 * sbar;
    // толчок вдоль роста (детерминированный, по телу и поколению): ломает симметрию шеренги, как в игрушке
    for (let t = 0; t < m; t++) { const k = B.mv[t], i = B.idx[k], v = kick * hash01(i, u.gen[i] | 0, 0); if (V) B.dy[k] += v; else B.dx[k] += v; }
    const ST = stats(u);
    let it = 0, calm = 0, capped = false, timedOut = false;
    for (; it < maxIt; it++) {
      if ((it & 15) === 15 && performance.now() - t0 > tmo) { timedOut = true; break; }
      placeOwned();
      for (let t = 0; t < m; t++) { const k = B.mv[t]; B.fx[k] = -(V ? aS : aD) * B.dx[k]; B.fy[k] = -(V ? aD : aS) * B.dy[k]; }
      for (let l = 0; l < L; l++) {
        const a = la[l], b = lb[l], ddx = B.px[b] - B.px[a], ddy = B.py[b] - B.py[a], d = Math.sqrt(ddx * ddx + ddy * ddy) + 1e-6;
        const f = kL * lw[l] * (d - Lr), ux = ddx / d * f, uy = ddy / d * f;
        if (B.mi[a] >= 0) { B.fx[a] += ux; B.fy[a] += uy; }
        if (B.mi[b] >= 0) { B.fx[b] -= ux; B.fy[b] -= uy; }
      }
      for (let t = 0; t < m; t++) {
        const a = B.mv[t];
        for (let t2 = t + 1; t2 < m; t2++) {
          const b = B.mv[t2], ddx = B.px[b] - B.px[a], ddy = B.py[b] - B.py[a], d2 = ddx * ddx + ddy * ddy;
          if (d2 > Rc * Rc) continue;
          let linked = false; for (let q = adjS[t]; q < adjS[t + 1]; q++) if (adjL[q] === b) { linked = true; break; }
          if (linked) continue;
          const d = Math.sqrt(d2) + 1e-6, f = kR / d, ux = ddx / d * f, uy = ddy / d * f;
          B.fx[a] -= ux; B.fy[a] -= uy; B.fx[b] += ux; B.fy[b] += uy;
        }
      }
      // шаг: кламп по температуре; абсолютный ход → относительный (вычесть ход ближайшего движимого предка)
      let mx = 0;
      for (let t = 0; t < m; t++) {
        const k = B.mv[t], f = Math.sqrt(B.fx[k] * B.fx[k] + B.fy[k] * B.fy[k]), sc = f > T ? T / f : 1;
        B.Dx[k] = B.fx[k] * sc; B.Dy[k] = B.fy[k] * sc; const dd = f * sc; if (dd > mx) mx = dd;
      }
      for (let t = 0; t < m; t++) { const k = B.mv[t], a = B.anc[k]; B.dx[k] += B.Dx[k] - (a >= 0 ? B.Dx[a] : 0); B.dy[k] += B.Dy[k] - (a >= 0 ? B.Dy[a] : 0); }
      clampDepth();
      for (let p = 0; p < passes; p++) if (!contactPass()) break;
      T = T * cool; if (T < Tmin) { it++; break; }
      if (mx < stopD) { if (++calm >= 3) { it++; break; } } else calm = 0;
    }
    if (it >= maxIt) capped = true;
    // выход без наложений: разведение до нуля (кап проходов; таймаут — тот же)
    let left = 0;
    for (let p = 0; p < 64; p++) { left = contactPass(); if (!left) break; if (performance.now() - t0 > tmo) { timedOut = true; break; } }
    // ВЫИГРЫШ ОБЯЗАТЕЛЕН: сумма взвешенных длин связей должна сократиться хотя бы на linkMinGain (доля) против дерева,
    // иначе дерево остаётся как есть (там, где места рядом нет — например, связанные уже стоят подряд, — силы только
    // растащили бы). Связанный против дерева: та же сумма по местам дерева (dx = dy = 0).
    const lenSum = (useD) => { let e = 0; for (let l = 0; l < L; l++) { const a = la[l], b = lb[l];
      let ax = 0, ay = 0, bx = 0, by = 0;
      for (let k = a; k >= 0; k = B.par[k]) { ax += B.sx[k] + (useD ? B.dx[k] : 0); ay += B.sy[k] + (useD ? B.dy[k] : 0); }
      for (let k = b; k >= 0; k = B.par[k]) { bx += B.sx[k] + (useD ? B.dx[k] : 0); by += B.sy[k] + (useD ? B.dy[k] : 0); }
      e += lw[l] * Math.hypot(ax - bx, ay - by); } return e; };
    const e0 = lenSum(false), e1 = lenSum(true), minGain = CFG.linkMinGain == null ? 0.05 : +CFG.linkMinGain;
    const keep = !left && e1 < e0 * (1 - minGain);
    // запись: только движимые со сдвигом; остальные слоты — как их поставило дерево
    if (keep) for (let t = 0; t < m; t++) {
      const k = B.mv[t]; if (!B.dx[k] && !B.dy[k]) continue;
      u.set_target_slot(B.idx[k], B.sx[k] + B.dx[k], B.sy[k] + B.dy[k]);
      if (u.wake) u.wake(B.idx[k]);
    }
    const ms = performance.now() - t0;
    ST.островов++; ST.итераций += it; ST.мс += ms; if (ms > ST.мсМакс) ST.мсМакс = ms; ST.движимых += m; ST.наложенийОсталось = left; if (!keep) ST.безВыигрыша++; ST.длинаДерево = e0; ST.длинаСилы = e1; ST.sbar = sbar;
    if (capped) ST.капов++;
    if (timedOut) { ST.таймаутов++; console.warn('[R26] linkforce: таймаут такта 2, комната ' + R + ' (' + ms.toFixed(1) + ' мс)'); }
  }

  R26.LinkForce = { setKeys, prepare, order, island, _regOf: regOf };
})();
