// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* МАКЕТ ПУНКТОВ МЕНЮ АКТИВНОСТИ ОТ МОДУЛЕЙ.

   Как у настоящего модуля gui: группы пунктов лежат у модулей в `.gui/activity_menu/<группа>.toml` (здесь — сразу
   разобранными); состояние пунктов модуль gui спрашивает у модуля-владельца функцией gui_activity_menu_state и отдаёт
   фронтенду уведомлением по мере готовности (медленный модуль не держит остальных); щелчок — функция
   gui_activity_menu_click либо, у пункта с `tool`, вызов этого тула лентой GUI.

   Модули макета нарочно разные:
   - compress — «Сжать контекст» (тул compress_context): выключен, если лента короткая или сжатие уже идёт;
   - roles — «Заблокировать все права» (функция, тулом быть не может); после блокировки модуль отдаёт ДРУГОЕ дерево:
     «Снять блокировку»;
   - debug — подменю «Отладка», отвечает медленно (1,5 с) и дописывает в дерево время ответа;
   - archives — пункт есть, функций нет (выключен «у модуля нет функции»);
   - files — пункт только тулам записи (tools = ["write*"]);
   - gui — сам себе (владелец, 22.10.2026): завершить активность. Агенту — «Попросить закончить» (функция: просьба
     сообщением в ленту, как велит канон — понятия «отмена» у ядра нет) и «Завершить немедленно»; тулу — только
     «Завершить немедленно» (тул просьбу прочтёт разве что кодом). Немедленно — тул stop_activity лентой GUI (ВРЕМЕННОЕ имя:
     в базовых тулах такого нет — правка канона; тело — kernel_delete_activity_async(id, cancel=True)). Самой GUI — не
     показываются. */

import { STATUS, NOTICE } from '../command/schema.js';

const T = (ru, en) => ({ ru, en });
const GROUPS = [
  { module: 'compress', group: 'compress', order: 10, items: [
    { id: 'compress', title: T('Сжать контекст', 'Compress context'), for: ['agent'], tool: 'compress_context' },
  ] },
  { module: 'roles', group: 'rights', order: 20, items: [
    { id: 'block', title: T('Заблокировать все права', 'Block all rights'), for: ['agent'] },
  ] },
  { module: 'debug', group: 'debug', order: 90, items: [
    { kind: 'divider' },
    { id: 'debug', title: T('Отладка', 'Debug'), for: ['agent', 'tool'], items: [
      { id: 'dump', title: T('Снимок ленты в журнал', 'Dump feed to the journal') },
      { id: 'ping', title: T('Пинг модуля', 'Ping the module') },
    ] },
  ] },
  { module: 'archives', group: 'archives', order: 30, items: [
    { id: 'archive', title: T('Архивировать ленту', 'Archive the feed'), for: ['agent', 'tool'] },
  ] },
  { module: 'gui', group: 'finish', order: 100, items: [
    { kind: 'divider' },
    { id: 'ask_finish', title: T('Попросить закончить', 'Ask to finish'), for: ['agent'] },
    { id: 'stop', title: T('Завершить немедленно', 'Stop now'), for: ['agent', 'tool'], tool: 'stop_activity' },
  ] },
  { module: 'files', group: 'write', order: 40, items: [
    { id: 'reveal', title: T('Показать записанный файл', 'Reveal the written file'), for: ['tool'], tools: ['write*'] },
  ] },
];
const L = (ctx, ru, en) => (ctx.language === 'en' ? en : ru);

/* deps: { acts, gui: () => GUI-активность, notice(kind, value), later(ms, fn), callTool(name, args), notify(level, code, text),
   blockRights(a, on), feedLen(a) } */
