// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Вкладка панели про активность (чат, настройки) — общее поведение вкладки: щелчок — выделить активность везде (дерево
   докручивает и выделяет строку или узелок), двойной щелчок — перелёт к ноде. Узелка уже нет (вкладка — всё, что
   осталось) — ничего. */

import { Bus } from '../core/bus.js';

export function activityTabNav(mirror) {
  return {
    onTabClick(id) { if (mirror.byId.has(id)) Bus.set('selected', { kind: 'activity', id }, 'panel'); },
    onTabDblClick(id) { if (mirror.byId.has(id)) Bus.emit('open', { kind: 'activity', id }, 'panel'); },
  };
}
