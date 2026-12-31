// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ОБОЛОЧКА — раскладка на весь экран и кнопки управления ею.

   Кнопки — в полосе над графом (слоты 'bar:<полоса>:start' / ':end', layout/layout.js; вкладок в главной области
   нет, П-1):
     - скрыть / показать левую панель — первой слева; стоит на одном месте при любом состоянии панели (решение автора
       10.10.2026: кнопка не прыгает и стоит со стороны того, чем управляет);
     - правая панель (src/panel/), консоль и переключатель темы — справа в той же полосе.

   В шапке консоли справа — микрокнопка «Отладка»: показать / спрятать приборы стенда (группа вкладок 'debug',
   layout.showTabGroup). По умолчанию спрятаны.

   Что скрыто и какая тема — запоминается у пользователя (localStorage — удобство одного браузера; недоступно —
   работаем без запоминания). По умолчанию левая панель показана, консоль скрыта.

   Кнопки — свои маленькие: иконка красится цветом текста (CSS mask + currentColor), чтобы следовать теме.
   Button библиотеки рисует иконку фоновой картинкой — её цвет от темы не зависит. */

import { contributeBarSeparator } from './bar-sep.js';
import { iconButton } from './icon-button.js';
import { addSheen } from './icon-sheen.js';
import { tip } from './tips.js';
import { shellTexts as S } from './texts.js';
import { bindAttr, bindText, T, t } from '../core/lang/index.js';
import { Theme } from '../core/theme.js';
import { Registry } from '../core/registry.js';
import { createLayout } from '../layout/layout.js';
import { panelTexts } from '../panel/texts.js';
import { loadValue, saveValue } from '../core/local-store.js';

const KEY = 'intergentum.shell';

function readState() { const v = loadValue(KEY, null); return v && typeof v === 'object' && !Array.isArray(v) ? v : {}; }
function writeState(s) { saveValue(KEY, s); }

/* spec — раскладка (дерево панелей).
   keys — какие ячейки и места управляются оболочкой:
     { left: ключ ячейки левой панели, bottom: ключ ячейки консоли, bottomTabs: ключ группы вкладок консоли,
       mainBar: имя полосы кнопок над графом } */
