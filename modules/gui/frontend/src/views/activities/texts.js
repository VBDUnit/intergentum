// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Тексты дерева активностей. Строки дерева — данные, не здесь. */

import { defineTexts } from '../../core/lang/index.js';

export const activitiesTexts = defineTexts('activities', {
  // заголовок области — «агенты и тулы»: понятнее человеку, чем «активности» (владелец, 29.10.2026)
  title: { en: 'Agents and tools', ru: 'Агенты и тулы' },
  // строка GUI-активности (приветственная плашка в графе)
  gui: { en: 'Welcome', ru: 'Приветствие' },
  // подсказка «последнее сообщение» у строки (last-message-tip.js)
  tipEmpty: { en: '(no messages in the feed)', ru: '(в ленте нет сообщений)' },
  tipSystem: { en: 'system', ru: 'система' },
  tipThinking: { en: '[thinking] {text}', ru: '[размышление] {text}' },
  tipAttachment: { en: '[attachment: {name}]', ru: '[вложение: {name}]' },
});