export function createMockActivityMenu(deps) {
  const { acts, gui, inZone, notice, later } = deps;   // inZone — проверка зоны бекенда (одна на макет, mock-source)
  const busy = new Set();          // активности, которые сейчас сжимаются
  const blocked = new Set();       // активности с заблокированными правами
  let pings = 0;
  // последнее дерево, отданное модулем (state → tree), по активности и модулю: щелчок ищет пункт в нём, иначе — в файле
  const trees = new Map();
  const treeKey = (id, module) => id + '\n' + module;

  // Публичные функции модулей: state(a, items, ctx) → { items } | { tree }; click(a, item, ctx) → null | текст
  const FN = {
    compress: {
      state(a, items, ctx) {
        const n = deps.feedLen(a);
        const why = busy.has(a.id) ? L(ctx, 'Сжатие уже идёт', 'Compression is running')
          : n < 6 ? L(ctx, 'Лента слишком короткая', 'The feed is too short') : null;
        return { items: { compress: { visible: true, enabled: !why, note: why } } };
      },
      // пункт с tool — щелчок исполняет модуль gui вызовом тула (click модуля не зовётся)
    },
    roles: {
      state(a, items, ctx) {
        if (!blocked.has(a.id)) return { items: { block: { visible: true, enabled: true } } };
        // дерево другое: пункт «снять блокировку» вместо «заблокировать»
        return { tree: [{ id: 'unblock', title: T('Снять блокировку прав', 'Unblock rights'), for: ['agent'], enabled: true }] };
      },
      click(a, item, ctx) {
        if (item === 'block') { blocked.add(a.id); deps.blockRights(a, true); return null; }
        if (item === 'unblock') { blocked.delete(a.id); deps.blockRights(a, false); return null; }
        return L(ctx, 'Нет такого пункта', 'No such item');
      },
    },
    debug: {
      delayMs: 1500,
      state(a, items, ctx) {
        const ms = 1500;
        return { tree: [
          { kind: 'divider' },
          { id: 'debug', title: T('Отладка', 'Debug'), for: ['agent', 'tool'], items: [
            { id: 'dump', title: T('Снимок ленты в журнал', 'Dump feed to the journal'), enabled: true },
            { id: 'ping', title: T(`Пинг модуля (ответ за ${ms} мс, пингов: ${pings})`, `Ping the module (answered in ${ms} ms, pings: ${pings})`), enabled: true },
          ] },
        ] };
      },
      click(a, item, ctx) {
        if (item === 'ping') { pings++; deps.notify('INFO', 'debug.ping', L(ctx, `пинг ${pings} от ${a.id}`, `ping ${pings} from ${a.id}`)); return null; }
        if (item === 'dump') { deps.notify('INFO', 'debug.dump', L(ctx, `лента ${a.id}: ${deps.feedLen(a)} сообщений`, `feed ${a.id}: ${deps.feedLen(a)} messages`)); return null; }
        return L(ctx, 'Нет такого пункта', 'No such item');
      },
    },
    // завершение: самой GUI — нет (её не завершают из её же интерфейса)
    gui: {
      state(a) {
        const self = gui() && a.id === gui().id;
        return { items: { ask_finish: { visible: !self && a.kind === 'agent', enabled: true }, stop: { visible: !self, enabled: true } } };
      },
      click(a, item, ctx) {
        if (item === 'ask_finish') { deps.askFinish(a, L(ctx, 'Пожалуйста, закончи работу: подведи итог и заверши задачу.', 'Please wrap up: summarize your result and finish the task.')); return null; }
        return L(ctx, 'Нет такого пункта', 'No such item');
      },
    },
    // archives — функций нет; files — тоже (пункт показывается выключенным)
  };

  const ctxOf = (args) => ({ gui: gui() ? gui().id : null, user: null, session: args.session || null,
    language: args.language === 'en' ? 'en' : 'ru', frontend: args.frontend || null, operator: { meta_edit: true, globals_edit: true } });
  const findItem = (list, id) => { for (const it of list || []) { if (it.id === id) return it; const s = findItem(it.items, id); if (s) return s; } return null; };

  // пункт с tool — модуль gui зовёт тул лентой GUI (права проверил бы распознаватель)
  function runTool(a, it, ctx) {
    if (it.tool === 'stop_activity') { deps.callTool('stop_activity', { activity: a.id }, () => {}); return null; }
    if (it.tool !== 'compress_context') return L(ctx, 'Тул недоступен', 'The tool is unavailable');
    if (busy.has(a.id)) return L(ctx, 'Сжатие уже идёт', 'Compression is running');
    busy.add(a.id);
    deps.callTool('compress_context', { activity: a.id }, () => busy.delete(a.id));
    return null;
  }
  // обычный пункт — функция gui_activity_menu_click модуля-владельца
  function runFunction(a, module, item, ctx) {
    const fn = FN[module];
    if (!fn || !fn.click) return 'no_function';
    try { return fn.click(a, item, ctx); } catch (e) { return String(e && e.message); }
  }

  return {
    groups() {
      return { status: STATUS.DONE, value: { groups: GROUPS.map((g) => ({ module: g.module, group: g.group, order: g.order, items: g.items })) } };
    },
    // Ответ сразу; состояние — уведомлениями menu_state по модулю, по мере готовности
    state(args) {
      const a = acts.get(args && args.activity);
      if (!a || a.kind === 'room') return { status: STATUS.REFUSED, reason: 'activity_gone' };
      if (!inZone(a)) return { status: STATUS.REFUSED, reason: 'out_of_zone' };
      const ctx = ctxOf(args);
      for (const m of Array.isArray(args.modules) ? args.modules : []) {
        const fn = FN[m.module];
        const send = (v) => notice(NOTICE.MENU_STATE, { activity: a.id, module: m.module, ...v });
        if (!fn || !fn.state) { later(50, () => send({ error: 'no_function' })); continue; }
        later(fn.delayMs || 80, () => {
          if (!acts.has(a.id)) return;
          try {
            const v = fn.state(a, m.items || [], ctx);
            if (v && v.tree) trees.set(treeKey(a.id, m.module), v.tree); else trees.delete(treeKey(a.id, m.module));
            send(v);
          } catch (e) { send({ error: 'failed', text: String(e && e.message) }); }
        });
      }
      return { status: STATUS.DONE };
    },
    click(args) {
      const a = acts.get(args && args.activity);
      if (!a || a.kind === 'room') return { status: STATUS.REFUSED, reason: 'activity_gone' };
      if (!inZone(a)) return { status: STATUS.REFUSED, reason: 'out_of_zone' };
      const ctx = ctxOf(args);
      const g = GROUPS.find((x) => x.module === args.module);
      const it = findItem(trees.get(treeKey(a.id, args.module)), args.item) || (g && findItem(g.items, args.item));
      if (!it) return { status: STATUS.REFUSED, reason: 'no_item' };
      const err = it.tool ? runTool(a, it, ctx) : runFunction(a, args.module, String(args.item), ctx);
      if (err === 'no_function') return { status: STATUS.REFUSED, reason: 'no_function' };
      // ошибку модуль gui и отвечает, и шлёт оповещением (видна во всех окнах, в журнале)
      if (err) deps.notify('WARNING', 'gui.menu_click_failed', `${args.module}/${args.item}: ${err}`);
      return { status: STATUS.DONE, value: { error: err || null } };
    },
    forget(id) {
      busy.delete(id); blocked.delete(id);
      for (const k of trees.keys()) if (k.startsWith(id + '\n')) trees.delete(k);
    },
  };
}
