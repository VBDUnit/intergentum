// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* МАКЕТ ПАЛИТР МОДУЛЕЙ (правка канона К-Г9).

   Как у настоящего модуля gui: кнопка палитры лежит у модуля в `.gui/palettes/<палитра>.toml` (здесь — сразу
   разобранной: title, help, icon, order; id палитры — имя файла; icon — путь к файлу значка у модуля, svg или png:
   модуль gui читает файл и отдаёт фронтенду содержимое с типом { mime, data }); всё остальное — публичные функции модуля-владельца:
   gui_palette_items (что в палитре), gui_palette_targets (на кого из присланных кандидатов можно положить),
   gui_palette_drop (что сделать — СПИСОК вызовов тулов). Модуль gui сам ничего не решает: печатает вызовы лентой своей
   GUI-активности по очереди (`"$1"` в аргументах — значение, которое вернул первый вызов) и отдаёт итог.

   Модули макета:
   - skills — палитра «Скиллы». На агента — load_skill_for (своя комната GUI) / load_skill_for_interroom; на плашку GUI —
     create_agent с ролью по умолчанию, затем load_skill_for на новорождённого (решение владельца 17.10: «два вызова»).
   - roles — палитра «Роли». На агента — assign_role / assign_role_interroom; на плашку GUI — create_agent с этой ролью.
   Тулы бросков идемпотентны (владелец 17.10): навык уже есть — «уже умею», та же роль — «уже такой»; ответ тула помечен
   «уже» → итог броска refused с reason: 'already'. Как распознать «уже» — забота тула (здесь — его память у активности).
   Цели — агенты зоны GUI и сама GUI-активность; тулы — не цели. */

import { STATUS } from '../command/schema.js';

