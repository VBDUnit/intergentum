// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ЯЗЫК БИБЛИОТЕКИ КОНТРОЛОВ — следует языку интерфейса (либа: Л-6, Controls).

   У либы свои тексты (лента, поле ввода, вложения, меню) на ru и en — её словарь. Хозяин сообщает ей язык:
   Controls.setLanguage. Порядок при смене (договор либы): сначала свои надписи (центр языка переписывает привязки
   первым подписчиком Lang.watch), потом язык либы — её живые контролы переписываются синхронно и берут уже новые
   тексты хозяина (подписи вкладок, подвалы ленты). Подписка здесь создаётся после центра языка, поэтому идёт после
   привязок. */

import { Controls } from '../../vendor/controls/l4/controls.js';
import { Lang } from '../core/lang/index.js';

export function followLanguageInControls() {
  Controls.setLanguage(Lang.current());
  return Lang.watch((code) => Controls.setLanguage(code));
}
