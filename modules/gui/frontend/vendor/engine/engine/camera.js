// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* R26 · camera.js — вьюпорт: pan/zoom, мир↔экран. Не тело.
   Координаты камеры — мировые корневого уровня. Матрица: экран = (мир - cam) * scale + halfViewport-ish.
   Реализация: worldLayer получает transform translate(px,py) scale(k); origin 0,0. */
(function (R26) {
  // 2F · П-1: dc-хост может пере-исполнить модуль (стрим-обновление). Повтор запрещён:
  // перезапись прототипов под живыми экземплярами = химера старых и новых методов.
  var __R = (typeof R26 !== 'undefined' ? R26 : (window.R26 || (window.R26 = {})));
  if (__R.__loaded_camera) { console.warn('[R26] модуль camera: повторное исполнение подавлено (П-1)'); return; }
  __R.__loaded_camera = 1;

  // конфиг — у экземпляра (06.10.2026, движок-компонент): new Camera(cfg); без аргумента — конфиг по умолчанию страницы
  const { clamp } = R26.math;

  function Camera(cfg) {
    this.cfg = cfg || R26.CONFIG;
    this.x = 0;       // мировая точка в левом-верхнем углу (до scale)
    this.y = 0;
    this.scale = 1;
    this.vw = 0;      // размеры вьюпорта (px), пишутся на resize
    this.vh = 0;
    this._dirty = true;
  }

  Camera.prototype.setViewport = function (w, h) { this.vw = w; this.vh = h; this._dirty = true; };

  // строка transform для worldLayer (единая точка формирования)
  Camera.prototype.transform = function () {
    // экран = (мир*scale) + offset ; offset = -cam*scale
    const k = this.scale;
    const ox = -this.x * k;
    const oy = -this.y * k;
    return 'translate(' + ox.toFixed(2) + 'px,' + oy.toFixed(2) + 'px) scale(' + k.toFixed(5) + ')';
  };

  Camera.prototype.pan = function (dxPx, dyPx) {
    this.x -= dxPx / this.scale;
    this.y -= dyPx / this.scale;
    this._dirty = true;
  };

  // зум к точке экрана (cx,cy) — она остаётся неподвижной
  Camera.prototype.zoomAt = function (factor, cx, cy) {
    const k0 = this.scale;
    const k1 = clamp(k0 * factor, this.cfg.zoomMin, this.cfg.zoomMax);
    if (k1 === k0) return;
    // мировая точка под курсором до зума
    const wx = this.x + cx / k0;
    const wy = this.y + cy / k0;
    this.scale = k1;
    // сохранить её под курсором после
    this.x = wx - cx / k1;
    this.y = wy - cy / k1;
    this._dirty = true;
  };

  Camera.prototype.screenToWorld = function (sx, sy, out) {
    out.x = this.x + sx / this.scale;
    out.y = this.y + sy / this.scale;
    return out;
  };

  // ═══════════════ ОСЬ ЭКРАННЫХ КООРДИНАТ ═══════════════
  // ЭКРАН здесь = координаты ВНУТРИ ХОЛСТА (0,0 — левый-верхний угол вьюпорта), а не окна
  // браузера. Перевод «событие мыши → холст» делает слой ввода, сюда приходит уже готовое.
  //
  // Базовая пара — worldToScreen/screenToWorld: экран = (мир − cam) · scale.
  // Поверх неё две ОБЁРТКИ для локальных координат. Они НЕ считают сами — раскладываются
  // на последовательность из двух шагов: local→world (ось math) и world→screen (здесь).
  // Умножать на зум руками где-либо ещё ЗАПРЕЩЕНО.

  Camera.prototype.worldToScreen = function (wx, wy, out) {
    out.x = (wx - this.x) * this.scale;
    out.y = (wy - this.y) * this.scale;
    return out;
  };

  // ЛОКАЛЬНОЕ (в метрике комнаты тела i) → ЭКРАННОЕ. Две ступени, своего счёта нет.
  Camera.prototype.localToScreen = function (u, i, lx, ly, out) {
    const t = this._l2s || (this._l2s = [0, 0]);
    R26.math.localFactToWorld(u, i, lx, ly, t);
    return this.worldToScreen(t[0], t[1], out);
  };

  // ЭКРАННОЕ → ЛОКАЛЬНОЕ (в метрике комнаты тела i). Те же две ступени в обратном порядке.
  Camera.prototype.screenToLocal = function (u, i, sx, sy, out) {
    const t = this._s2l || (this._s2l = { x: 0, y: 0 });
    this.screenToWorld(sx, sy, t);
    const o = this._s2lo || (this._s2lo = [0, 0]);
    R26.math.worldFactToLocal(u, i, t.x, t.y, o);
    out.x = o[0]; out.y = o[1];
    return out;
  };

  // РАЗМЕР мировой → экранный и обратно. Отдельная ось: размер масштабируется, а не смещается.
  Camera.prototype.worldSizeToScreen = function (w) { return w * this.scale; };
  Camera.prototype.screenSizeToWorld = function (w) { return w / this.scale; };

  // вписать мировой AABB во вьюпорт (с полями). Для авто-облёта на всю сцену.
  Camera.prototype.fitTo = function (minX, minY, maxX, maxY, pad) {
    pad = pad || 0.08;
    const w = Math.max(1, maxX - minX), h = Math.max(1, maxY - minY);
    const kx = this.vw / (w * (1 + pad)), ky = this.vh / (h * (1 + pad));
    this.scale = clamp(Math.min(kx, ky), this.cfg.zoomMin, this.cfg.zoomMax);
    this.x = (minX + maxX) / 2 - this.vw / (2 * this.scale);
    this.y = (minY + maxY) / 2 - this.vh / (2 * this.scale);
    this._dirty = true;
  };

  R26.Camera = Camera;
})(window.R26 || (window.R26 = {}));
