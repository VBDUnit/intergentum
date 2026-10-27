// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* МАКЕТ: рассказы модулей и строки субтитров (команда about) — для выдуманного мира макета.

   Настоящие строки живут в `.gui/subtitles/` модулей и приходят от бекенда; макет их не копирует (две правды разошлись
   бы при первой правке). Здесь — свои строки про сам демо-мир, той же формы: текст на всех языках и условие кадра when
   (признаки — те же, что считает комментатор). Стенд показывает механику, а не содержание системы. */

import { STATUS } from '../command/schema.js';

const LINES = [
  { ru: 'Это демо-мир: агенты здесь не думают, а читают стихи', en: 'This is a demo world: the agents here do not think, they read poems' },
  { ru: 'Стихи в демо — общественное достояние, на двух языках', en: 'The poems in the demo are in the public domain, in two languages' },
  { ru: 'Провайдер demo.lyrics выдуман: модель здесь — сборник стихов', en: 'The demo.lyrics provider is made up: the model here is a book of poems', when: [['agent']] },
  { ru: 'Демо-тулы ничего не делают: они просто отвечают через пару тактов', en: 'Demo tools do nothing: they just answer after a couple of ticks', when: [['tool']] },
  { ru: 'В демо субагенты рождаются по рулетке, а не по замыслу', en: 'In the demo subagents are born by roulette, not by design', when: [['birth'], ['kin']] },
];

export function createMockAbout() {
  return {
    about: () => ({ status: STATUS.DONE, value: { modules: [{ module: 'demo', title: 'Демо', summary: 'Выдуманный мир макета.', lines: LINES }] } }),
  };
}
