// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ВИД ПАНЕЛИ «НАСТРОЙКИ АКТИВНОСТИ».

   Вкладка панели на активность (id — id активности). Внутри — вкладки модулей по их шаблонам (каталог: for, tools,
   order), у каждой — форма своего модуля (module-tab.js). Открывается из меню активности («Настройки») и значком в
   шапке её чата в панели. Цвет вкладки панели — цвет активности.

   Выбор вкладки модуля общий для настроек активностей в этой панели. Если вкладка не подходит активности,
   показываем первую из её каталога, сохраняя выбор пользователя.

   Свежесть: при показе вкладки панели переспрашиваются все вкладки модулей (запросы маленькие) — так сразу видно,
   какие выключены (нет функций, упали, вне зоны); после своей записи вкладка модуля перечитывается сама.

   Свои вкладки модуля gui: цвет, которого нет в мете, — подобранный GUI (activity-color.js). */

import { activityTabNav } from '../panel/activity-tab.js';
import { Tabs } from '../../vendor/controls/l4/tabs.js';
import { t, Lang } from '../core/lang/index.js';
import { INTENT } from '../link/commands.js';
import { Bus } from '../core/bus.js';
import { activityLook } from '../views/activity-look.js';
import { KIND } from '../world/world.js';
import { el } from '../files/settings/form-render.js';
import { pickTitle } from '../files/settings/model.js';
import { createModuleTab } from './module-tab.js';
import { activitySettingsTexts as AT } from './texts.js';

export const ACTIVITY_SETTINGS = 'activity-settings';

