// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Макет вкладки модуля для стенда (решение владельца 29.10: вкладки модулей; бекенд — server/custom_tabs.py).

   Модуль-образец «перемотка» (timeline_demo): пауза, позиция на шкале, точки останова. Как у настоящего модуля:
   - реестр вкладок — уведомлением custom_tabs (с каждым I-кадром, как hello у бекенда); код вкладки —
     mock-tab-timeline.js рядом (source_url), в странице окна (native);
   - модель — состояние модуля в кадрах: I — { v, model }, P — { v, set } (только ключи, изменённые после прошлого
     кадра: версия каждого ключа против версии прошлого кадра);
   - действие на вкладке — custom_tab_call { op, args } → ответ функции модуля; модель меняется у «модуля», изменение
     уходит ближайшим кадром.
   Мир не перематывается — это образец формы, а не механизм. */

import * as B from '../frame/build.js';
import { STATUS } from '../command/schema.js';

export const DEMO_MODULE = 'timeline_demo';
const TAB = 'timeline';
const ICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12h18"/><path d="M7 8v8M12 6v12M17 9v6"/></svg>';

export function createMockCustomTabs() {
  const model = { paused: false, position: 0, length: 120, breakpoints: [] };
  const versions = {};
  let clock = 0, sentV = 0, ticks = 0;
  const touch = (key, value) => { model[key] = value; versions[key] = ++clock; };
  for (const k of Object.keys(model)) touch(k, model[k]);

  const plain = (v) => (Array.isArray(v) ? v.slice() : v);
  return {
    registry() {
      return [{ id: `${DEMO_MODULE}.${TAB}`, module: DEMO_MODULE, tab: TAB, title: { ru: 'Перемотка', en: 'Timeline' },
        help: { ru: 'Пауза, перемотка, точки останова (образец вкладки модуля)', en: 'Pause, seek, breakpoints (module tab sample)' },
        icon: { mime: 'image/svg+xml', data: ICON }, order: 1, color: '#c08a2d', native: true,
        source_url: 'src/stream/mock/mock-tab-timeline.js' }];
    },
    // запись I-кадра: модель целиком
    recordI() {
      sentV = clock;
      const m = {};
      for (const k of Object.keys(model)) m[k] = plain(model[k]);
      return B.moduleState(DEMO_MODULE, 'i', B.dict({ v: clock, model: B.dict(m) }));
    },
    // такт мира: позиция идёт, пока не пауза; точка останова — пауза. → запись P или null (не менялось)
    step() {
      ticks++;
      if (!model.paused && ticks % 4 === 0) {
        const next = model.position >= model.length ? 0 : model.position + 1;
        touch('position', next);
        if (model.breakpoints.includes(next)) touch('paused', true);
      }
      if (clock === sentV) return null;
      const set = {};
      for (const [k, v] of Object.entries(versions)) if (v > sentV) set[k] = plain(model[k]);
      sentV = clock;
      return B.moduleState(DEMO_MODULE, 'p', B.dict({ v: clock, set: B.dict(set) }));
    },
    call(args) {
      if (args.module !== DEMO_MODULE || args.tab !== TAB) return { status: STATUS.REFUSED, reason: 'no_tab' };
      const a = args.args && typeof args.args === 'object' ? args.args : {};
      const at = (x) => Math.max(0, Math.min(model.length, Math.round(Number(x) || 0)));
      switch (args.op) {
        case 'pause': touch('paused', true); break;
        case 'resume': touch('paused', false); break;
        case 'seek': touch('position', at(a.position)); break;
        case 'breakpoint_add': { const p = at(a.position); if (!model.breakpoints.includes(p)) touch('breakpoints', [...model.breakpoints, p].sort((x, y) => x - y)); break; }
        case 'breakpoint_remove': touch('breakpoints', model.breakpoints.filter((p) => p !== at(a.position))); break;
        default: return { status: STATUS.REFUSED, reason: 'failed', text: `op ${args.op}?` };
      }
      return { status: STATUS.DONE, value: { value: { v: clock } } };
    },
  };
}
