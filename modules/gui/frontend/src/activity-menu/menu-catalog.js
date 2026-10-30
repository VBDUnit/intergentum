// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПУНКТЫ МЕНЮ АКТИВНОСТИ ОТ МОДУЛЕЙ — каталог групп и живое состояние.

   Группы (разобранные модулем gui файлы `.gui/activity_menu/<группа>.toml`) спрашиваем раз командой
   activity_menu_groups и держим; переспрашиваем по уведомлению menu_groups_changed.

   Модуль может ответить не состоянием пунктов, а целым деревом («мои пункты теперь другие») — дерево запоминается
   для этой активности и при следующем открытии меню показывается сразу (выключенным, пока модуль не ответил).

   Чистые функции (без канала — для тестов): pickItems — отбор пунктов по for / tools, menuRows — пункты одного
   модуля в пункты ContextMenu. */

import { INTENT } from '../link/commands.js';
import { NOTICE } from '../stream/command/schema.js';
import { maskMatch } from '../activity-settings/catalog.js';
import { pickTitle } from '../files/settings/model.js';

/* Отбор пунктов для активности: for (agent / tool; у пункта подменю нет for — как у родителя), у тула — tools (маски
   имён). Подменю без единого пункта — не показывается. → новое дерево. */
export function pickItems(items, nature, toolName, inherited = null) {
  const out = [];
  for (const it of Array.isArray(items) ? items : []) {
    if (!it || typeof it !== 'object') continue;
    const forList = Array.isArray(it.for) ? it.for : inherited;
    if (it.kind !== 'divider' && it.kind !== 'header') {
      if (forList && !forList.includes(nature)) continue;
      if (nature === 'tool' && Array.isArray(it.tools) && it.tools.length && !it.tools.some((m) => maskMatch(m, toolName))) continue;
    }
    if (Array.isArray(it.items)) {
      const sub = pickItems(it.items, nature, toolName, forList);
      if (!sub.some((x) => x.kind !== 'divider' && x.kind !== 'header')) continue;
      out.push({ ...it, items: sub });
    } else out.push(it);
  }
  // разделители по краям и подряд — убрать
  return out.filter((x, i, a) => x.kind !== 'divider' || (i > 0 && i < a.length - 1 && a[i - 1].kind !== 'divider'));
}

// id пунктов дерева (с подменю) — модуль gui зовёт функцию модуля только про них
export function itemIds(items, out = []) {
  for (const it of items) {
    if (it.id != null && it.kind !== 'divider' && it.kind !== 'header') out.push(String(it.id));
    if (Array.isArray(it.items)) itemIds(it.items, out);
  }
  return out;
}

const titleOf = (it, lang) => pickTitle(it.title, lang, null) || String(it.id);

/* Пункты одного модуля → пункты ContextMenu (подменю — ветками, Л-34).
   answer — ответ модуля: null (ещё не ответил — всё выключено), { items: { id: { visible, enabled, note } } },
   { tree } (дерево уже подставлено вызывающим — у пунктов свои visible / enabled / note) или { error } (тогда
   errorNote — «почему выключено» на языке интерфейса). Ветка до ответа модуля раскрывается (пункты в ней выключены),
   выключена — только если модуль так сказал. note — подсказкой и второй строкой (Л-34). */
export function menuRows(module, items, answer, lang, errorNote = null) {
  const rows = [];
  const st = answer && answer.items && typeof answer.items === 'object' ? answer.items : null;
  const ready = !!answer && !answer.error;
  for (const it of items) {
    if (it.kind === 'divider') { rows.push({ kind: 'divider' }); continue; }
    const s = (st && st[it.id]) || it;
    if (s.visible === false) continue;
    if (it.kind === 'header') { rows.push({ kind: 'header', label: titleOf(it, lang) }); continue; }
    const id = module + '/' + it.id, label = titleOf(it, lang);
    if (Array.isArray(it.items)) {
      const sub = menuRows(module, it.items, answer, lang, errorNote);
      if (!sub.some((r) => r.kind !== 'divider' && r.kind !== 'header')) continue;
      const off = ready && s.enabled === false;
      rows.push({ id, label, items: sub, disabled: off, note: off ? s.note || null : null });
      continue;
    }
    const enabled = ready && s.enabled !== false;
    const note = !ready ? (answer ? errorNote : null) : (enabled ? null : s.note || null);
    rows.push({ id, label, disabled: !enabled, note });
  }
  return rows.filter((x, i, a) => x.kind !== 'divider' || (i > 0 && i < a.length - 1 && a[i - 1].kind !== 'divider'));
}

