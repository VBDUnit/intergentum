// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · resize-hit.js — ХИТБОКСЫ РЕСАЙЗА. Чистая геометрия, без жестов и без состояния.

   ЧТО ЭТО. Функция-справка: «курсор в такой-то точке холста — над какой зоной ноды он?».
   Ответ: одна из восьми зон края, 'center', либо null (вне ноды). Ничего не меняет, ничего
   не запоминает, ни о какой мыши и ни о каких жестах не знает — это РУЧКА, а не поведение.
   Кто её дёргает и что делает с ответом — дело вышестоящих слоёв.

   ЭКРАН здесь = координаты ВНУТРИ ХОЛСТА (0,0 — левый-верхний угол вьюпорта), не окна браузера.

   ПОЧЕМУ ТОЛЩИНА ХИТБОКСА В ЭКРАННЫХ ПИКСЕЛЯХ. Зона захвата должна быть одинаково удобной
   при любом зуме: на мелком масштабе мировая толщина 5px превратилась бы в невидимую полоску,
   на крупном — в половину карточки. Поэтому вся арифметика ведётся В ЭКРАННОМ пространстве:
   габарит ноды переводится туда конвертерами камеры, и толщина сравнивается уже с ним.
   Умножать на зум руками ЗАПРЕЩЕНО — только через camera.worldSizeToScreen / worldToScreen.

   ЗОНА СЧИТАЕТСЯ ВНУТРЬ ОТ КРАЯ (решение автора): снаружи она перехватывала бы клики по
   соседям и по фону, а ноды у нас лежат вплотную.

   МИНИМАЛЬНЫЙ ЭКРАННЫЙ РАЗМЕР = 3 × толщина хитбокса. Мельче — зоны краёв сомкнулись бы,
   центра не осталось бы вовсе, и попасть в нужную было бы нельзя. Тогда ресайз просто
   не работает: функция возвращает 'center'.  */

