// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Пункты меню активности от модулей: отбор по for / tools, строки меню по ответу модуля,
// макет модуля gui (состояние уведомлениями, два вида щелчка, смена дерева). Запуск: node tests/frontend/activity-menu.test.mjs
import { pickItems, itemIds, menuRows } from '../../modules/gui/frontend/src/activity-menu/menu-catalog.js';
import { createMockActivityMenu } from '../../modules/gui/frontend/src/stream/mock/mock-activity-menu.js';
import { NOTICE } from '../../modules/gui/frontend/src/stream/command/schema.js';

let failed = 0;
const check = (c, what, d) => { if (!c) { failed++; console.log('FAIL', what, d ?? ''); } };
const T = (ru, en) => ({ ru, en });

// --- отбор ---
const items = [
  { id: 'a', title: T('А', 'A'), for: ['agent'] },
  { kind: 'divider' },
  { id: 'w', title: T('Запись', 'Write'), for: ['tool'], tools: ['write*'] },
  { id: 'sub', title: T('Подменю', 'Sub'), for: ['agent', 'tool'], items: [
    { id: 's1', title: T('Один', 'One') },
    { id: 's2', title: T('Два', 'Two'), for: ['tool'] },
  ] },
];
const ag = pickItems(items, 'agent', null);
check(itemIds(ag).join() === 'a,sub,s1', 'агент: a и s1 (s2 — тулам); подменю — тоже пункт модуля', itemIds(ag).join());
const wr = pickItems(items, 'tool', 'write_file');
check(itemIds(wr).join() === 'w,sub,s1,s2', 'тул записи', itemIds(wr).join());
const rd = pickItems(items, 'tool', 'read_file');
check(itemIds(rd).join() === 'sub,s1,s2' && rd[0].kind !== 'divider', 'тул чтения: без w и без разделителя в начале', JSON.stringify(rd));
check(pickItems([{ id: 'x', for: ['tool'], items: [{ id: 'y' }] }], 'agent', null).length === 0, 'пустое подменю не показывается');

// --- строки ---
let rows = menuRows('m', ag, null, 'ru');
const leaves = (rs) => rs.flatMap((r) => r.items ? leaves(r.items) : [r]);
check(leaves(rows).every((r) => r.kind || r.disabled), 'до ответа — всё выключено');
check(rows.find((r) => r.id === 'm/sub' && r.items && !r.disabled), 'ветка до ответа раскрывается');
check(rows.find((r) => r.id === 'm/a')?.label === 'А', 'подпись по языку');
rows = menuRows('m', ag, { items: { a: { enabled: false, note: 'нельзя' } } }, 'ru');
check(rows.find((r) => r.id === 'm/a').note === 'нельзя' && rows.find((r) => r.id === 'm/a').disabled, 'подсказка выключенного');
const s1 = leaves(rows).find((r) => r.id === 'm/s1');
check(s1 && !s1.disabled, 'пункт без ответа — включён');
check(rows.some((r) => r.id === 'm/sub' && r.label === 'Подменю' && r.items.length === 1), 'подменю — ветка');
check(menuRows('m', ag, { items: { sub: { enabled: false, note: 'нет' } } }, 'ru').find((r) => r.id === 'm/sub').disabled, 'ветку модуль может выключить');
rows = menuRows('m', ag, { items: { a: { visible: false } } }, 'en');
check(!rows.find((r) => r.id === 'm/a') && rows[0].kind !== 'divider', 'скрытый пункт, разделитель в начале убран', JSON.stringify(rows));
rows = menuRows('m', ag, { error: 'no_function' }, 'ru', 'у модуля нет функции');
check(rows.find((r) => r.id === 'm/a').note === 'у модуля нет функции' && rows.find((r) => r.id === 'm/a').disabled, 'нет функции');

// --- макет модуля gui ---
const acts = new Map();
const gui = { id: 'gui', kind: 'tool' };
const ag1 = { id: 'ag1', kind: 'agent', emitter: 'gui' };
const out = { id: 'x', kind: 'agent' };
for (const a of [gui, ag1, out]) acts.set(a.id, a);
const notices = [], notes = [], timers = [];
let len = 3, toolCalls = 0, rights = null, onEnd = null, asked = null, lastTool = null;
const mm = createMockActivityMenu({ acts, gui: () => gui, inZone: (a) => a === gui || a.emitter === gui.id,
  notice: (kind, value) => notices.push({ kind, value }), later: (ms, fn) => timers.push(fn),
  notify: (lvl, code) => notes.push(code), feedLen: () => len, blockRights: (a, on) => { rights = on; },
  askFinish: (a, text) => { asked = { id: a.id, text }; },
  callTool: (name, args, done) => { toolCalls++; lastTool = { name, args }; onEnd = done; } });
