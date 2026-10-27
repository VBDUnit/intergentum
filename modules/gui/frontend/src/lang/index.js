// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Языки интерфейса. Новый язык — строка здесь и тексты: поле языка в texts.js фич или
   слой одного языка рядом (src/lang/xx.js → addLayer('xx', {…})). Тест паритета (tests/frontend/lang.test.mjs) покажет, чего не
   хватает. Порядок строк — порядок в переключателе. */

import { Lang } from '../core/lang/index.js';

export function defineLanguages() {
  Lang.define('ru', 'Русский', 'Рус');
  Lang.define('en', 'English', 'Eng');
}
