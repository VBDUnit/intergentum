// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Тексты палитр. Содержимое палитр — данные модуля, не здесь. */

import { defineTexts } from '../core/lang/index.js';

export const paletteTexts = defineTexts('palette', {
  find: { en: 'Find in palette', ru: 'Найти в палитре' },
  // подсказка поля: клавиши
  findKeys: { en: 'Enter / ↓ — next, Shift+Enter / ↑ — previous, Esc — clear', ru: 'Enter / ↓ — следующее, Shift+Enter / ↑ — предыдущее, Esc — очистить' },
});
