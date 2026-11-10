// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Настройки активности и цвет активности (src/views/color-pick.js): шапка шаблона,
// отбор вкладок, модель формы из шаблона и ответа модуля, макет бекенда, подбор цвета. Запуск: node tests/frontend/activity-settings.test.mjs
import { buildModel } from '../../modules/gui/frontend/src/files/settings/model.js';
import { pickTabs, maskMatch } from '../../modules/gui/frontend/src/activity-settings/catalog.js';
import { modelWithValues } from '../../modules/gui/frontend/src/activity-settings/values.js';
import { createMockActivitySettings } from '../../modules/gui/frontend/src/stream/mock/mock-activity-settings.js';
import { pickColor, readStored, hexToOklch, oklchToHex, screen, COLD, L_THEME, C_AGENT, C_TOOL, RAINBOW, AGENT_HUES, AGENT_EXCLUDED } from '../../modules/gui/frontend/src/views/color-pick.js';

let failed = 0;
const check = (c, what, d) => { if (!c) { failed++; console.log('FAIL', what, d ?? ''); } };

// --- шапка шаблона ---
const tpl = `#@ title = { ru = "Инференс", en = "Inference" }
#@ for = ["agent"]
#@ order = 20

#@ title = { ru = "Сэмплинг", en = "Sampling" }
[sampling]

#@ title = { ru = "Температура", en = "Temperature" }
#@ min = 0.0
#@ max = 2.0
temperature = 0.7

#@ values = ["main"]
provider = "main"

#@ type = "color"
color = "#808080"
`;
const m = buildModel(tpl);
check(m.ok && m.page.mk.order === 20 && m.page.mk.for[0] === 'agent' && m.page.title.ru === 'Инференс', 'шапка: for, order, title');

// --- отбор вкладок ---
check(maskMatch('write*', 'write_file') && maskMatch('write*', 'write') && !maskMatch('write*', 'rewrite') && maskMatch('a.b', 'a.b') && !maskMatch('a.b', 'axb'), 'маска имени тула');
const T = (module, tab, f, order, tools) => ({ module, tab, for: f, order, tools, model: { ok: true } });
const all = [T('hints', 'h', ['agent'], 50), T('gui', 'look', ['agent', 'tool'], 0), T('gui', 'info', ['tool'], 5), T('files', 'w', ['tool'], 20, ['write*']),
  T('bad', 'x', ['agent'], 1), T('inference', 'i', ['agent'], 20), T('a', 'same', ['agent'], 20)];
all[4].model = { ok: false };
const ag = pickTabs(all, 'agent', null).map((x) => x.module);
check(JSON.stringify(ag) === JSON.stringify(['gui', 'a', 'inference', 'hints']), 'агенту: по order, затем по модулю; битый шаблон — вон', ag);
check(pickTabs(all, 'tool', 'write_file').map((x) => x.tab).join() === 'look,info,w', 'тулу записи — своя вкладка');
check(pickTabs(all, 'tool', 'read').map((x) => x.tab).join() === 'look,info', 'тулу чтения — без неё');

// --- модель из шаблона и ответа ---
const mv = modelWithValues(tpl, {
  'sampling.temperature': { value: 1.25, source: 'own', base: 0.7 },
  'sampling.provider': { value: 'local', options: [{ value: 'main', label: 'main' }, { value: 'local', label: 'local · 127.0.0.1' }] },
  'sampling.color': { value: null },
}, (key) => (key === 'sampling.color' ? '#336699' : null));
check(mv.ok && mv.fields.get('sampling.temperature').value === 1.25, 'значение модуля вписано');
const pf = mv.fields.get('sampling.provider');
check(pf.value === 'local' && pf.type === 'enum' && pf.mk.values.join() === 'main,local' && pf.mk.labels.local.en === 'local · 127.0.0.1', 'варианты модуля вместо шаблона');
check(mv.fields.get('sampling.color').value === '#336699', 'null — подставлено fill (подобранный цвет)');
check(modelWithValues(tpl, {}).fields.get('sampling.temperature').value === 0.7, 'ответа нет — умолчание шаблона');

// --- макет бекенда ---
const acts = new Map();
const gui = { id: 'gui', kind: 'tool', toolName: 'launch_gui', meta: [], emitter: null, createdUs: 0 };
const ag1 = { id: 'agent_1', kind: 'agent', emitter: 'gui', meta: [], createdUs: 0 };
const far = { id: 'agent_far', kind: 'agent', emitter: null, meta: [], createdUs: 0 };
for (const a of [gui, ag1, far]) acts.set(a.id, a);
const metaLog = [];
const ms = createMockActivitySettings({ acts, gui: () => gui, inZone: (a) => a === gui || a.emitter === gui.id, nowUs: () => 5e6,
  setMeta: (a, area, name, owner, value) => { metaLog.push([a.id, area, name, owner, value]); a.meta = a.meta.filter((e) => e[1] !== name); if (value !== undefined) a.meta.push([area, name, owner, value]); } });
