// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* R26 · renderers/stub.js — стаб-ObjectRenderer. Заголовок + серый контент, честные per-LOD размеры.
   Первый рендерер и навсегда нижние ступени LOD. Контент — чёрный ящик для движка (контракт §9).
   M0: файл-заглушка контракта; реальная выдача карточек — M1. */
(function (R26) {
  // 2F · П-1: dc-хост может пере-исполнить модуль (стрим-обновление). Повтор запрещён:
  // перезапись прототипов под живыми экземплярами = химера старых и новых методов.
  var __R = (typeof R26 !== 'undefined' ? R26 : (window.R26 || (window.R26 = {})));
  if (__R.__loaded_stub) { console.warn('[R26] модуль stub: повторное исполнение подавлено (П-1)'); return; }
  __R.__loaded_stub = 1;

  function StubRenderer() { this.el = null; this.lod = 0; }

  StubRenderer.prototype.mount = function (container, id) {
    this.el = container; this.id = id;
    // M1: заголовок + серые блоки по ступени LOD.
  };
  StubRenderer.prototype.setLOD = function (step) { this.lod = step; };
  StubRenderer.prototype.desiredSize = function () { return { w: 190, h: 116 }; };
  StubRenderer.prototype.onEvent = function (ev) { void ev; };
  StubRenderer.prototype.unmount = function () { this.el = null; };

  R26.StubRenderer = StubRenderer;
})(window.R26 || (window.R26 = {}));
