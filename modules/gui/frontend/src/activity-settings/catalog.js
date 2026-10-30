// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* КАТАЛОГ ВКЛАДОК НАСТРОЕК АКТИВНОСТИ — что модули предлагают настраивать.

   Список шаблонов модуль gui отдаёт командой activity_tabs; спрашиваем раз и держим, переспрашиваем по уведомлению
   tabs_changed (модуль подгрузили). Шаблон разбирается тем же разбором, что файлы настроек модулей (model.js).

   forActivity(nature, toolName) → вкладки этой активности: шапка шаблона for (agent / tool), у тула — ещё tools
   (маски имён: * — любые символы); по order, при равенстве — по модулю и вкладке. Шаблон не разобрался — вкладки нет
   (оповещение шлёт модуль gui). */

import { INTENT } from '../link/commands.js';
import { NOTICE } from '../stream/command/schema.js';
import { buildModel } from '../files/settings/model.js';

// маска имени тула: * — любые символы
export function maskMatch(mask, name) {
  const re = new RegExp('^' + String(mask).split('*').map((x) => x.replace(/[.+?^${}()|[\]\\]/g, '\\$&')).join('.*') + '$');
  return re.test(String(name || ''));
}

/* Отбор и порядок вкладок (без канала — для тестов). tabs — [{ module, tab, for, tools, order, model }]. */
export function pickTabs(tabs, nature, toolName) {
  return tabs
    .filter((x) => x.model && x.model.ok && Array.isArray(x.for) && x.for.includes(nature)
      && (nature !== 'tool' || !Array.isArray(x.tools) || !x.tools.length || x.tools.some((m) => maskMatch(m, toolName))))
    .sort((a, b) => (a.order ?? 100) - (b.order ?? 100) || (a.module < b.module ? -1 : a.module > b.module ? 1 : 0) || (a.tab < b.tab ? -1 : 1));
}

export function createActivityCatalog(mirror, commands) {
  // gen — поколение набора: растёт на каждое «набор изменился». Вопрос, заданный до изменения, — устаревший: его
  // ответ не применяется, и ждущие его получают ответ нового вопроса (иначе старый список остался бы до следующего
  // изменения).
  let tabs = null, asking = null, error = null, gen = 0;
  const subs = new Set();
  function ask() {
    if (asking && asking.gen === gen) return asking.promise;
    const mine = gen;
    const promise = commands.send(INTENT.ACTIVITY_TABS, {}).then((r) => {
      if (mine !== gen) return ask();
      asking = null;
      if (r.status !== 'done' || !r.value) { error = r.reason || r.status; tabs = tabs || []; return tabs; }
      error = null;
      tabs = (r.value.tabs || []).map((x) => ({ ...x, model: buildModel(String(x.template || '')) }));
      return tabs;
    });
    asking = { gen: mine, promise };
    return promise;
  }
  const off = mirror.listen('notice', ({ kind }) => {
    if (kind !== NOTICE.TABS_CHANGED) return;
    tabs = null;
    gen++;
    ask().then(() => { for (const fn of subs) fn(); });
  });
  return {
    /* → Promise<[вкладка]> */
    async forActivity(nature, toolName) { return pickTabs(tabs || (await ask()), nature, toolName); },
    get error() { return error; },
    watch(fn) { subs.add(fn); return () => subs.delete(fn); },
    destroy() { off(); subs.clear(); },
  };
}
