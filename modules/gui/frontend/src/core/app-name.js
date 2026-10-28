// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Имя системы — в одном месте.
   Кодовое имя меняется (R26 → fmaos → …), финальное не выбрано. Везде в коде, где имя нужно показать
   человеку или использовать как префикс, берём его отсюда. */

export const APP = Object.freeze({
  name: 'fmaos',          // короткое имя: префиксы, ключи локального хранения
  title: 'Intergentum',   // как показываем человеку
});