(function () {
  const Graph = window.Intergentum.graph;
  if (Graph.__loaded_resize_hit) { console.warn('[Intergentum] модуль resize-hit: повторное исполнение подавлено (П-1)'); return; }
  Graph.__loaded_resize_hit = 1;

  // Зоны. Имена совпадают с курсорами CSS (nwse-resize и т.д. собираются по ним же).
  const ZONE = {
    NW: 'nw', N: 'n', NE: 'ne',
    W: 'w', CENTER: 'center', E: 'e',
    SW: 'sw', S: 's', SE: 'se',
    MOVE: 'move',   // шапка — перемещение (все края едут)
    NONE: null
  };

  // Курсор для зоны — таблица, а не ветвление: одно место правки.
  const CURSOR = {
    nw: 'nwse-resize', se: 'nwse-resize',
    ne: 'nesw-resize', sw: 'nesw-resize',
    n: 'ns-resize', s: 'ns-resize',
    w: 'ew-resize', e: 'ew-resize',
    center: 'default', move: 'move'   // move = SizeAll: «таскаю ноду», в отличие от руки «таскаю холст» (решение автора)
  };

  // Противоположная зона — то, что при ресайзе становится СТАЦИОНАРНОЙ точкой (решение автора:
  // для угла стационарна противоположная вершина, для стороны — середина противоположной).
  // Здесь только справка; сам ресайз этой таблицей воспользуется на следующем шаге.
  const OPPOSITE = {
    nw: 'se', se: 'nw', ne: 'sw', sw: 'ne',
    n: 's', s: 'n', w: 'e', e: 'w'
  };

  /* ГЛАВНАЯ ФУНКЦИЯ.
     u        — Вселенная
     i        — тело
     camera   — камера (владеет экранной осью)
     sx, sy   — точка НА ХОЛСТЕ в экранных пикселях
     возвращает { zone, cursor, canResize, screen: {cx, cy, w, h} } либо { zone: null } вне ноды. */
  function hitTest(u, i, camera, sx, sy) {
    const out = { zone: ZONE.NONE, cursor: 'default', canResize: false, screen: null };
    if (!(u.flags[i] & 1)) return out;

    // ЦЕНТР ноды на холсте. Локальное место → экран, двумя ступенями через камеру.
    const c = camera._hitC || (camera._hitC = { x: 0, y: 0 });
    camera.localToScreen(u, i, u.get_fact_pos_x(i), u.get_fact_pos_y(i), c);

    // ГАБАРИТ на холсте — КАК НАРИСОВАН: мировой размер карточки, у узелка — со сжатием рендера
    // (Graph.math.drawnBodyWorldSize, единственный источник для рендера и ввода). Мировой → экранный — через камеру.
    const s2 = camera._hitS || (camera._hitS = [0, 0]);
    Graph.math.drawnBodyWorldSize(u, i, camera.scale, s2);
    const w = camera.worldSizeToScreen(s2[0]);
    const h = camera.worldSizeToScreen(s2[1]);
    out.screen = { cx: c.x, cy: c.y, w: w, h: h };

    const hw = w * 0.5, hh = h * 0.5;
    const dx = sx - c.x, dy = sy - c.y;
    if (dx < -hw || dx > hw || dy < -hh || dy > hh) return out;   // вне ноды

    out.zone = ZONE.CENTER;
    out.cursor = CURSOR.center;
    out.canResize = u.get_can_resize(i);
    if (!out.canResize) return out;                               // ресайз запрещён — зон нет

    // Нода мельче трёх толщин: зоны сомкнулись бы, оставляем только центр.
    const C = u.cfg, T = C.resizeHitPx;
    if (w < T * 3 || h < T * 3) return out;

    // Полоса у края — ВНУТРЬ от него. У УГЛОВ полоса шире на resizeCornerBonusPx: попасть
    // в угол труднее, чем в сторону (нужно одновременно попасть по обеим осям).
    const TC = T + C.resizeCornerBonusPx;
    const nearL = dx <= -hw + T, nearR = dx >= hw - T;
    const nearT = dy <= -hh + T, nearB = dy >= hh - T;
    const cL = dx <= -hw + TC, cR = dx >= hw - TC;
    const cT = dy <= -hh + TC, cB = dy >= hh - TC;

    let z = ZONE.CENTER;
    if (cT && cL) z = ZONE.NW;
    else if (cT && cR) z = ZONE.NE;
    else if (cB && cL) z = ZONE.SW;
    else if (cB && cR) z = ZONE.SE;
    else if (nearT) z = ZONE.N;
    else if (nearB) z = ZONE.S;
    else if (nearL) z = ZONE.W;
    else if (nearR) z = ZONE.E;
    out.edge = z;   // исходная зона до наложения шапки
    // ЗОНА ПЕРЕМЕЩЕНИЯ (решение автора 05.10.2026): шапка ноды — полоса CFG.nodeHeaderPx логических px от верха (в экранных —
    // × масштаб тела). Та же механика, что ресайз: все четыре края едут с курсором. Приоритет: углы ресайза > шапка >
    // верхняя полоса N > центр — верхний край внутри шапки отдан перемещению (ресайз вверх — за углы или когда шапка
    // мельче полосы). Шапка мельче 6 экранных px — зоны нет (не попасть, пусть будет содержимое).
    if ((z === ZONE.CENTER || z === ZONE.N) && C.nodeHeaderPx > 0) {
      const hdr = camera.worldSizeToScreen(C.nodeHeaderPx * Graph.math.getWorldScale(u, i));
      if (hdr >= 6 && dy <= -hh + hdr) z = ZONE.MOVE;
    }

    out.zone = z;
    out.cursor = CURSOR[z] || 'default';
    return out;
  }

  // Порядок как у DomBackend: последние захваты, выбор, остальные карточки.
  // Комнаты пропускаются: их ресайз не делается (решение автора — не запрещать, а просто не делать).
  function pick(u, camera, sx, sy) {
    const CLSR = Graph.Universe.CLS.ROOM;
    for (let k = u._raised.length; k >= -u.count; k--) {
      const i = k >= 0 ? u.foregroundBody(k) : u.count + k;
      if (i < 0) continue;
      if (!(u.flags[i] & 1) || u.cls[i] === CLSR) continue;
      if (u.get_fact_opacity(i) <= 0.01) continue;
      const r = hitTest(u, i, camera, sx, sy);
      if (r.zone !== null) return { body: i, hit: r };
    }
    return null;
  }

  Graph.ResizeHit = { hitTest, pick, ZONE, CURSOR, OPPOSITE };
})();
