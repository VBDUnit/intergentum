// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* R26 · telemetry.js — осциллограф движка: кольцо времён кадра/фаз, перцентили, счётчики.
   Читается дебаг-панелью. С первого дня (веха M0). */
(function (R26) {
  // 2F · П-1: dc-хост может пере-исполнить модуль (стрим-обновление). Повтор запрещён:
  // перезапись прототипов под живыми экземплярами = химера старых и новых методов.
  var __R = (typeof R26 !== 'undefined' ? R26 : (window.R26 || (window.R26 = {})));
  if (__R.__loaded_telemetry) { console.warn('[R26] модуль telemetry: повторное исполнение подавлено (П-1)'); return; }
  __R.__loaded_telemetry = 1;

  // конфиг — у экземпляра (06.10.2026): new Telemetry(cfg); без аргумента — конфиг по умолчанию страницы

  function Telemetry(cfg) {
    const N = (cfg || R26.CONFIG).telemetryWindow;
    this.N = N;
    this.frameMs = new Float32Array(N);   // кольцо времён кадра
    this.head = 0;
    this.filled = 0;
    this.counters = {
      reactRenders: 0,   // ← пишет мёртвая React-оболочка; после mount обязан не расти
      bodies: 0,
      liveDom: 0,
      dirty: 0,
      edges: 0,
      ticks: 0,
    };
    this.phase = { forces: 0, integrate: 0, relax: 0, write: 0 }; // мс последней записи
    // M-профайлер: именованные фазы с EMA-усреднением (мс). Пишутся движком через mark().
    this.ph = {};                 // name → EMA мс
    this._phLast = {};            // name → t0
    this.emaAlpha = 0.1;
  }

  // засечь фазу: mark('grid') ... markEnd('grid'); EMA сглаживает шум
  Telemetry.prototype.mark = function (name) { this._phLast[name] = performance.now(); };
  Telemetry.prototype.markEnd = function (name) {
    const t = performance.now() - (this._phLast[name] || performance.now());
    const prev = this.ph[name] || 0;
    this.ph[name] = prev + (t - prev) * this.emaAlpha;
  };

  // строка-снапшот для лога (копируется/выгружается)
  Telemetry.prototype.snapshot = function (extra) {
    const p = this.ph, f = (x) => (x || 0).toFixed(2);
    const line = 'fps=' + (this.filled ? (1000 / Math.max(0.001, this.frameMs[(this.head - 1 + this.N) % this.N])).toFixed(0) : 0) +
      ' p99=' + this.percentile(0.99).toFixed(2) +
      ' | tick=' + f(p.tick) + ' [grid=' + f(p.grid) + ' forces=' + f(p.forces) + ' integ=' + f(p.integrate) + ' relax=' + f(p.relax) + ']' +
      ' | write=' + f(p.write) + ' [rooms=' + f(p.rooms) + ' ovl=' + f(p.overlays) + ' bodies=' + f(p.bodies) + ' edges=' + f(p.edges) + ']' +
      (extra ? ' | ' + extra : '');
    return line;
  };

  Telemetry.prototype.pushFrame = function (ms) {
    this.frameMs[this.head] = ms;
    this.head = (this.head + 1) % this.N;
    if (this.filled < this.N) this.filled++;
  };

  // перцентиль по текущему окну (p в [0,1]); без аллокаций сверх одного tmp-буфера
  Telemetry.prototype._tmp = null;
  Telemetry.prototype.percentile = function (p) {
    const n = this.filled; if (!n) return 0;
    if (!this._tmp || this._tmp.length < this.N) this._tmp = new Float32Array(this.N);
    const tmp = this._tmp;
    for (let i = 0; i < n; i++) tmp[i] = this.frameMs[i];
    // частичная сортировка вставками (n мал: 120)
    for (let i = 1; i < n; i++) { const v = tmp[i]; let j = i - 1; while (j >= 0 && tmp[j] > v) { tmp[j + 1] = tmp[j]; j--; } tmp[j + 1] = v; }
    const idx = R26.math.clamp(Math.round(p * (n - 1)), 0, n - 1);
    return tmp[idx];
  };

  R26.Telemetry = Telemetry;
})(window.R26 || (window.R26 = {}));
