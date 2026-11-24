// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Гонки «ответ команды ↔ кадры ↔ уведомления»: ответы приходят в порядке готовности, а не отправки; уведомление может
// обогнать кадр и наоборот. Всё решается по состоянию и номерам вопросов.
// Запуск: node tests/frontend/races.test.mjs
import { INTENT, NOTICE } from '../../modules/gui/frontend/src/stream/command/schema.js';
import { KIND } from '../../modules/gui/frontend/src/world/world.js';
import { createLinksState } from '../../modules/gui/frontend/src/links/links-state.js';
import { createMessageReach } from '../../modules/gui/frontend/src/links/message-reach.js';
import { createMenuCatalog } from '../../modules/gui/frontend/src/activity-menu/menu-catalog.js';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// Зеркало: два агента в слотах 0 и 1; watch / listen — ручные.
function fakeMirror() {
  const A = { present: [1, 1], kind: [KIND.AGENT, KIND.AGENT], id: ['ag_a', 'ag_b'], flags: [1, 1], emitter: [-1, -1] };
  const watchers = new Set(), listeners = new Set(), viewWatchers = new Set();
  let view = { phase: 'idle', intent: 0, shown: null, session: 'test' };
  return {
    A, byId: new Map([['ag_a', 0], ['ag_b', 1]]), alive: (a) => (A.flags[a] & 1) === 1,
    worldView: { get state() { return view; }, watch(fn) { viewWatchers.add(fn); return () => viewWatchers.delete(fn); } },
    watch(fn) { watchers.add(fn); return () => watchers.delete(fn); },
    listen(kind, fn) { if (kind === 'notice') listeners.add(fn); return () => listeners.delete(fn); },
    change(ch) { for (const fn of [...watchers]) fn({ world: false, created: [], gone: [], died: [], ...ch }); },
    notice(kind, value) { for (const fn of [...listeners]) fn({ kind, value }); },
    show(phase, shown = null, intent = shown?.intent ?? view.intent) {
      view = { ...view, phase, shown, intent };
      for (const fn of [...viewWatchers]) fn(view);
    },
  };
}
// Команды: каждый вопрос ждёт, пока тест не ответит на него сам (по номеру, в любом порядке).
function fakeCommands() {
  const asked = [];
  return {
    asked,
    send(intent, args) { return new Promise((resolve) => asked.push({ intent, args, resolve })); },
    answer(i, value) { asked[i].resolve({ status: 'done', reason: null, text: null, value }); },
  };
}

// 1. Ожидания — уведомлением при подключении, РАНЬШЕ первого кадра; новый мир их не стирает.
{
  const m = fakeMirror(), c = fakeCommands();
  const links = createLinksState(m, c);
  m.notice(NOTICE.WAITS, { list: [{ tool: 'tool_x', from: 'ag_a', target: 'ag_b' }] });
  m.change({ world: true, created: [0, 1] });
  check(links.waits.has('tool_x'), 'ожидания пережили первый кадр нового мира');
  links.destroy();
}

// 2. Права: ответ старой пачки, пришедший после ответа новой, не затирает свежие права.
{
  const m = fakeMirror(), c = fakeCommands();
  const links = createLinksState(m, c);
  m.change({ created: [0] });
  await sleep(150);                                         // пачка 1
  m.notice(NOTICE.GRANTS_CHANGED, { activity: 'ag_a' });
  await sleep(150);                                         // пачка 2
  check(c.asked.length === 2, 'две пачки вопросов', c.asked.length);
  c.answer(1, { rights: { ag_a: { any: false, targets: ['ag_b'] } } });   // свежий — первым
  await sleep(0);
  c.answer(0, { rights: { ag_a: { any: true, targets: [] } } });         // устаревший — позже
  await sleep(0);
  const r = links.rights.get('ag_a');
  check(r && r.any === false && r.targets.has('ag_b'), 'права — из последнего вопроса, не из последнего ответа', JSON.stringify(r && { any: r.any }));
  links.destroy();
}

