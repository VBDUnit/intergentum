// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Тексты вкладок модулей. Содержимое вкладок — дело модуля, не здесь. */

import { defineTexts } from '../core/lang/index.js';

export const customTabTexts = defineTexts('customTab', {
  failed: { en: 'The tab failed: ', ru: 'Вкладка сломалась: ' },
  gone: { en: 'The module no longer provides this tab.', ru: 'Модуль больше не даёт эту вкладку.' },
});
