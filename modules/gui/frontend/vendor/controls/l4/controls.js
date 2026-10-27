// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Controls — общие настройки либы для хозяина (сейчас — язык интерфейса).
//
//   Controls.setLanguage('en');                 // тексты либы на этом языке
//   Controls.setTextSource((key, params, lang) => myDict(lang)[key]);  // подмена
//   Controls.refreshTexts();                    // «мой словарь поменялся»
//   Controls.onLanguageChange(({lang, prev, reason}) => …);  // → off
//
// Порядок у хозяина при смене языка: СНАЧАЛА свой словарь (подписи вкладок,
// подвалы ленты, складки), потом Controls.setLanguage — живые контролы
// переписываются синхронно внутри вызова и берут уже новые тексты хозяина.
// Механика и словарь — l1/texts.js.

import {Texts} from '../l1/texts.js';

export const Controls = {
  setLanguage: (code) => Texts.setLanguage(code),
  getLanguage: () => Texts.lang(),
  setTextSource: (fn) => Texts.setTextSource(fn),
  refreshTexts: () => Texts.refresh(),
  onLanguageChange: (fn) => Texts.onChange(fn),
  t: (key, params) => Texts.t(key, params),
  textKeys: () => Texts.keys(),
};
