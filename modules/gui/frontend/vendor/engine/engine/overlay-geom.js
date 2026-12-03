// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · ГЕОМЕТРИЯ СЛОЯ ОВЕРЛЕЯ. Чистые функции, без DOM и без мира нод.

   Термины:
     текстельное пространство ассета — координаты исходной картинки в пикселях (для line-s — 2048×2048).
       Все части составного ассета живут в ОДНОМ текстельном пространстве, поэтому одна поперечная
       плотность k (экранных px на текстель) даёт одинаковую толщину на стыках.
     матрица m[6] = [a, b, c, d, e, f] — как CSS matrix(): экран = (a·x + c·y + e, b·x + d·y + f).
*/
(function (Graph) {
  'use strict';
  if (Graph.__loaded_overlay_geom) { console.warn('[Intergentum] модуль overlay-geom: повторное исполнение подавлено (П-1)'); return; }
  Graph.__loaded_overlay_geom = 1;

  // ── БЛИЖАЙШИЕ ТОЧКИ ДВУХ ПРЯМОУГОЛЬНИКОВ (§11, решение автора) ──
  // Оси независимы: по оси с зазором точки стоят на обращённых краях; по оси с перекрытием проекций —
  // обе в середине общего отрезка. Разнесены по обеим осям → обращённые углы; переход «угол ↔ середина
  // отрезка» непрерывен (общий отрезок сжимается в точку ровно в угол). Пересечение по обеим осям →
  // обе точки совпадают (вырожденная линия — сигнал чинить укладку, а не линии).
  function axis(a0, a1, b0, b1, o, k) {
    if (a1 < b0) { o[k] = a1; o[k + 2] = b0; }
    else if (b1 < a0) { o[k] = a0; o[k + 2] = b1; }
    else { const m = ((a0 > b0 ? a0 : b0) + (a1 < b1 ? a1 : b1)) / 2; o[k] = m; o[k + 2] = m; }
  }
  // прямоугольники [x0,y0,x1,y1]; out4 = [ax, ay, bx, by]
  function closestRectPoints(ax0, ay0, ax1, ay1, bx0, by0, bx1, by1, out4) {
    axis(ax0, ax1, bx0, bx1, out4, 0);
    axis(ay0, ay1, by0, by1, out4, 1);
    return out4;
  }

  // ── МАТРИЦА «ДВЕ ТОЧКИ + ПОПЕРЕЧНАЯ ПЛОТНОСТЬ» (§5) ──
  // Текстельный отрезок p0→p1 ложится на экранный P→Q; текстельный единичный перпендикуляр к нему —
  // на экранный перпендикуляр длины k (та же ориентация). Это и есть параллелограмм: углы спрайта
  // прибиты к точкам, вторая диагональ задана плотностью k. Без тригонометрии: M = [G, k·n̂]·[g, ĉ]⁻¹.
  // Возвращает false, если экранный отрезок вырожден.
  function pinMatrix(p0x, p0y, p1x, p1y, Px, Py, Qx, Qy, k, out6) {
    const gx = p1x - p0x, gy = p1y - p0y, gl = Math.sqrt(gx * gx + gy * gy);
    const Gx = Qx - Px, Gy = Qy - Py, Gl = Math.sqrt(Gx * Gx + Gy * Gy);
    if (!(gl > 1e-9) || !(Gl > 1e-6)) return false;
    const cx = -gy / gl, cy = gx / gl;                 // ĉ — единичный перпендикуляр в текстелях
    const nx = -Gy / Gl * k, ny = Gx / Gl * k;         // k·n̂ — экранный перпендикуляр
    // S = [[gx, cx],[gy, cy]], det = gx·cy − cx·gy = gl;  S⁻¹ = [[cy, −cx],[−gy, gx]] / gl
    const i00 = cy / gl, i01 = -cx / gl, i10 = -gy / gl, i11 = gx / gl;
    const a = Gx * i00 + nx * i10, c = Gx * i01 + nx * i11;
    const b = Gy * i00 + ny * i10, d = Gy * i01 + ny * i11;
    out6[0] = a; out6[1] = b; out6[2] = c; out6[3] = d;
    out6[4] = Px - (a * p0x + c * p0y); out6[5] = Py - (b * p0x + d * p0y);
    return true;
  }
  function apply(m, o, x, y, out2) {
    out2[0] = m[o] * x + m[o + 2] * y + m[o + 4];
    out2[1] = m[o + 1] * x + m[o + 3] * y + m[o + 5];
    return out2;
  }
  // наибольшее растяжение (норма столбца) — сколько экранных px приходится на текстель
  function maxScale(m, o) {
    const s1 = Math.sqrt(m[o] * m[o] + m[o + 1] * m[o + 1]), s2 = Math.sqrt(m[o + 2] * m[o + 2] + m[o + 3] * m[o + 3]);
    return s1 > s2 ? s1 : s2;
  }

  // ── ПАРАЛЛАКС (§6, модель автора «камера над плоскостью») ──
  // Плоскость мира на D = D₀/s, точка на высоте h → проекция уезжает от центра экрана на (P − C)·fs/(1 − fs),
  // fs = f·s, f = h/D₀. axisX/Y — единичная ось сегмента; если задана, вдольосевая составляющая снимается
  // (решение автора: сдвиг только перпендикулярно). fsCap защищает от f·s → 1 (камера на высоте линии).
  function parallaxShift(Px, Py, Cx, Cy, fs, fsCap, axisX, axisY, out2) {
    if (fs > fsCap) fs = fsCap;
    if (!(fs > 0)) { out2[0] = 0; out2[1] = 0; return out2; }
    const kk = fs / (1 - fs);
    let x = (Px - Cx) * kk, y = (Py - Cy) * kk;
    if (axisX === axisX && axisY === axisY) { const t = x * axisX + y * axisY; x -= t * axisX; y -= t * axisY; }
    out2[0] = x; out2[1] = y; return out2;
  }

  // ── ПОПАДАНИЕ И ОТСЕВ (§8, §9) ──
  // расстояние от точки до ломаной (pts — плоский массив x,y; n — число точек)
  function distToPolyline(px, py, pts, n) {
    let best = Infinity;
    for (let i = 0; i + 1 < n; i++) {
      const x0 = pts[2 * i], y0 = pts[2 * i + 1], x1 = pts[2 * i + 2], y1 = pts[2 * i + 3];
      const dx = x1 - x0, dy = y1 - y0, l2 = dx * dx + dy * dy;
      let t = l2 > 0 ? ((px - x0) * dx + (py - y0) * dy) / l2 : 0;
      t = t < 0 ? 0 : (t > 1 ? 1 : t);
      const ex = x0 + dx * t - px, ey = y0 + dy * t - py, d2 = ex * ex + ey * ey;
      if (d2 < best) best = d2;
    }
    return Math.sqrt(best);
  }
  // точка внутри замкнутого многоугольника (чётность пересечений)
  function pointInPoly(px, py, pts, n) {
    let inside = false;
    for (let i = 0, j = n - 1; i < n; j = i++) {
      const xi = pts[2 * i], yi = pts[2 * i + 1], xj = pts[2 * j], yj = pts[2 * j + 1];
      if ((yi > py) !== (yj > py) && px < (xj - xi) * (py - yi) / (yj - yi) + xi) inside = !inside;
    }
    return inside;
  }
  // отрезок пересекает прямоугольник (Лян — Барски)
  function segHitsRect(x0, y0, x1, y1, rx0, ry0, rx1, ry1) {
    let t0 = 0, t1 = 1;
    const dx = x1 - x0, dy = y1 - y0;
    const p = [-dx, dx, -dy, dy], q = [x0 - rx0, rx1 - x0, y0 - ry0, ry1 - y0];
    for (let i = 0; i < 4; i++) {
      if (p[i] === 0) { if (q[i] < 0) return false; continue; }
      const r = q[i] / p[i];
      if (p[i] < 0) { if (r > t1) return false; if (r > t0) t0 = r; }
      else { if (r < t0) return false; if (r < t1) t1 = r; }
    }
    return true;
  }
  function polylineHitsRect(pts, n, rx0, ry0, rx1, ry1) {
    for (let i = 0; i + 1 < n; i++) if (segHitsRect(pts[2 * i], pts[2 * i + 1], pts[2 * i + 2], pts[2 * i + 3], rx0, ry0, rx1, ry1)) return true;
    return false;
  }

  // ── СКРУГЛЁННЫЙ УГОЛ (запрос автора 07.10.2026) ──
  // rect — экранный [x0,y0,x1,y1]; rad — радиусы углов в МИРОВЫХ единицах [tl,tr,br,bl], k — экранных px на мировую;
  // (px,py) — точка на контуре по нескруглённому прямоугольнику, (tx,ty) — противоположный конец линии.
  // Если точка в квадрате скругления какого-то угла — заменяется точкой дуги в направлении на (tx,ty), зажатым
  // в четверть этого угла. Пишет out[o], out[o+1].
  function roundCorner(rect, rad, k, px, py, tx, ty, out, o) {
    const x0 = rect[0], y0 = rect[1], x1 = rect[2], y1 = rect[3];
    const hw = (x1 - x0) / 2, hh = (y1 - y0) / 2, lim = hw < hh ? hw : hh;
    for (let c = 0; c < 4; c++) {
      let r = rad[c] * k; if (!(r > 0.5)) continue; if (r > lim) r = lim;
      const sx = c === 0 || c === 3 ? 1 : -1, sy = c < 2 ? 1 : -1;            // внутрь от угла
      const cx = (sx > 0 ? x0 : x1) + sx * r, cy = (sy > 0 ? y0 : y1) + sy * r;  // центр дуги
      if ((px - cx) * sx > 0.001 || (py - cy) * sy > 0.001) continue;            // точка не в квадрате скругления
      let dx = tx - cx, dy = ty - cy;
      if (dx * sx > 0) dx = 0; if (dy * sy > 0) dy = 0;                          // зажать в четверть угла
      const l = Math.sqrt(dx * dx + dy * dy);
      if (!(l > 1e-9)) { dx = -sx; dy = -sy; } else { dx /= l; dy /= l; }
      out[o] = cx + dx * r; out[o + 1] = cy + dy * r;
      return true;
    }
    return false;
  }

  // ── ЗАГЛУБЛЕНИЕ (решение автора): прямоугольник внутрь на t, радиусы [tl,tr,br,bl] — на столько же (не меньше 0).
  // t зажат половиной меньшей полустороны — мелкий узелок не выворачивается наизнанку.
  function insetRoundRect(rect, rad, t) {
    const hw = (rect[2] - rect[0]) / 2, hh = (rect[3] - rect[1]) / 2, lim = (hw < hh ? hw : hh) * 0.5;
    if (t > lim) t = lim; if (!(t > 0)) return;
    rect[0] += t; rect[1] += t; rect[2] -= t; rect[3] -= t;
    for (let c = 0; c < 4; c++) rad[c] = rad[c] > t ? rad[c] - t : 0;
  }
  // равномерная выборка контура скруглённого прямоугольника (n точек в out, плоско x,y); радиусы — экранные
  // скрэтч выборки (12.10.2026: без массивов на вызов — было 10 мелких массивов × 2 на линию за кадр)
  const _sr = [0, 0, 0, 0], _seg = [], _sl = new Float64Array(8);
  for (let k = 0; k < 8; k++) _seg.push([0, 0, 0, 0, 0]);
  function _sset(k, a, b, c, d, e) { const q = _seg[k]; q[0] = a; q[1] = b; q[2] = c; q[3] = d; q[4] = e; }
  function sampleRoundRect(rect, rad, n, out) {
    const x0 = rect[0], y0 = rect[1], x1 = rect[2], y1 = rect[3];
    const lim = Math.min(x1 - x0, y1 - y0) / 2;
    const r = _sr; for (let c = 0; c < 4; c++) r[c] = rad[c] > lim ? lim : (rad[c] > 0 ? rad[c] : 0);
    // обход по часовой: верх (tl→tr), дуга tr, право, дуга br, низ, дуга bl, лево, дуга tl
    const seg = _seg;
    _sset(0, 0, x0 + r[0], y0, x1 - r[1], y0); _sset(1, 1, x1 - r[1], y0 + r[1], r[1], -Math.PI / 2);
    _sset(2, 0, x1, y0 + r[1], x1, y1 - r[2]); _sset(3, 1, x1 - r[2], y1 - r[2], r[2], 0);
    _sset(4, 0, x1 - r[2], y1, x0 + r[3], y1); _sset(5, 1, x0 + r[3], y1 - r[3], r[3], Math.PI / 2);
    _sset(6, 0, x0, y1 - r[3], x0, y0 + r[0]); _sset(7, 1, x0 + r[0], y0 + r[0], r[0], Math.PI);
    const len = _sl; for (let k = 0; k < 8; k++) { const q = seg[k]; len[k] = q[0] ? q[3] * Math.PI / 2 : Math.hypot(q[3] - q[1], q[4] - q[2]); }
    let tot = 0; for (const l of len) tot += l;
    if (!(tot > 0)) { for (let i = 0; i < n; i++) { out[2 * i] = x0; out[2 * i + 1] = y0; } return; }
    let si = 0, acc = 0;
    for (let i = 0; i < n; i++) {
      const d = (i + 0.5) / n * tot;
      while (si < 7 && acc + len[si] < d) { acc += len[si]; si++; }
      const q = seg[si], f = len[si] > 0 ? (d - acc) / len[si] : 0;
      if (q[0]) { const a = q[4] + f * Math.PI / 2; out[2 * i] = q[1] + Math.cos(a) * q[3]; out[2 * i + 1] = q[2] + Math.sin(a) * q[3]; }
      else { out[2 * i] = q[1] + (q[3] - q[1]) * f; out[2 * i + 1] = q[2] + (q[4] - q[2]) * f; }
    }
  }
  // ── МИНИМАЛЬНАЯ ДЛИНА (решение автора): пара точек кромок не ближе minL. Из пар с d ≥ minL берётся та, у которой
  // d + 0.25·(сдвиг от исходной пары) наименьшая — длина держится у minL, концы не прыгают по контуру. out4 —
  // на входе исходная (ближайшая) пара, на выходе новая; подходящей пары нет — без изменений.
  const FAR_N = 48, _fa = new Float32Array(2 * FAR_N), _fb = new Float32Array(2 * FAR_N);
  // prev [ax,ay,bx,by] | null — пара прошлого кадра: штраф 1.0·сдвиг от неё держит выбор на месте (гистерезис).
  function farEnoughPoints(ra, qa, rb, qb, minL, out4, prev) {
    sampleRoundRect(ra, qa, FAR_N, _fa); sampleRoundRect(rb, qb, FAR_N, _fb);
    const ax0 = out4[0], ay0 = out4[1], bx0 = out4[2], by0 = out4[3], m2 = minL * minL;
    let best = Infinity, bi = -1, bj = -1;
    for (let i = 0; i < FAR_N; i++) {
      const ax = _fa[2 * i], ay = _fa[2 * i + 1], sa = Math.hypot(ax - ax0, ay - ay0);
      for (let j = 0; j < FAR_N; j++) {
        const dx = _fb[2 * j] - ax, dy = _fb[2 * j + 1] - ay, d2 = dx * dx + dy * dy;
        if (d2 < m2) continue;
        let sc = Math.sqrt(d2) + 0.25 * (sa + Math.hypot(_fb[2 * j] - bx0, _fb[2 * j + 1] - by0));
        if (prev) sc += Math.hypot(ax - prev[0], ay - prev[1]) + Math.hypot(_fb[2 * j] - prev[2], _fb[2 * j + 1] - prev[3]);
        if (sc < best) { best = sc; bi = i; bj = j; }
      }
    }
    if (bi < 0) return false;
    out4[0] = _fa[2 * bi]; out4[1] = _fa[2 * bi + 1]; out4[2] = _fb[2 * bj]; out4[3] = _fb[2 * bj + 1];
    return true;
  }

  // ── ЛУЧ И СКРУГЛЁННЫЙ ПРЯМОУГОЛЬНИК (маркер, 09.10.2026) ── rect [x0,y0,x1,y1], rad [tl,tr,br,bl] — экранные px
  function _rc(rect, rad, c) { const lim = Math.min(rect[2] - rect[0], rect[3] - rect[1]) / 2, r = rad[c]; return r > lim ? lim : (r > 0 ? r : 0); }
  // точка внутри скруглённого прямоугольника
  function pointInRoundRect(px, py, rect, rad) {
    const x0 = rect[0], y0 = rect[1], x1 = rect[2], y1 = rect[3];
    if (px < x0 || px > x1 || py < y0 || py > y1) return false;
    for (let c = 0; c < 4; c++) {
      const r = _rc(rect, rad, c); if (!(r > 0)) continue;
      const sx = c === 0 || c === 3 ? 1 : -1, sy = c < 2 ? 1 : -1;
      const cx = (sx > 0 ? x0 : x1) + sx * r, cy = (sy > 0 ? y0 : y1) + sy * r;
      if ((px - cx) * sx < 0 && (py - cy) * sy < 0 && (px - cx) * (px - cx) + (py - cy) * (py - cy) > r * r) return false;
    }
    return true;
  }
  // вход луча C + t·d (t ≥ 0) в скруглённый прямоугольник — честно по дуге угла; −1 — луч не входит
  function rayRoundRectEnter(cx, cy, dx, dy, rect, rad) {
    const x0 = rect[0], y0 = rect[1], x1 = rect[2], y1 = rect[3];
    let t0 = 0, t1 = Infinity;
    if (Math.abs(dx) < 1e-12) { if (cx < x0 || cx > x1) return -1; }
    else { let a = (x0 - cx) / dx, b = (x1 - cx) / dx; if (a > b) { const q = a; a = b; b = q; } if (a > t0) t0 = a; if (b < t1) t1 = b; }
    if (Math.abs(dy) < 1e-12) { if (cy < y0 || cy > y1) return -1; }
    else { let a = (y0 - cy) / dy, b = (y1 - cy) / dy; if (a > b) { const q = a; a = b; b = q; } if (a > t0) t0 = a; if (b < t1) t1 = b; }
    if (t0 > t1) return -1;
    const ex = cx + dx * t0, ey = cy + dy * t0;
    for (let c = 0; c < 4; c++) {
      const r = _rc(rect, rad, c); if (!(r > 0)) continue;
      const sx = c === 0 || c === 3 ? 1 : -1, sy = c < 2 ? 1 : -1;
      const ox = (sx > 0 ? x0 : x1) + sx * r, oy = (sy > 0 ? y0 : y1) + sy * r;
      if ((ex - ox) * sx > 1e-9 || (ey - oy) * sy > 1e-9) continue;          // вход не в квадрате скругления
      // |C + t·d − O|² = r²: меньший корень ≥ t0
      const fx = cx - ox, fy = cy - oy, A = dx * dx + dy * dy, B = 2 * (fx * dx + fy * dy), Cc = fx * fx + fy * fy - r * r, D = B * B - 4 * A * Cc;
      if (D < 0) return -1;
      const t = (-B - Math.sqrt(D)) / (2 * A);
      return t >= t0 - 1e-9 && t <= t1 + 1e-9 ? t : -1;
    }
    return t0;
  }
  // выход луча из прямоугольника, внутри которого лежит его начало: наименьшее t > 0
  function rayRectExit(cx, cy, dx, dy, x0, y0, x1, y1) {
    let t = Infinity;
    if (dx > 1e-12) t = Math.min(t, (x1 - cx) / dx); else if (dx < -1e-12) t = Math.min(t, (x0 - cx) / dx);
    if (dy > 1e-12) t = Math.min(t, (y1 - cy) / dy); else if (dy < -1e-12) t = Math.min(t, (y0 - cy) / dy);
    return t;
  }

  Graph.OverlayGeom = { pointInRoundRect, rayRoundRectEnter, rayRectExit, insetRoundRect, sampleRoundRect, farEnoughPoints, roundCorner, closestRectPoints, pinMatrix, apply, maxScale, parallaxShift, distToPolyline, pointInPoly, segHitsRect, polylineHitsRect };
  if (Graph.math) Graph.math.closestRectPoints = closestRectPoints;   // §11: утилита — и в общей математике
})(window.Intergentum.graph);
