// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · aligner.js — ВЫРАВНИВАТЕЛЬ (план 1.3).

   ЕДИНСТВЕННАЯ ДВЕРЬ между жизнью графа и укладкой. До него поводы пересчёта были
   рассыпаны по демиургу и тестфиду шестью вызовами requestRelayoutFor/requestRelayout,
   и никто не мог ответить на вопрос «сколько событий видит раскладка».

   СЛОВАРЬ (З-1) — ровно три события, больше он не знает ничего:
       added(i)     появился прямоугольник
       removed(i)   исчез
       resized(i)   изменил размер
   Узелки, рождения, смерти, вспышки, морфы, ореолы — механика демиурга. Он переводит
   свою жизнь в этот словарь сам. Выравниватель про них не знает и знать не должен.

   ПАЧКА (З-2): события копятся, пересчёт один на пачку — flush() за кадр, сколько бы
   событий ни пришло. Пять рождений в одном кадре = один пересчёт (этаж Э10).

   КАМЕРА: доступ заложен (setCamera), НЕ используется — по решению автора на будущее.
   Если появится чтение — это ребро «экран → истина», ловится греп-этажом.

   СЕРДЦЕ СМЕННОЕ. Выравниватель владеет словарём и грязным набором, а САМА укладка
   лежит в бэкенде (setBackend). Сегодня бэкенд — старый уровневый tidy (engine/layout.js
   через методы демиурга); на подэтапе 1.6 его заменит контурный укладчик, и это
   единственное, что изменится: интерфейс и приёмки останутся те же.
   Дата похорон старого бэкенда — сразу после полной приёмки нового, отдельным коммитом.  */

