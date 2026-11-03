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
   Мир модуля в окне (решение владельца 30.10; бекенд — server/windows.py): пока вкладка открыта хоть раз (событие
   gui.opened), «модуль» на каждом шаге позиции кладёт себе I-кадр мира макета — это его «запись» (понятие модуля, не
   gui). «Смотреть» — ответ с ключом world_view: окно показывает кадр на позиции вместо живого мира, надпись плашки и
   кнопку возврата задаёт «модуль»; кадры окно тянет командой world_view_frames (здесь — frames()). «Живой мир» —
   world_view: null. Мир не перематывается — это образец формы.
   Щелчки в дереве (решение владельца 30.10): «модуль» подписан на щелчки в дереве файлов (как .gui/files_tree.toml);
   щелчок по его записи — запечатанной папке в recordings — пультом открывает свою вкладку с выбранной записью
   (data { recording, play }); двойной — ещё и play: true. */

import * as B from '../frame/build.js';
import { STATUS } from '../command/schema.js';

export const DEMO_MODULE = 'timeline_demo';
const TAB = 'timeline';
const ICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12h18"/><path d="M7 8v8M12 6v12M17 9v6"/></svg>';

const REC = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="7" fill="currentColor"/></svg>';
const PLAY = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M8 5l11 7-11 7z" fill="currentColor"/></svg>';

export function createMockCustomTabs() {
  const model = { paused: false, position: 0, length: 120, breakpoints: [] };
  const versions = {};
  let clock = 0, sentV = 0, ticks = 0;
  const touch = (key, value) => { model[key] = value; versions[key] = ++clock; };
  for (const k of Object.keys(model)) touch(k, model[k]);

  const plain = (v) => (Array.isArray(v) ? v.slice() : v);
  const MAX_FRAMES = 120;
  const recorded = new Map();          // позиция → байты I-кадра мира макета
  let recording = false, watching = null, cursor = null;
  const nearest = (pos) => { for (let p = pos; p >= 0; p--) if (recorded.has(p)) return p; return null; };
  const spec = () => ({ source: 'demo', position: watching,
    banner: { ru: `Сейчас отображается: запись «перемотка» · ${watching}`, en: `Now showing: recording «timeline» · ${watching}` },
    button: { ru: 'К живому миру', en: 'To the live world' } });
  return {
    // такт: нужен ли кадр записи на текущей позиции (вкладку открывали, кадра ещё нет)
    wantsFrame: () => recording && !recorded.has(model.position),
    keepFrame(bytes) {
      recorded.set(model.position, bytes);
      if (recorded.size > MAX_FRAMES) recorded.delete(recorded.keys().next().value);
    },
    // меню записи дерева (как .gui/files_menu/ модуля): «Открыть в перемотке» — у запечатанных записей в recordings
    filesMenuGroups: () => [{ module: DEMO_MODULE, group: 'timeline', order: 10, items: [
      { id: 'open_record', kind: 'item', title: { ru: 'Открыть в «Перемотке»', en: 'Open in «Timeline»' }, for: ['dir'] }] }],
    filesMenuState(args) {
      const names = Array.isArray(args.names) ? args.names : [];
      const ours = !!args.sealed && names[names.length - 2] === 'recordings';
      return { items: { open_record: { visible: ours, enabled: ours, note: null } } };
    },
    filesMenuClick(args) {
      if (args.item !== 'open_record') return { error: 'unknown item' };
      return { error: null, open: { id: `${DEMO_MODULE}.${TAB}`, data: { recording: args.name, play: false } } };
    },
    // щелчок в дереве файлов → данные «открой мою вкладку» или null (щелчок не по записи)
    treeClick(args) {
      const names = Array.isArray(args.names) ? args.names : [];
      if (!args.sealed || names[names.length - 2] !== 'recordings') return null;
      return { id: `${DEMO_MODULE}.${TAB}`, data: { recording: args.name, play: args.click === 'double' } };
    },
    event(args) {
      if (args.module !== DEMO_MODULE || args.tab !== TAB) return { status: STATUS.REFUSED, reason: 'no_tab' };
      if (args.event === 'opened') recording = true;
      return { status: STATUS.DONE, value: {} };
    },
    frames(args) {
      if (watching === null) return { status: STATUS.REFUSED, reason: 'no_world_view' };
      const at = nearest(watching);
      if (at === null || (!args.fresh && cursor === at)) return { status: STATUS.DONE, value: { reset: false, frames: [], more: false, position: watching } };
      cursor = at;
      return { status: STATUS.DONE, value: { reset: true, frames: [recorded.get(at)], more: false, position: watching } };
    },
    leave() { watching = null; cursor = null; },
    registry() {
      return [{ id: `${DEMO_MODULE}.${TAB}`, module: DEMO_MODULE, tab: TAB, title: { ru: 'Перемотка', en: 'Timeline' },
        help: { ru: 'Пауза, перемотка, точки останова (образец вкладки модуля)', en: 'Pause, seek, breakpoints (module tab sample)' },
        icon: { mime: 'image/svg+xml', data: ICON }, order: 1, color: '#c08a2d', native: true,
        source_url: 'src/stream/mock/mock-tab-timeline.js',
        // вид кнопки (badge.js): идёт — красная точка мигает; показ записи — зелёный «▶»
        icons: [{ name: 'rec', icon: { mime: 'image/svg+xml', data: REC } }, { name: 'play', icon: { mime: 'image/svg+xml', data: PLAY } }],
        badge: true, badge_url: 'src/stream/mock/mock-tab-timeline-badge.js' }];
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
        case 'watch': watching = at(a.position ?? model.position); cursor = null; break;
        case 'live': watching = null; cursor = null; return { status: STATUS.DONE, value: { value: { v: clock, world_view: null } } };
        default: return { status: STATUS.REFUSED, reason: 'failed', text: `op ${args.op}?` };
      }
      // смотрим запись — ответ несёт новую позицию просмотра (seek двигает и её)
      if (watching !== null && args.op === 'seek') watching = model.position;
      return { status: STATUS.DONE, value: { value: watching === null ? { v: clock } : { v: clock, world_view: spec() } } };
    },
  };
}
