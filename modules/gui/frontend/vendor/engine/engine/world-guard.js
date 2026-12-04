// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · world-guard.js — НАДЗИРАТЕЛЬ ЕДИНОЙ ОСИ КООРДИНАТ.

   Требование автора: «Я хочу запретить тестам ВЫБИРАТЬ цепочку. Полностью. Тест ОБЯЗАН проверять
   степень стабилизации с помощью вот этих вот единых функций приведения локальных координат
   в мировые и наоборот.»

   ЗАЧЕМ. Пока каждый прибор мог развернуть цепочку сам, приёмка мерила не то, что думала: у 103
   тел из 109 цепочка комнат и цепочка родителей РАЗНОЙ длины, поэтому «мировая цель» и «мировой
   факт», собранные разными обходами, лежали в разных системах. Зелёные вердикты держались на
   совпадении, а не на тождестве.

   ЧТО ДЕЛАЕТ. Оборачивает единую ось счётчиками и даёт тесту право ПЕЧАТАТЬ мировую величину
   только после того, как она получена через ось:
     mark()            — запомнить показания счётчиков (начало замера)
     verify(nExpected) — с момента mark() ось вызвана не меньше nExpected раз; иначе прибор
                         считается неисправным: он назвал величину мировой, не переведя её.
   Надзиратель НЕ может поймать арифметику внутри теста — он ловит другое: попытку напечатать
   «мировое», не спросив ось ни разу. Это дешёвая, но точная проверка на самодельную формулу.

   ПОЧЕМУ НЕ ЗАПРЕТ ЛЕНТ. Ленты нужны законно: глубина сцены, состав комнаты, ветвление по классу.
   Запрещено не читать ленты, а СОБИРАТЬ ИЗ НИХ КООРДИНАТУ. Поэтому надзиратель считает вызовы оси,
   а не обращения к лентам. */
(function (Graph) {
  'use strict';
  if (!(window.Intergentum.graph && window.Intergentum.graph.debugTools)) return;   // набор отладки выключен (debug-flag.js)
  if (!Graph.math || !Graph.math.walkChainToWorld) return;

  const S = { walk: 0, unwalk: 0, fact: 0, target: 0 };

  const rawWalk = Graph.math.walkChainToWorld;
  const rawUnwalk = Graph.math.unwalkFromWorld;
  const K = Graph.math.KIND;

  Graph.math.walkChainToWorld = function (u, start, kind, out2) {
    S.walk++;
    if (kind === K.FACT) S.fact++; else S.target++;
    return rawWalk(u, start, kind, out2);
  };
  Graph.math.unwalkFromWorld = function (u, i, kind, wx, wy, out2) {
    S.unwalk++;
    return rawUnwalk(u, i, kind, wx, wy, out2);
  };

  Graph.WorldGuard = {
    stats: S,
    mark: function () { return { walk: S.walk, unwalk: S.unwalk, fact: S.fact, target: S.target }; },
    // Вернёт null, если всё честно, иначе строку с описанием нарушения.
    verify: function (m, need) {
      const d = S.walk - m.walk;
      if (d < (need | 0)) {
        return 'ПРИБОР НЕИСПРАВЕН: назвал величину мировой, но единая ось вызвана ' + d +
               ' раз при ожидаемых ' + (need | 0) + ' — значит координата собрана своей формулой';
      }
      return null;
    },
    delta: function (m) {
      return { осьВсего: S.walk - m.walk, факт: S.fact - m.fact, цель: S.target - m.target,
               обратно: S.unwalk - m.unwalk };
    }
  };
})(window.Intergentum.graph);