(function () {
  const Graph = window.Intergentum.graph;
  if (Graph.__loaded_aligner) return;
  Graph.__loaded_aligner = 1;

  function Aligner(u) {
    this.u = u;
    this.backend = null;       // { island(r), forest(), depthOf(r) }
    this._dirty = new Set();   // грязные острова (комнаты)
    this._all = false;         // эскалация в полный лес
    this._camera = null;       // заложено на будущее, не читается
    this.nFull = 0; this.nIncr = 0; this.nIslands = 0;
    this.nEvents = 0;          // событий принято всего (диагностика словаря)
    // КРЮЧОК (а) ДЛЯ СНИМКА УКЛАДОЧНЫХ: что переписал последний
    // flush(). Живёт один кадр, состояния на телах нет. Читает только снимок (relax.js).
    this.laid = { islands: [], place: 0, forest: 0 };
  }

  Aligner.prototype.setBackend = function (b) { this.backend = b; return this; };
  Aligner.prototype.setCamera = function (c) { this._camera = c; return this; };

  // --- СЛОВАРЬ (З-1) ---------------------------------------------------------
  // Все три ведут в одну точку: пометить остров тела грязным. Разными их делает
  // не механика, а СМЫСЛ — читаемость вызовов на стороне демиурга и возможность
  // мерить каждый вид отдельно. Тело леса (roomIdx<0) — редкий случай: эскалация
  // в полный лес честнее хитрой ветки.
  Aligner.prototype.added   = function (i) { this.nEvents++; this._mark(i); };
  Aligner.prototype.removed = function (i) { this.nEvents++; this._mark(i); };
  Aligner.prototype.resized = function (i) { this.nEvents++; this._mark(i); };

  // «весь лес грязный» — не событие словаря, а команда извне (смена констант на стенде,
  // пересборка сцены). Отдельным именем, чтобы не путалась с тройкой.
  Aligner.prototype.invalidateAll = function () { this._all = true; };

  Aligner.prototype._mark = function (i) {
    const u = this.u;
    if (i == null || i < 0) { this._all = true; return; }
    const r = u.roomIdx[i];
    if (r >= 0 && (u.flags[r] & 1)) this._dirty.add(r);
    else this._all = true;
  };
  // остров помечается напрямую, когда событие про сам остров (умерла комната)
  Aligner.prototype.markIsland = function (r) {
    const u = this.u;
    if (r >= 0 && (u.flags[r] & 1)) this._dirty.add(r); else this._all = true;
  };

  Aligner.prototype.pending = function () { return this._all || this._dirty.size > 0; };

  // --- ПЕРЕСЧЁТ (З-2: один на пачку) ---------------------------------------
  Aligner.prototype.flush = function () {
    if (!this.backend) return false;
    this.laid.islands.length = 0; this.laid.place = 0; this.laid.forest = 0;
    if (this._all) { this._all = false; this._dirty.clear(); this.backend.forest(); this.laid.forest = 1; this.nFull++; this._trapNaN('forest', -1); return true; }
    if (!this._dirty.size) return false;
    return this._incremental();
  };

  // Инкрементально: только грязные острова, глубокие раньше (рамка глубокой входит
  // в упаковку внешней — обратный порядок дал бы устаревший габарит). Каскад наружу
  // по факту изменения габарита: изменилась рамка → пачкается внешний остров.
  // ЛОВУШКА NaN В ЦЕЛЯХ (вердикт nan_verdict §3.2) — ПОСТОЯННАЯ, dev-режим.
  // NaN, обнаруженный на входе в следующий тик, — это NaN без адреса: место записи уже потеряно.
  // Ловушка стоит СРАЗУ после укладки острова и называет остров, тело и его цепи — то есть даёт
  // адрес рождения. Дамп в u.stats.nanTrap (прибор мира), один раз (дальше молчит, чтобы не залить консоль).
  Aligner.prototype._trapNaN = function (where, root) {
    const u = this.u;
    if (!u._lifecycleAssert || this._trapped) return;
    for (let i = 0; i < u.count; i++) {
      if (!(u.flags[i] & 1)) continue;
      if (Number.isFinite(u.get_target_slot_x(i)) && Number.isFinite(u.get_target_slot_y(i)) &&
          Number.isFinite(u.get_target_anchor_x(i)) && Number.isFinite(u.get_target_anchor_y(i))) continue;
      this._trapped = 1;
      const kids = [];
      for (let c = u.firstChild[i], g = 0; c >= 0 && g < 8; c = u.nextSibling[c], g++) kids.push(c);
      const dump = {
        where: where, island: root, tick: u._tickNo | 0, body: i,
        slot: [u.get_target_slot_x(i), u.get_target_slot_y(i)], anchor: [u.get_target_anchor_x(i), u.get_target_anchor_y(i)],
        pos: [u.get_fact_pos_x(i), u.get_fact_pos_y(i)], box: [u.get_target_box_w(i), u.get_target_box_h(i)], pad: [u.padX[i], u.padY[i]],
        rscale: u.rscale[i], cls: u.cls[i], flags: u.flags[i],
        parent: u.parentIdx[i], room: u.roomIdx[i],
        chain: { firstChild: u.firstChild[i], lastChild: u.lastChild[i], nextSibling: u.nextSibling[i], prevSibling: u.prevSibling[i] },
        kidsWalk: kids, aliveCount: u.count,
        deadRefs: {
          firstChildDead: u.firstChild[i] >= 0 && !(u.flags[u.firstChild[i]] & 1),
          lastChildOutOfRange: u.lastChild[i] >= u.count,
          parentDead: u.parentIdx[i] >= 0 && !(u.flags[u.parentIdx[i]] & 1)
        }
      };
      u.stats.nanTrap = dump;
      console.error('[Intergentum] ЛОВУШКА NaN В ЦЕЛИ: ' + where + ', остров r' + root + ', тело ' + i);
      console.error(JSON.stringify(dump, null, 2));
      return;
    }
  };

  Aligner.prototype._incremental = function () {
    const u = this.u, dr = this._dirty, be = this.backend;
    be.prepare();
    let stackDirty = false, guard = 0;    const self = this;
    while (dr.size && guard++ < 16) {
      const batch = Array.from(dr);
      batch.sort(function (a, b) { return be.depthOf(b) - be.depthOf(a); });
      dr.clear();
      for (let k = 0; k < batch.length; k++) {
        const r = batch[k];
        if (!(u.flags[r] & 1) || u.cls[r] !== Graph.Universe.CLS.ROOM) { this._all = true; continue; }
        be.island(r); this.laid.islands.push(r);
        this._trapNaN('island', r);
        this.nIslands++;
        if (be.frameChanged(r)) {
          const pr = u.roomIdx[r];
          if (pr >= 0 && (u.flags[pr] & 1)) dr.add(pr); else stackDirty = true;
        }
      }
      void self;
    }
    if (this._all) { this._all = false; dr.clear(); be.forest(); this.laid.forest = 1; this.nFull++; return true; }
    if (stackDirty) { be.place(); this.laid.place = 1; }
    this.nIncr++;
    return true;
  };

  Graph.Aligner = Aligner;
})();
