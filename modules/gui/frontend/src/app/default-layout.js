// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Раскладка по умолчанию.

   ┌───────────────┬──────────────────────────────────────┐
   │ файлы         │ [кнопки полосы 'main']               │
   ├───────────────┤                       ┌──────────────┤
   │ агенты и тулы │        граф           │ правая панель│  ← поверх графа
   │               ├───────────────────────┴──────────────┤
   │               │ консоль                              │
   └───────────────┴──────────────────────────────────────┘

   Вкладок в главной области нет (П-1): граф всегда, всё «крупное» — в правой панели. Левая колонка (key 'left') и
   консоль (key 'console') скрываются кнопками (app/shell.js): кнопка левой панели — первой в полосе, консоль, тема и
   панель — справа в той же полосе.
   Консоль по умолчанию скрыта. В ней — журнал и приборы стенда (поток, инспектор модели, часы, запись) — группа
   'debug': спрятана, пока не нажата микрокнопка «Отладка» справа в шапке консоли (app/shell.js; владелец, 22.10.2026:
   «в продакшене этого не должно быть»). Дерево файлов
   есть всегда; нет модуля файлов — дерево пишет, что дерева в потоке нет. */

/* Заголовки — у представлений в реестре (app/main.js); у приборов консоли — из их модулей. */
export function defaultLayout() {
  return {
    type: 'split', dir: 'row',
    children: [
      { key: 'left', size: 0.22, min: 180, node: {
        type: 'split', dir: 'col',
        children: [
          // «агенты и тулы» — четверть высоты, их обычно мало; файлы и настройки — остальное (владелец, 30.10.2026)
          { size: 3 / 4, min: 80, node: { type: 'view', key: 'files', view: 'files' } },
          { size: 1 / 4, min: 120, node: { type: 'view', key: 'activities', view: 'activity-tree' } },
        ],
      } },
      { size: 0.78, min: 320, node: {
        type: 'split', dir: 'col',
        children: [
          { size: 0.78, min: 160, node: { type: 'view', key: 'graph', view: 'graph', bar: 'main', overlay: 'panel' } },
          { key: 'console', size: 0.3, min: 60, node: {
            type: 'tabs', key: 'console-tabs',
            items: [
              { key: 'stream', view: 'inst-stream', group: 'debug' },
              { key: 'inspector', view: 'inst-inspector', group: 'debug' },
              { key: 'journal', view: 'inst-journal' },
              { key: 'clock', view: 'clock-stats', group: 'debug' },
              { key: 'rec', view: 'inst-rec', group: 'debug' },
            ],
            active: 'journal',
          } },
        ],
      } },
    ],
  };
}