const tabs = ms.tabs().value.tabs;
check(tabs.length >= 6 && tabs.every((x) => buildModel(x.template).ok && buildModel(x.template).page.mk.order === x.order), 'шаблоны макета разбираются, шапка = поля');
const look = buildModel(tabs.find((x) => x.module === 'gui' && x.tab === 'look').template);
check(look.fields.get('color').mk.node_highlight === false && look.fields.get('link_to_emitter').mk.node_highlight === undefined, 'цвет: node_highlight = false, у линии — нет');
let g = ms.get({ activity: 'agent_1', module: 'inference', tab: 'inference' });
check(g.status === 'done' && g.value.settings['model.target_model'].readonly && g.value.settings['sampling.temperature'].source === 'base', 'get: модель — только чтение, сэмплинг — общий');
let s = ms.set({ activity: 'agent_1', module: 'inference', tab: 'inference', changes: { 'sampling.temperature': 1.1, 'sampling.max_tokens_per_answer': 0 }, reset: [] });
check(s.value.result['sampling.temperature'] === null && typeof s.value.result['sampling.max_tokens_per_answer'] === 'string', 'set: принято / ошибка ключа текстом');
g = ms.get({ activity: 'agent_1', module: 'inference', tab: 'inference' });
check(g.value.settings['sampling.temperature'].value === 1.1 && g.value.settings['sampling.temperature'].source === 'own', 'своё у активности');
ms.set({ activity: 'agent_1', module: 'inference', tab: 'inference', changes: {}, reset: ['sampling.temperature'] });
g = ms.get({ activity: 'agent_1', module: 'inference', tab: 'inference' });
check(g.value.settings['sampling.temperature'].source === 'base', 'reset — снова общее');
ms.set({ activity: 'agent_1', module: 'gui', tab: 'look', changes: { color: '#2e86c1' }, reset: [] });
check(JSON.stringify(metaLog.at(-1)) === JSON.stringify(['agent_1', 'semilocal', 'gui.color', 'gui', '#2E86C1']), 'цвет — мета полулокальная, владелец gui', metaLog.at(-1));
check(ms.get({ activity: 'agent_1', module: 'gui', tab: 'look' }).value.settings.color.value === '#2E86C1', 'цвет читается из меты');
// отрыв от родителя (патч 32): мета gui.detached; линия по умолчанию «только если присоединена» — сама настройка не меняется
let lk = ms.get({ activity: 'agent_1', module: 'gui', tab: 'look' }).value.settings;
check(lk.link_to_emitter.value === 'attached' && lk.link_to_emitter.source === 'base', 'линия по умолчанию — только если присоединена');
ms.set({ activity: 'agent_1', module: 'gui', tab: 'look', changes: { detached: true }, reset: [] });
lk = ms.get({ activity: 'agent_1', module: 'gui', tab: 'look' }).value.settings;
check(lk.detached.value === true && lk.link_to_emitter.value === 'attached', 'отрыв: оторвана, настройка линии та же', JSON.stringify(lk));
ms.set({ activity: 'agent_1', module: 'gui', tab: 'look', changes: { detached: false }, reset: [] });
lk = ms.get({ activity: 'agent_1', module: 'gui', tab: 'look' }).value.settings;
check(lk.detached.value === false && !ag1.meta.some((e) => e[1] === 'gui.detached'), 'вернуть в укладку — меты нет');
check(ms.set({ activity: 'agent_1', module: 'gui', tab: 'look', changes: { link_to_emitter: 'nope' }, reset: [] }).value.result.link_to_emitter !== null, 'неизвестный режим линии — ошибка');
check(ms.get({ activity: 'agent_far', module: 'gui', tab: 'look' }).reason === 'out_of_zone', 'вне зоны — отказ');
check(ms.get({ activity: 'agent_1', module: 'skills', tab: 'skills' }).reason === 'no_function', 'нет функций — отказ');