const flush = () => { while (timers.length) timers.shift()(); };
const g = mm.groups().value.groups;
check(g.some((x) => x.module === 'compress'), 'группы: compress');
check(mm.state({ activity: 'x', modules: [] }).reason === 'out_of_zone', 'вне зоны');
const ask = (mods) => { notices.length = 0; mm.state({ activity: 'ag1', language: 'ru', modules: mods.map((m) => ({ module: m, items: [] })) }); flush();
  return Object.fromEntries(notices.map((n) => [n.value.module, n.value])); };
let st = ask(['compress', 'roles', 'archives']);
check(notices.every((n) => n.kind === NOTICE.MENU_STATE), 'уведомления menu_state');
check(st.compress.items.compress.enabled === false && /короткая/.test(st.compress.items.compress.note), 'короткая лента — выключен');
check(st.archives.error === 'no_function', 'archives без функции');
len = 10;
st = ask(['compress']);
check(st.compress.items.compress.enabled === true, 'длинная лента — включён');
check(mm.click({ activity: 'ag1', module: 'compress', item: 'compress', language: 'ru' }).value.error === null && toolCalls === 1, 'пункт-тул: вызов тула');
check(ask(['compress']).compress.items.compress.enabled === false, 'пока сжимается — выключен');
check(mm.click({ activity: 'ag1', module: 'compress', item: 'compress' }).value.error && notes.includes('gui.menu_click_failed'), 'повтор — ошибка и оповещение');
onEnd();
check(ask(['compress']).compress.items.compress.enabled === true, 'сжатие кончилось — включён');
mm.click({ activity: 'ag1', module: 'roles', item: 'block' });
check(rights === true, 'функция модуля: блокировка');
st = ask(['roles']);
check(Array.isArray(st.roles.tree) && st.roles.tree[0].id === 'unblock', 'новое дерево: снять блокировку');
mm.click({ activity: 'ag1', module: 'roles', item: 'unblock' });
check(rights === false, 'пункт из дерева модуля нажимается');
check(ask(['roles']).roles.items.block.enabled, 'дерево вернулось');
check(mm.click({ activity: 'ag1', module: 'archives', item: 'archive' }).reason === 'no_function', 'щелчок без функции — отказ');

// --- модуль gui сам себе: завершить активность ---
{
  const fin = mm.groups().value.groups.find((x) => x.module === 'gui');
  check(fin && itemIds(pickItems(fin.items, 'agent', null)).join() === 'ask_finish,stop', 'агенту: попросить и немедленно', fin && itemIds(pickItems(fin.items, 'agent', null)).join());
  check(fin && itemIds(pickItems(fin.items, 'tool', 'read_file')).join() === 'stop', 'тулу: только немедленно');
  const t1 = { id: 't1', kind: 'tool', emitter: 'gui', toolName: 'read_file' };   // в зоне GUI
  acts.set('t1', t1);
  notices.length = 0;
  for (const id of ['ag1', 't1', 'gui']) mm.state({ activity: id, modules: [{ module: 'gui', items: fin.items }] });
  flush();
  const st = (id) => notices.find((n) => n.value.activity === id && n.value.module === 'gui').value.items;
  check(st('ag1').ask_finish.visible && st('ag1').stop.visible, 'агент: оба видны');
  check(!st('t1').ask_finish.visible && st('t1').stop.visible, 'тул: только немедленно');
  check(!st('gui').ask_finish.visible && !st('gui').stop.visible, 'саму GUI не завершают');
  mm.click({ activity: 'ag1', module: 'gui', item: 'ask_finish' });
  check(asked && asked.id === 'ag1' && asked.text, 'просьба — сообщением агенту');
  mm.click({ activity: 't1', module: 'gui', item: 'stop' });
  check(lastTool && lastTool.name === 'stop_activity' && lastTool.args.activity === 't1', 'немедленно — тул stop_activity лентой GUI');
}

if (failed) { console.log(failed, 'FAILED'); process.exit(1); }
console.log('activity-menu: ok');