export function createShell(root, spec, ctx, keys) {
  const state = Object.assign({ left: false, bottom: true, debug: true }, readState());   // true = скрыто
  let leftBtn = null, bottomBtn = null, themeBtn = null, panelBtn = null, debugBtn = null;
  let layout = null;

  // Подсказки кнопок — привязкой к ключу (на смену языка их переписывает центр языка), здесь — только выбор ключа.
  const sync = () => {
    if (leftBtn) { leftBtn.toggleAttribute('data-on', !state.left); leftBtn.setTitle(state.left ? S['left.show'] : S['left.hide']); }
    if (bottomBtn) { bottomBtn.toggleAttribute('data-on', !state.bottom); bottomBtn.setTitle(state.bottom ? S['console.show'] : S['console.hide']); }
    if (panelBtn && ctx.panel) panelBtn.toggleAttribute('data-on', ctx.panel.shown);
    if (debugBtn) { debugBtn.toggleAttribute('data-on', !state.debug); debugBtn.setTitle(state.debug ? S['debug.show'] : S['debug.hide']); }
    if (themeBtn) {
      const dark = Theme.get() === 'dark';
      themeBtn.setIcon(dark ? 'src/icons/sun.svg' : 'src/icons/moon.svg');
      themeBtn.setTitle(dark ? S['theme.light'] : S['theme.dark']);
    }
  };

  function toggle(which) {
    state[which] = !state[which];
    if (which === 'debug') layout.showTabGroup(keys.bottomTabs, 'debug', !state.debug);
    else layout.setCollapsed(which === 'left' ? keys.left : keys.bottom, state[which]);
    writeState(state);
    sync();
  }

  // вклады в слоты — до сборки раскладки (она рисует слоты при сборке)
  // Логотип и подпись версии занимают общий зазор между кнопками.
  Registry.contribute('bar:' + keys.mainBar + ':middle', { id: 'shell.title', order: 0, render(host) {
    const brand = document.createElement('div');
    brand.className = 'app-bar__brand';
    brand.lang = 'en';
    const title = document.createElement('div');
    title.className = 'app-bar__title';
    const version = document.createElement('span');
    version.className = 'app-bar__version';
    bindText(version, S['brand.version']);
    brand.setAttribute('role', 'img');
    bindAttr(brand, 'aria-label', S['brand.label'], { version: T(S['brand.version']) });
    brand.append(title, version);
    host.appendChild(brand);
    addSheen(title);   // блик — той же волной, что значки (icon-sheen.js)
  } });
  Registry.contribute('bar:' + keys.mainBar + ':start', { id: 'shell.left-toggle', order: 0, render(host) {
    leftBtn = iconButton('src/icons/sidebar.svg', '', () => toggle('left'), 'layout');
    return host.appendChild(leftBtn);
  } });
  if (ctx.openTab) Registry.contribute('bar:' + keys.mainBar + ':start', { id: 'shell.new-tab', order: 0.25, render(host) {
    const button = iconButton('src/icons/new-window.svg', S['window.new'], () => {
      if (!ctx.openTab(layout.find('graph')?.captureCamera())) window.alert(t(S['window.failed']));
    }, 'layout');
    tip(button, S['window.hint'], { title: T(S['window.new']) });
    return host.appendChild(button);
  } });
  // группы полосы над графом и разделители между ними — порядок в app/bar-sep.js
  contributeBarSeparator('bar:' + keys.mainBar + ':end', 'shell.sep-tools', 19);
  contributeBarSeparator('bar:' + keys.mainBar + ':end', 'shell.sep-graph', 29);
  // правая панель — самой правой кнопкой, видна всегда: иначе её появление сдвигало бы полосу (владелец, 19.10.2026)
  if (ctx.panel) Registry.contribute('bar:' + keys.mainBar + ':end', { id: 'shell.panel-toggle', order: 100, render(host) {
    panelBtn = iconButton('src/icons/panel.svg', panelTexts.toggle, () => ctx.panel.toggle(), 'layout');
    return host.appendChild(panelBtn);
  } });
  Registry.contribute('bar:' + keys.mainBar + ':end', { id: 'shell.console-toggle', order: 32, render(host) {
    bottomBtn = iconButton('src/icons/console.svg', '', () => toggle('bottom'), 'layout');
    return host.appendChild(bottomBtn);
  } });
  Registry.contribute('bar:' + keys.mainBar + ':end', { id: 'shell.theme', order: 31, render(host) {
    themeBtn = iconButton('', '', () => Theme.toggle(), 'theme');
    return host.appendChild(themeBtn);
  } });

  // приборы стенда — микрокнопкой справа в шапке консоли
  if (keys.bottomTabs) Registry.contribute('tabs:' + keys.bottomTabs + ':end', { id: 'shell.debug-toggle', order: 0, render(host) {
    debugBtn = iconButton('src/icons/debug.svg', '', () => toggle('debug'), 'layout');
    debugBtn.classList.add('shell-btn--micro');
    return host.appendChild(debugBtn);
  } });

  // начальное состояние скрытия — прямо в описание раскладки, чтобы скрытое не мелькнуло
  const markCollapsed = (node) => {
    if (node && node.type === 'tabs' && node.key === keys.bottomTabs) node.hiddenGroups = state.debug ? ['debug'] : [];
    if (!node || node.type !== 'split') return;
    for (const c of node.children) {
      if (c.key === keys.left) { c.collapsible = true; c.collapsed = !!state.left; }
      if (c.key === keys.bottom) { c.collapsible = true; c.collapsed = !!state.bottom; }
      markCollapsed(c.node);
    }
  };
  markCollapsed(spec);

  layout = createLayout(root, spec, ctx);
  sync();
  const offTheme = Theme.watch(sync);
  const offPanel = ctx.panel ? ctx.panel.watch(sync) : () => {};

  return {
    layout,
    toggle,
    destroy() { offTheme(); offPanel(); layout.destroy(); root.textContent = ''; },
  };
}