export function defineActivitySettingsKind(panel, { mirror, commands, colors, catalog }) {
  const titles = new Map();
  let preferredTab = null;
  const nameOf = (id) => {
    const a = mirror.byId.get(id);
    if (a === undefined) return titles.get(id) || id;
    const v = activityLook(mirror.A, a).title;
    titles.set(id, v);
    return v;
  };

  panel.defineKind(ACTIVITY_SETTINGS, {
    title(id) { return t(AT.tab, { name: nameOf(id) }); },
    // пока вкладка активна, выделение ведёт settings-focus.js (настройки той активности), а не панель
    ownsSelection: true,
    tabHint: AT.tabHint,
    ...activityTabNav(mirror),
    tone(id) { return colors ? colors.tone(id) : null; },
    nature(id) { const a = mirror.byId.get(id); return a !== undefined && mirror.A.kind[a] === KIND.TOOL ? 'tool' : 'agent'; },
    create(id) {
      const root = el('div', 'asettings');
      const head = el('div', 'asettings__head', root);
      const dot = el('span', 'asettings__dot', head);
      const name = el('span', 'asettings__name', head);
      const sub = el('span', 'asettings__sub', head);
      const note = el('div', 'asettings__note', root);
      note.hidden = true;
      const body = el('div', 'asettings__body', root);
      let tabs = null, list = [], alive = true, panelShown = false;
      // подобранный цвет у своей вкладки модуля gui (в мете цвета нет — оператор не выбирал)
      const fill = (entry, key) => (entry.module === 'gui' && key === 'color' && colors ? colors.auto(id) : null);
      const pages = new Map();            // 'модуль/вкладка' → { tab (module-tab), host }
      const states = new Map();           // 'модуль/вкладка' → состояние

      const a0 = mirror.byId.get(id);
      const isTool = a0 !== undefined && mirror.A.kind[a0] === KIND.TOOL;
      const toolName = a0 !== undefined ? mirror.A.toolName[a0] : null;
      // всё внутри — тоном активности и её формой: у тула холодные оттенки и прямые углы, у агента — тёплые и скругления
      root.dataset.toneScope = '';
      root.dataset.nature = isTool ? 'tool' : 'agent';
      root.dataset.shape = isTool ? 'cold' : 'warm';
      function paintHead() {
        name.textContent = nameOf(id);
        sub.textContent = isTool ? t(AT.tool, { name: toolName || '' }) : t(AT.agent);
        const tone = colors ? colors.tone(id) : null;
        if (tone) dot.style.background = tone;
        const hue = colors ? colors.hue(id) : null;
        if (hue != null) root.style.setProperty('--own-hue', String(hue)); else root.style.removeProperty('--own-hue');
        dot.hidden = !tone;
      }
      const keyOf = (x) => x.module + '/' + x.tab;
      const tabToShow = () => list.some(x => keyOf(x) === preferredTab) ? preferredTab : keyOf(list[0]);
      // вкладки для Tabs: подпись, модуль в подсказке, выключенная (нет функций, упал, отказ) — серая (dimmed, Л-30)
      const isOff = (x) => { const st = states.get(keyOf(x)); return !!st && typeof st === 'object'; };
      const tabDescs = () => list.map((x) => ({ id: keyOf(x), label: pickTitle(x.title, Lang.current(), x.tab), title: x.module, dimmed: isOff(x) }));
      function paintTabStates() {
        if (tabs) tabs.update({ tabs: tabDescs() });
        let zone = null;
        for (const x of list) {
          const st = states.get(keyOf(x));
          if (isOff(x) && (st.reason === 'out_of_zone' || st.reason === 'floor_off' || st.reason === 'activity_gone')) zone = st.reason;
        }
        // отказ «за всю активность» — одной строкой сверху
        note.hidden = !zone;
        if (zone) note.textContent = t(AT['r.' + zone]);
      }

      function syncVisible() {
        for (const [key, { tab }] of pages) tab.setVisible(panelShown && !document.hidden && key === tabs?.active);
      }
      document.addEventListener('visibilitychange', syncVisible);

      function mountPage(x, host) {
        const k = keyOf(x);
        const tab = createModuleTab({ host, commands, activity: id, entry: x, fill,
          onState: (s) => { states.set(k, s); paintTabStates(); },
          onQuiet: (on) => Bus.set('settingsQuiet', on ? { kind: 'activity', id } : null, 'panel') });
        pages.set(k, { tab, host });
        syncVisible();
        tab.load();
      }

      async function build() {
        list = await catalog.forActivity(isTool ? 'tool' : 'agent', toolName);
        if (!alive) return;
        body.replaceChildren();
        if (tabs) { Tabs.release(tabs); tabs = null; }
        for (const p of pages.values()) p.tab.destroy();
        pages.clear();
        if (!list.length) {
          el('div', 'asettings__empty', body).textContent = catalog.error ? t(AT.noTabs, { reason: catalog.error }) : t(AT.none);
          return;
        }
        tabs = Tabs.lease();
        tabs.mount(body, {
          tabs: tabDescs(),
          active: tabToShow(),
          onSelect: (key) => { preferredTab = key; syncVisible(); },
          renderPanel: (k, host) => { const x = list.find((y) => keyOf(y) === k); if (x) mountPage(x, host); },
          releasePanel: (k) => { const p = pages.get(k); if (p) { p.tab.destroy(); pages.delete(k); } },
        });
        syncVisible();
        // остальные вкладки — спросить сразу: видно, какие выключены
        probe(false);
      }
      // состояние вкладок, ещё не собранных: тот же get, без формы
      function probe(refresh, justMounted = null) {
        for (const x of list) {
          const k = keyOf(x);
          if (k === justMounted) continue;   // первая загрузка уже началась в mountPage
          if (pages.has(k)) { if (refresh) pages.get(k).tab.load(); continue; }
          commands.send(INTENT.ACTIVITY_SETTINGS_GET, { activity: id, module: x.module, tab: x.tab, language: Lang.current() }).then((r) => {
            if (!alive || pages.has(k)) return;
            states.set(k, r.status === 'done' ? 'ok' : { reason: r.reason || r.status, text: r.text || null });
            paintTabStates();
          });
        }
      }

      paintHead();
      build();
      const offs = [
        Lang.watch(() => { paintHead(); paintTabStates(); }),
        catalog.watch(() => build()),
        mirror.worldView?.watch(() => { for (const { tab } of pages.values()) tab.invalidate(); }),
        colors ? colors.watch((ids) => { if (!ids || ids.includes(id)) { paintHead(); panel.retone(ACTIVITY_SETTINGS, id); } }) : () => {},
        mirror.watch((ch) => { for (const g of ch.gone) if (g.id === id) { note.hidden = false; note.textContent = t(AT.ended); } }),
      ];
      return {
        el: root,
        onShow() {
          paintHead();
          if (tabs) {
            const key = tabToShow();
            const alreadyMounted = pages.has(key);
            tabs.setActive(key);
            probe(true, alreadyMounted ? null : key);
          }
          panelShown = true;
          syncVisible();
        },
        onHide() { panelShown = false; syncVisible(); },
        destroy() {
          alive = false;
          document.removeEventListener('visibilitychange', syncVisible);
          for (const off of offs) off?.();
          for (const p of pages.values()) p.tab.destroy();
          pages.clear();
          if (tabs) Tabs.release(tabs);
          titles.delete(id);
        },
      };
    },
  });
}