// --- цвет ---
const inRange = (h, [a, b]) => h >= a - 1e-9 && h <= b + 1e-9;
const o = hexToOklch('#2E86C1');
check(o && Math.abs(oklchToHex(o.l, o.c, o.h).toLowerCase() === '#2e86c1' ? 0 : 1) === 0, 'hex → OKLCH → hex', oklchToHex(o.l, o.c, o.h));
// агенты — весь круг, тулы — холодный ряд и бледнее (владелец, 10.11.2026)
let okCold = true, okPale = true;
const hues = new Set(), hueList = [];
for (let i = 0; i < 200; i++) {
  const ag = pickColor('agent_' + i, 'agent', null, [...hueList]);
  hueList.push(ag.h);
  const tl = pickColor('tool_' + i, 'tool', { h: 50, nature: 'agent' }, []);
  hues.add(Math.floor(ag.h / 45));
  if (!inRange(tl.h, COLD)) okCold = false;
  if (!(tl.c < ag.c && Math.abs(ag.c - C_AGENT) <= 0.011 && Math.abs(tl.c - C_TOOL) <= 0.011)) okPale = false;
}
const outside = hueList.every((h) => !(h > AGENT_EXCLUDED[0] && h < AGENT_EXCLUDED[1]));
check(hues.size >= 5 && outside && okCold && okPale, 'агентам — круг без циана и синего, тулам — холодные и бледнее', [...hues].join());
// края исключённой дуги — замер RGB(0, 255, 128) и RGB(128, 0, 255) (владелец, 10.11.2026)
check(Math.abs(hexToOklch('#00ff80').h - AGENT_EXCLUDED[0]) < 0.1 && Math.abs(hexToOklch('#8000ff').h - AGENT_EXCLUDED[1]) < 0.1,
      'исключённая дуга агентов — от RGB(0,255,128) до RGB(128,0,255)');
// тул от агента: оттенок предка, сдвинутый в ближайшую точку холодного ряда
const toolOfRed = pickColor('tool_r', 'tool', { h: 20, nature: 'agent' }, []), toolOfBlue = pickColor('tool_b', 'tool', { h: 250, nature: 'agent' }, []);
check(Math.abs(toolOfRed.h - COLD[1]) <= 9 && Math.abs(toolOfBlue.h - 250) <= 9, 'тул — оттенок предка в холодном ряду', JSON.stringify([toolOfRed.h, toolOfBlue.h]));
const circ = (x, y) => { const d = Math.abs(x - y) % 360; return Math.min(d, 360 - d); };
// братья-агенты — по ряду: семь цветов радуги, затем середины (владелец, 10.11.2026)
const tops = [];
for (let i = 0; i < 9; i++) tops.push(pickColor('agent_t' + i, 'agent', null, tops.map((x) => x.h)));
check(tops.every((x, i) => Math.abs(x.h - AGENT_HUES[i]) < 1e-9) && AGENT_HUES.slice(0, 5).join() === '25,55,100,145,305',
      'верхние агенты — по ряду радуги без циана и синего, потом середины', JSON.stringify(tops.map((x) => Math.round(x.h))));
// дети агента — тот же ряд, повёрнутый к родителю: первый в его тонах, дальше разные
const parent = { h: 40, nature: 'agent' };
const kids = [];
for (let i = 0; i < 5; i++) kids.push(pickColor('agent_k' + i, 'agent', parent, kids.map((x) => x.h)));
let minGap = 360;
for (let i = 0; i < kids.length; i++) for (let j = i + 1; j < kids.length; j++) minGap = Math.min(minGap, circ(kids[i].h, kids[j].h));
check(circ(kids[0].h, 40) <= 20 && minGap >= 15, 'дети — от цвета предка и заметно разные', JSON.stringify(kids.map((x) => Math.round(x.h))));
check(pickColor('x', 'agent', parent, []).h === pickColor('x', 'agent', parent, []).h, 'подбор детерминирован');
check(readStored([['semilocal', 'gui.color', 'gui', '#ff0000']]).raw === '#FF0000' && readStored([['semilocal', 'gui.color', 'other', '#ff0000']]) === null && readStored([['global', 'gui.color', 'gui', 120]]).h === 120, 'мета: hex, чужой владелец, число-оттенок');
const dk = hexToOklch(screen({ h: 30, c: 0.1 }, L_THEME.dark)), lt = hexToOklch(screen({ h: 30, c: 0.1 }, L_THEME.light));
const vivid = hexToOklch(screen({ h: 130, c: 0.25 }, L_THEME.light));
check(Math.abs(dk.l - L_THEME.dark) < 0.02 && Math.abs(lt.l - L_THEME.light) < 0.02 && Math.abs(dk.c - 0.1) < 0.005
      && Math.abs(dk.h - 30) < 3 && vivid.c > 0.14, 'на экран: светлота темы, насыщенность и оттенок как есть');
console.log(failed ? `activity-settings: ${failed} FAIL` : 'activity-settings: ok');
process.exit(failed ? 1 : 0);