// Архив: живой ответ и уведомления не попадают в архивную модель. Новый P меняет позицию даже без рождения агента.
{
  const m = fakeMirror(), c = fakeCommands();
  const links = createLinksState(m, c);
  const pulses = [];
  links.onPulse((value) => pulses.push(value));
  m.change({ world: true, created: [0, 1] });
  await sleep(150);
  const first = { revision: 2, intent: 1 }, second = { revision: 3, intent: 2 };
  m.show('published', first);
  c.answer(0, { rights: { ag_a: { targets: ['ag_b'] } } });
  await sleep(0);
  check(c.asked.length === 1 && links.rights.size === 0, 'старый живой ответ отброшен, кадр пока не подтверждён');
  m.show('ready', first);
  m.show('ready', first);
  check(c.asked.length === 2 && c.asked[1].args.world_view_shown.revision === first.revision,
    'на подтверждённую позицию один архивный запрос, опрос готовности его не повторяет');
  check(!('activities' in c.asked[1].args), 'набор архивных активностей определяет сервер по позиции');
  m.show('loading', first, second.intent);
  c.answer(1, { rights: { ag_a: { targets: ['ag_b'] } } });
  await sleep(0);
  check(links.rights.size === 0, 'стрелки старой позиции отброшены сразу после нового намерения');
  m.show('published', second);
  m.show('ready', second);
  c.answer(2, { rights: { ag_b: { targets: ['ag_a'] } }, incomplete: true });
  await sleep(0);
  check(links.canWrite('ag_b', 'ag_a', true) && !links.canWrite('ag_a', 'ag_b', true),
    'связи пришли с новой позиции даже без смены набора нод');
  check(links.archiveStatus === 'partial', 'неполнота относится только к новой позиции');
  m.notice(NOTICE.GRANTS_CHANGED, { activity: 'ag_a' });
  m.notice(NOTICE.WAITS, { list: [{ tool: 'wait_x', from: 'ag_a', target: 'ag_b' }] });
  m.notice(NOTICE.PULSE, { from: 'ag_a', to: 'ag_b' });
  await sleep(150);
  check(c.asked.length === 3 && links.waits.size === 0 && !pulses.length, 'живые события изолированы в архиве');
  m.show('idle');
  check(links.archiveStatus === null, 'при возврате пометка о неполноте снята');
  m.change({ created: [0] });
  await sleep(150);
  check(c.asked.length === 3, 'возврат ждёт живого мира перед запросом прав');
  m.change({ world: true, created: [0, 1] });
  await sleep(150);
  check(c.asked.length === 4 && !c.asked[3].args.world_view_shown && links.waits.has('wait_x'),
    'после возврата запрошены живые права и показаны накопленные ожидания');
  links.destroy();
}

// 3. «Кому может писать» GUI: то же для перечня.
{
  const m = fakeMirror(), c = fakeCommands();
  const reach = createMessageReach(m, c);
  reach.of('ag_a');
  await sleep(200);
  m.notice(NOTICE.GRANTS_CHANGED, { activity: 'ag_a' });
  await sleep(200);
  check(c.asked.length === 2, 'два вопроса перечня', c.asked.length);
  c.answer(1, { targets: ['ag_b'] });
  await sleep(0);
  c.answer(0, { targets: [] });
  await sleep(0);
  check(JSON.stringify(reach.of('ag_a')) === '["ag_b"]', 'перечень — из последнего вопроса', JSON.stringify(reach.of('ag_a')));
  reach.destroy();
}

// 4. Каталог меню: «набор изменился», пока вопрос в пути, — ответ старого вопроса не применяется.
{
  const m = fakeMirror(), c = fakeCommands();
  const menu = createMenuCatalog(m, c);
  check(c.asked.length === 1 && c.asked[0].intent === INTENT.ACTIVITY_MENU_GROUPS, 'каталог меню спросил группы');
  m.notice(NOTICE.MENU_GROUPS_CHANGED, {});
  check(c.asked.length === 2, 'после «набор изменился» — новый вопрос, а не прежний', c.asked.length);
  const item = (id) => ({ module: 'mod', group: 'g', order: 1, items: [{ id, title: { ru: id, en: id }, for: ['agent'] }] });
  c.answer(1, { groups: [item('new')] });
  await sleep(0);
  c.answer(0, { groups: [item('old')] });
  await sleep(0);
  const rows = menu.forActivity('ag_a', 'agent', null);
  check(rows.length === 1 && rows[0].items[0].id === 'new', 'в каталоге — набор после изменения', JSON.stringify(rows));
}

console.log(failed ? `\nПРОВАЛЕНО: ${failed}` : '\nвсё прошло');
process.exit(failed ? 1 : 0);
