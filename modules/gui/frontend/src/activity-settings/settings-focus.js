// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ЧЬИ НАСТРОЙКИ ОТКРЫТЫ — одно место на всё приложение (владелец, 15.10.2026).

   Открыть настройки активности — только open(id) отсюда: меню активности, значок в шапке чата, щелчок по другой
   активности, пока настройки на виду. Чьи настройки на виду — тоже только отсюда: шина 'settingsOf' (её читает граф:
   подсветка ноды и маркер у края — views/graph/node-highlight.js).

   «На виду» = панель показана и активная вкладка — настройки активности. Считается по панели (panel.watch), а не по
   onShow / onHide вкладок: вкладки ничего не знают о шине.

   Щелчок по другой активности (дерево, граф: шина 'selected'), пока настройки на виду, — её настройки и перелёт к ней.
   Пока вкладка настроек активна, панель свою реакцию на выделение (П-3) не делает (ownsSelection вида). */

import { Bus } from '../core/bus.js';
import { ACTIVITY_SETTINGS } from './activity-settings-kind.js';

const FROM = 'settings';

export function createSettingsFocus(panel) {
  let cur = null;

  function sync() {
    const a = panel.shown ? panel.active : null;
    const id = a && a.kind === ACTIVITY_SETTINGS ? a.id : null;
    if (id === cur) return;
    cur = id;
    Bus.set('settingsOf', id ? { kind: 'activity', id } : null, FROM);
  }

  /* Показать настройки активности; fly — и перелететь к ней в графе. Перелёт «бережный» (gentle): общий план держится,
     масштаб по возможности тот же — человек листает настройки по нодам, а не разглядывает одну (владелец, 15.10.2026). */
  function open(id, { fly = false } = {}) {
    const from = cur;                     // чьи настройки были на виду — от её уровня вложенности считается масштаб
    panel.open(ACTIVITY_SETTINGS, id);
    if (fly) Bus.emit('open', { kind: 'activity', id, gentle: true, from }, FROM);
  }

  const offs = [
    panel.watch(sync),
    Bus.watch('selected', (v, prev, from) => {
      if (!cur || !v || v.kind !== 'activity' || v.id === cur || from === 'panel') return;
      open(v.id, { fly: true });
    }),
  ];
  sync();

  return {
    open,
    get current() { return cur; },
    destroy() { for (const off of offs) off(); },
  };
}
