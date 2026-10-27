// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* КТО КОГДА ЗАВЕРШИЛ РАБОТУ — для вкладки умершей активности («Агент b завершил работу в 21:55:12»; владелец, 13.10.2026).

   В мире умерших активностей нет — время смерти помним сами. Пишется по событию смерти из зеркала (время кадра, в
   котором она пришла), а не каждый кадр. Смерть в I-кадре или при перезагрузке мира (перемотка, снимок) — время
   неизвестно, записи нет: вкладка пишет просто «завершил работу». Запись живёт, пока есть узелок или открыта вкладка
   (hold / release): узелок растворился, вкладки нет — забываем; вкладку закрыли, узелка нет — забываем. Новый мир —
   справочник пуст. I-кадр — не новый мир: узелки остаются (world.js, beginReset), и записи о них тоже.

   createEnded(mirror) → { timeOf(id) → мкс | null, hold(id), release(id) }. О смертях и уходах вкладка узнаёт из
   mirror.watch сама (panel/activity-kind.js). */

export function createEnded(mirror) {
  const at = new Map();       // id → мкс эпохи
  const holds = new Map();    // id → сколько вкладок держат запись
  const present = (id) => mirror.byId.has(id);

  const off = mirror.watch((ch) => {
    if (ch.world) at.clear();
    for (let k = 0; k < ch.died.length; k++) {
      const us = ch.diedUs ? ch.diedUs[k] : null;
      if (us != null) at.set(mirror.A.id[ch.died[k]], us);
    }
    for (const g of ch.gone) if (!holds.has(g.id)) at.delete(g.id);
  });

  return {
    timeOf(id) { const v = at.get(id); return v == null ? null : v; },
    hold(id) { holds.set(id, (holds.get(id) || 0) + 1); },
    release(id) {
      const n = (holds.get(id) || 0) - 1;
      if (n > 0) { holds.set(id, n); return; }
      holds.delete(id);
      if (!present(id)) at.delete(id);
    },
    get size() { return at.size; },
    destroy() { off(); at.clear(); holds.clear(); },
  };
}
