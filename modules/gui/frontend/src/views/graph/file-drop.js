// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ФАЙЛЫ ИЗ ОС НА НОДУ — кто может принять и куда файлы встают (цель перетаскивания графа — drop-target.js).

   Принять может живая активность-нода: агент или тул — у его ленты есть поле ввода; GUI-нода — у плашки поле задачи
   со вложениями. Комнаты и узелки — нет (их и nodeAt не отдаёт). Права на отправку здесь не решаются: файл только
   встаёт вложением в поле (загрузка во временное хранилище бекенда), отправит человек — проверит бекенд, как у скрепки.

   deliver(id, файлы) → true — файлы в поле:
   - содержимое ноды показано и может принять сейчас (лента на полном LOD, плашка GUI не в выборе провайдера) — в него;
   - иначе (нода мелкая, содержимое не показано) у агента и тула — лента активности в правой панели и её поле ввода;
     у GUI-ноды другого места нет — false (реплика «сюда сейчас нельзя»). */

import { KIND } from '../../world/world.js';
import { isGuiActivity } from '../activity-look.js';

export function createFileDrop({ mirror, content, panel = null }) {
  const A = mirror.A;
  const indexOf = (id) => { const a = mirror.byId.get(id); return a === undefined || !mirror.alive(a) ? -1 : a; };
  return {
    accepts(id) {
      const a = indexOf(id);
      return a >= 0 && (A.kind[a] === KIND.AGENT || A.kind[a] === KIND.TOOL);
    },
    deliver(id, files) {
      const a = indexOf(id);
      if (a < 0 || !files || !files.length) return false;
      const c = content.contentOf(id);
      if (c && c.attachFiles && c.attachFiles(files)) return true;
      if (isGuiActivity(A, a) || !panel) return false;
      panel.open('activity', id);
      const tab = panel.contentOf('activity', id);
      return !!(tab && tab.attachFiles && tab.attachFiles(files));
    },
  };
}
