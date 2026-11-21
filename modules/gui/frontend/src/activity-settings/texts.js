// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Тексты настроек активности. Подписи вкладок и полей — данные (шаблоны модулей),
   не здесь; здесь — рамка и причины отказов. */

import { defineTexts } from '../core/lang/index.js';

export const activitySettingsTexts = defineTexts('activitySettings', {
  tab: { en: 'Settings: {name}', ru: 'Настройки: {name}' },
  open: { en: 'Settings', ru: 'Настройки' },
  tabHint: { en: 'Click another activity to open its settings. Double-click — go to this one in the graph', ru: 'Щелчок по другой активности — её настройки. Двойной щелчок — перейти к этой в графе' },
  marker: { en: 'Settings are open for {name}', ru: 'Открыты настройки: {name}' },
  agent: { en: 'agent', ru: 'агент' },
  tool: { en: 'tool {name}', ru: 'тул {name}' },
  loading: { en: 'Asking the module…', ru: 'Спрашиваем модуль…' },
  none: { en: 'No module offers settings for this activity.', ru: 'Ни один модуль не предлагает настроек для этой активности.' },
  noTabs: { en: 'The list of settings did not come: {reason}', ru: 'Список настроек не пришёл: {reason}' },
  own: { en: 'Set for this activity (differs from the common one)', ru: 'Своё у этой активности (не как у всех)' },
  resetOwn: { en: 'Back to the common value', ru: 'Вернуть общее' },
  resetOwnTo: { en: 'Common: {value}', ru: 'Общее: {value}' },
  missing: { en: 'The module did not report this setting', ru: 'Модуль не сообщил эту настройку' },
  ended: { en: 'The activity has finished — its settings are gone.', ru: 'Активность завершилась — настроек у неё больше нет.' },
  badRefresh: { en: 'refresh_ms must be a positive integer.', ru: 'refresh_ms должен быть положительным целым.' },
  badViewer: { en: 'The viewer name is missing.', ru: 'Не указано имя просмотрщика.' },
  noFieldReader: { en: 'This module does not provide periodic reading for the field.', ru: 'Модуль не поддерживает периодическое чтение поля.' },
  fieldReadFailed: { en: 'Could not read the field. {reason}', ru: 'Не удалось прочитать поле. {reason}' },
  // причины отказа
  'r.no_function': { en: 'The module {module} has no settings functions — this tab does not work.', ru: 'У модуля {module} нет функций настроек — вкладка не работает.' },
  'r.failed': { en: 'The module {module} failed: {text}', ru: 'Модуль {module} упал: {text}' },
  'r.out_of_zone': { en: 'The activity is outside this backend’s zone: only own activities can be changed.', ru: 'Активность вне зоны этого бекенда: менять можно только свои.' },
  'r.floor_off': { en: 'Operator editing is turned off in the gui module settings.', ru: 'Правка оператором выключена в настройках модуля gui.' },
  'r.no_tab': { en: 'The module no longer has this tab.', ru: 'У модуля больше нет этой вкладки.' },
  'r.activity_gone': { en: 'The activity has finished — its settings are gone.', ru: 'Активность завершилась — настроек у неё больше нет.' },
  'r.timeout': { en: 'The backend did not answer.', ru: 'Бекенд не ответил.' },
  'r.other': { en: 'Refused: {reason}', ru: 'Отказ: {reason}' },
});