const T = (ru, en) => ({ ru, en });
// цвета элементов: у палитры — по умолчанию (#@ color в .gui/palettes), у элемента — свой (ответ gui_palette_items)
const SKILL_BLUES = ['#2f6fd0', '#3b82f6', '#2563a8', '#4a7fd6', '#1f5fb0', '#5a8fe0', '#3570c0', '#2b7bd8', '#4169b8', '#3d8ae8'];
const ROLE_GREENS = ['#2f9e5a', '#3fae4f', '#2a8a62', '#4caf6a', '#23935a', '#5ab05a', '#36a070'];
const SKILLS = [
  ['code-review', T('Ревью кода', 'Code review'), T('Читать дифф как ревьюер: ошибки, гонки, имена, тесты. Замечания — по месту, с предложением правки.', 'Read a diff like a reviewer: bugs, races, names, tests. Remarks in place, with a suggested fix.')],
  ['research', T('Исследование', 'Research'), T('Поиск по источникам, сверка, выжимка с цитатами и ссылками.', 'Search sources, cross-check, a digest with quotes and links.')],
  ['tests', T('Тесты', 'Tests'), T('Писать тесты к коду: граничные случаи, регрессии, без моков там, где можно без них.', 'Write tests for code: edge cases, regressions, no mocks where they are not needed.')],
  ['refactor', T('Рефакторинг', 'Refactoring'), T('Менять устройство кода, не меняя поведения: шаг — проверка — шаг.', 'Change the structure of code without changing its behaviour: step, check, step.')],
  ['docs', T('Документация', 'Documentation'), T('Писать понятные доки: зачем, как пользоваться, примеры, подводные камни.', 'Write clear docs: why, how to use, examples, pitfalls.')],
  ['sql', T('SQL', 'SQL'), T('Запросы, индексы, планы выполнения; миграции без простоя.', 'Queries, indexes, query plans; migrations without downtime.')],
  ['translate', T('Перевод', 'Translation'), T('Переводить тексты интерфейса и доки, держа термины проекта.', 'Translate UI texts and docs, keeping the project terms.')],
  ['profiling', T('Профилирование', 'Profiling'), T('Найти, где уходит время: замер, гипотеза, правка, замер.', 'Find where time goes: measure, hypothesis, fix, measure.')],
  ['security', T('Безопасность', 'Security'), T('Искать уязвимости: ввод извне, права, секреты в логах.', 'Look for vulnerabilities: outside input, rights, secrets in logs.')],
  ['design-review', T('Ревью дизайна', 'Design review'), T('Смотреть макеты глазами пользователя: что непонятно, где лишний шаг.', 'Look at mock-ups through the user\'s eyes: what is unclear, where a step is extra.')],
];
const ROLES = [
  ['lead', T('Ведущий', 'Lead'), T('Разбивает задачу на части, раздаёт субагентам, собирает итог.', 'Splits a task, hands parts to subagents, assembles the result.')],
  ['coder', T('Программист', 'Coder'), T('Пишет и правит код, гоняет тесты, отчитывается диффом.', 'Writes and edits code, runs tests, reports with a diff.')],
  ['reviewer', T('Ревьюер', 'Reviewer'), T('Только читает и замечает; сам код не правит.', 'Only reads and remarks; does not edit code itself.')],
  ['researcher', T('Исследователь', 'Researcher'), T('Ищет и сверяет источники, пишет выжимки.', 'Searches and cross-checks sources, writes digests.')],
  ['writer', T('Писатель', 'Writer'), T('Тексты: доки, письма, описания; держит стиль проекта.', 'Texts: docs, letters, descriptions; keeps the project style.')],
  ['tester', T('Тестировщик', 'Tester'), T('Ломает: граничные случаи, нагрузка, странный ввод.', 'Breaks things: edge cases, load, weird input.')],
  ['analyst', T('Аналитик', 'Analyst'), T('Данные: запросы, таблицы, графики, выводы.', 'Data: queries, tables, charts, conclusions.')],
];
const DEFAULT_ROLE = 'coder';
// содержимое файлов значков модулей (.gui/palettes/skills.svg, .gui/palettes/roles.svg) — как их прочёл бы модуль gui
const svgFile = (text) => ({ mime: 'image/svg+xml', data: text });
const ICON = {
  skills: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M5 4h10l4 4v12H5z"/><path d="M15 4v4h4"/><path d="M8 12h8M8 15.5h8M8 9h4"/></svg>',
  roles: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="9" cy="8" r="3.2"/><path d="M3.5 19c.6-3.3 2.8-5 5.5-5s4.9 1.7 5.5 5"/><circle cx="17" cy="9" r="2.4"/><path d="M16 14.2c2.4-.2 4 1.3 4.5 3.8"/></svg>',
};
// .gui/palettes/<палитра>.toml модулей — разобранная шапка #@
const FILES = [
  { module: 'skills', palette: 'skills', title: T('Скиллы', 'Skills'), help: T('Скиллы', 'Skills'), icon: svgFile(ICON.skills), order: 10, color: '#3b82f6',
    hint: T('Перетащите скилл на агента — он ему научится. На «Приветствие» — новый агент с этим скиллом.',
      'Drag a skill onto an agent to teach it. Drop it on “Hello” to create a new agent with this skill.') },
  { module: 'roles', palette: 'roles', title: T('Роли', 'Roles'), help: T('Роли', 'Roles'), icon: svgFile(ICON.roles), order: 20, color: '#2f9e5a',
    hint: T('Перетащите роль на агента, чтобы назначить её. На «Приветствие» — новый агент в этой роли.',
      'Drag a role onto an agent to assign it. Drop it on “Hello” to create a new agent in this role.') },
];
const L = (ctx, v) => (v && typeof v === 'object' ? (ctx.language === 'en' ? v.en : v.ru) : v);
const titleOf = (list, id, ctx) => { const x = list.find((e) => e[0] === id); return x ? L(ctx, x[1]) : id; };

/* deps: { acts, gui: () => GUI-активность, inZone(a), callTool(name, args) → Promise<{ value, already, error }>,
   createAgent(role, task) → Promise<агент | null> } */
