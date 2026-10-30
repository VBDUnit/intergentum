// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Тексты правой панели и меню активности. */

import { defineTexts } from '../core/lang/index.js';

export const panelTexts = defineTexts('panel', {
  toggle: { en: 'Side panel', ru: 'Правая панель' },
  hide: { en: 'Hide the panel', ru: 'Спрятать панель' },
  close: { en: 'Close', ru: 'Закрыть' },
  empty: { en: 'Nothing is open. Open a chat from an activity menu: right-click a row in the tree or a node in the graph.',
           ru: 'Здесь пока ничего нет. Чат открывается из меню активности: правый щелчок по строке дерева или по ноде в графе.' },
  // подсказка вкладки активности
  tabHint: { en: 'Double-click to go to the activity in the graph', ru: 'Двойной щелчок — перейти к активности в графе' },
});

// вкладка завершившейся активности (activity-kind.js): строка вместо поля ввода и приписка к неотправленному черновику
export const endedTexts = defineTexts('ended', {
  agentAt: { en: 'Agent {name} finished at {time}', ru: 'Агент {name} завершил работу в {time}' },
  toolAt: { en: 'Tool {name} finished at {time}', ru: 'Тул {name} завершил работу в {time}' },
  agent: { en: 'Agent {name} finished', ru: 'Агент {name} завершил работу' },
  tool: { en: 'Tool {name} finished', ru: 'Тул {name} завершил работу' },
  unsentAgent: { en: '{text}\n\n(not sent because the agent finished)', ru: '{text}\n\n(не отправлено, потому что агент завершил работу)' },
  unsentTool: { en: '{text}\n\n(not sent because the tool finished)', ru: '{text}\n\n(не отправлено, потому что тул завершил работу)' },
});

export const activityMenuTexts = defineTexts('activityMenu', {
  open: { en: 'Open in the panel', ru: 'Открыть в панели' },
  openPinned: { en: 'Open and pin', ru: 'Открыть и закрепить' },
  showInGraph: { en: 'Show in the graph', ru: 'Показать в графе' },
  settings: { en: 'Settings', ru: 'Настройки' },
  copy: { en: 'Copy', ru: 'Копировать' },
  // почему пункт модуля выключен, если модуль не ответил состоянием
  noFunction: { en: 'the module has no function', ru: 'у модуля нет функции' },
  timeout: { en: 'the module did not answer', ru: 'модуль не ответил' },
  failed: { en: 'the module failed', ru: 'ошибка модуля' },
});
