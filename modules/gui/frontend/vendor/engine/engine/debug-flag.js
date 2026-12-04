// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · debug-flag.js — ВКЛЮЧЁН ЛИ НАБОР ОТЛАДКИ ДВИЖКА.

   Набор отладки: надзиратель оси координат (world-guard.js), приборы стабилизации (pin-probes.js, phys-probes.js),
   отладочный поставщик сцены (testfeed.js), запись траекторий (recorder.js). Движок без них работает: ручки,
   которые на них опираются, становятся пустыми. Файлы грузятся всегда (их мало), но выключенный набор не исполняется —
   каждый файл первым делом смотрит Graph.debugTools и выходит.

   По умолчанию включён. Выключить: localStorage['intergentum.engineDebug'] = 'off' (переключатель — в приборе «Поток»
   консоли), действует после перезагрузки страницы. Хранилища нет или запрещено — включён.
   Грузится первым, до config.js. */
(function () {
  const app = window.Intergentum ||= {};
  const Graph = app.graph ||= {};
  var off = false;
  try { off = window.localStorage.getItem('intergentum.engineDebug') === 'off'; } catch (e) { off = false; }
  Graph.debugTools = !off;
})();