export function createMockPalettes(deps) {
  const { acts, gui, inZone } = deps;
  const ctxOf = (args) => ({ gui: gui() ? gui().id : null, user: null, session: args.session || null,
    language: args.language === 'en' ? 'en' : 'ru', frontend: args.frontend || null });
  const isGui = (a) => !!a && a === gui();
  const target = (a) => !!a && acts.has(a.id) && ((a.kind === 'agent' && inZone(a)) || isGui(a));
  const viaRoom = (a, local, cross) => (gui() && a.room === gui().room ? local : cross);

  // Публичные функции модулей-владельцев палитр
  const FN = {
    skills: {
      items: (ctx) => SKILLS.map(([id, title, text], k) => ({ id, title: L(ctx, title), text: L(ctx, text), color: SKILL_BLUES[k % SKILL_BLUES.length] })),
      targets: (item, cand) => cand.filter(target),
      // реплика «уже было» — словами модуля (фронтенд показывает её у курсора)
      already: (item, ctx) => L(ctx, T('Уже умею', 'I already know this')) + ': ' + titleOf(SKILLS, item, ctx),
      drop(item, a) {
        if (!SKILLS.some((s) => s[0] === item)) return { error: 'no_item' };
        if (isGui(a)) return { calls: [{ tool: 'create_agent', args: { role: DEFAULT_ROLE, task: '' } }, { tool: 'load_skill_for', args: { activity_id: '$1', skill: item } }] };
        return { calls: [{ tool: viaRoom(a, 'load_skill_for', 'load_skill_for_interroom'), args: { activity_id: a.id, skill: item } }] };
      },
    },
    roles: {
      items: (ctx) => ROLES.map(([id, title, text], k) => ({ id, title: L(ctx, title), text: L(ctx, text), color: ROLE_GREENS[k % ROLE_GREENS.length] })),
      targets: (item, cand) => cand.filter(target),
      already: (item, ctx) => L(ctx, T('Я уже такой', 'I already am')) + ': ' + titleOf(ROLES, item, ctx),
      drop(item, a) {
        if (!ROLES.some((r) => r[0] === item)) return { error: 'no_item' };
        if (isGui(a)) return { calls: [{ tool: 'create_agent', args: { role: item, task: '' } }] };
        return { calls: [{ tool: viaRoom(a, 'assign_role', 'assign_role_interroom'), args: { target_activity_id: a.id, role: item } }] };
      },
    },
  };
  const fileOf = (module, palette) => FILES.find((f) => f.module === module && f.palette === palette);
  const fnOf = (args) => (fileOf(args.module, args.palette) ? FN[args.module] : null);

  // Вызовы по очереди: "$1", "$2"… в аргументах — значение, которое вернул вызов с этим номером
  async function runCalls(calls) {
    const got = [];
    let last = null;
    for (const c of calls) {
      const args = {};
      for (const [k, v] of Object.entries(c.args || {})) args[k] = typeof v === 'string' && /^\$\d+$/.test(v) ? got[+v.slice(1) - 1] : v;
      last = await deps.callTool(c.tool, args);
      if (!last || last.error) return { status: STATUS.REFUSED, reason: (last && last.error) || 'failed' };
      got.push(last.value);
    }
    return last && last.already ? { status: STATUS.REFUSED, reason: 'already', text: last.text || null } : { status: STATUS.DONE, value: { result: last ? last.value : null } };
  }

  return {
    list() {
      return { status: STATUS.DONE, value: { palettes: FILES.map((f) => ({ module: f.module, palette: f.palette, title: f.title, help: f.help, hint: f.hint, icon: f.icon, order: f.order, color: f.color })) } };
    },
    items(args) {
      const fn = fnOf(args);
      if (!fn) return { status: STATUS.REFUSED, reason: 'no_palette' };
      return { status: STATUS.DONE, value: { items: fn.items(ctxOf(args)) } };
    },
    targets(args) {
      const fn = fnOf(args);
      if (!fn) return { status: STATUS.REFUSED, reason: 'no_palette' };
      const cand = (Array.isArray(args.candidates) ? args.candidates : []).map((id) => acts.get(id)).filter(Boolean);
      return { status: STATUS.DONE, value: { allow: fn.targets(String(args.item), cand).map((a) => a.id) } };
    },
    // команда-тул: итог — когда отработал последний вызов
    async drop(args) {
      const fn = fnOf(args);
      if (!fn) return { status: STATUS.REFUSED, reason: 'no_palette' };
      const a = acts.get(args.activity);
      if (!a) return { status: STATUS.REFUSED, reason: 'activity_gone' };
      // переспрос модуля «можно ли на эту» — тот же, что у фронтенда при отпускании
      if (!fn.targets(String(args.item), [a]).length) return { status: STATUS.REFUSED, reason: 'no_target' };
      const ctx = ctxOf(args), plan = fn.drop(String(args.item), a, ctx);
      if (!plan || plan.error) return { status: STATUS.REFUSED, reason: (plan && plan.error) || 'failed' };
      const r = await runCalls(plan.calls || []);
      if (r.reason === 'already' && fn.already) r.text = fn.already(String(args.item), ctx);
      return r;
    },
  };
}

// Тексты тулов бросков (макет модулей skills / roles): методичка и роль — сообщения в ленту цели
export function skillTexts(skill) {
  const s = SKILLS.find((x) => x[0] === skill);
  return s ? { title: s[1].ru, text: s[2].ru } : { title: skill, text: '' };
}
// названия ролей по языкам — как отдал бы бекенд командой role_titles (модуль ролей, roles_list)
export function roleTitles() {
  return Object.fromEntries(ROLES.map((r) => [r[0], r[1]]));
}
export function roleTexts(role) {
  const r = ROLES.find((x) => x[0] === role);
  return r ? { title: r[1].ru, text: r[2].ru } : { title: role, text: '' };
}