/* Каталог одного вида меню. По умолчанию — меню активности; меню записи дерева файлов (files/files-menu.js) — тот же
   каталог со своими командами: spec { groups, state, click, notice, target } — намерения, уведомление ответа модуля и
   имя поля цели (activity | entry). У меню дерева уведомления «группы изменились» нет (changed: null). */
const ACTIVITY_SPEC = { groups: INTENT.ACTIVITY_MENU_GROUPS, state: INTENT.ACTIVITY_MENU_STATE, click: INTENT.ACTIVITY_MENU_CLICK,
  notice: NOTICE.MENU_STATE, changed: NOTICE.MENU_GROUPS_CHANGED, target: 'activity' };

export function createMenuCatalog(mirror, commands, spec = ACTIVITY_SPEC) {
  let groups = null, asking = null, gen = 0;   // gen — поколение набора групп (как у каталога вкладок)
  const trees = new Map();   // `${activity}\n${module}` → последнее дерево, присланное модулем
  const subs = new Set();    // fn({ activity, module, answer })
  const key = (id, module) => id + '\n' + module;

  // Вопрос, заданный до «набор изменился», — устаревший: его ответ не применяется, ждущие получают ответ нового.
  function ask() {
    if (asking && asking.gen === gen) return asking.promise;
    const mine = gen;
    const promise = commands.send(spec.groups, {}).then((r) => {
      if (mine !== gen) return ask();
      asking = null;
      groups = r.status === 'done' && r.value && Array.isArray(r.value.groups) ? r.value.groups : (groups || []);
      return groups;
    });
    asking = { gen: mine, promise };
    return promise;
  }
  const offNotice = mirror.listen('notice', ({ kind, value }) => {
    // новое окно бекенда (hello: бекенд перезапущен — набор модулей мог смениться) или «группы изменились» — заново
    if (kind === 'hello' || (spec.changed && kind === spec.changed)) { groups = null; gen++; ask(); return; }
    const target = value ? value[spec.target] : null;
    if (kind !== spec.notice || target == null || !value.module) return;
    if (Array.isArray(value.tree)) trees.set(key(target, value.module), value.tree);
    else if (value.items) trees.delete(key(target, value.module));
    for (const fn of subs) fn({ activity: target, target, module: value.module, answer: value });
  });
  const offGone = mirror.watch((ch) => {
    for (const g of ch.gone) for (const k of [...trees.keys()]) if (k.startsWith(g.id + '\n')) trees.delete(k);
  });
  ask();

  return {
    /* Модули с пунктами для этой активности, по порядку групп: [{ module, items }] (items — последнее дерево модуля
       или пункты его групп, уже отобранные по for / tools). Группы ещё не пришли — пусто. */
    forActivity(id, nature, toolName) {
      const byModule = new Map();
      const list = (groups || []).slice().sort((a, b) => (a.order ?? 100) - (b.order ?? 100)
        || (a.module < b.module ? -1 : a.module > b.module ? 1 : 0) || (a.group < b.group ? -1 : 1));
      for (const g of list) {
        if (!byModule.has(g.module)) byModule.set(g.module, []);
        byModule.get(g.module).push(...(byModule.get(g.module).length ? [{ kind: 'divider' }] : []), ...(g.items || []));
      }
      const out = [];
      for (const [module, items] of byModule) {
        const picked = pickItems(trees.get(key(id, module)) || items, nature, toolName);
        if (picked.some((x) => x.kind !== 'divider' && x.kind !== 'header')) out.push({ module, items: picked });
      }
      return out;
    },
    // Спросить модули о состоянии их пунктов: ответы — уведомлениями (watch)
    // id — цель меню: id активности или запись дерева (объект аргументов записи — у меню дерева)
    askState(id, modules, language) {
      const target = spec.target === 'entry' ? id : { activity: id };
      return commands.send(spec.state, {
        ...target, language, modules: modules.map((m) => ({ module: m.module, items: itemIds(m.items) })),
      });
    },
    click(id, module, item, language) {
      const target = spec.target === 'entry' ? id : { activity: id };
      return commands.send(spec.click, { ...target, module, item, language });
    },
    watch(fn) { subs.add(fn); return () => subs.delete(fn); },
    destroy() { offNotice(); offGone(); subs.clear(); },
  };
}
