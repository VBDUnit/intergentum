// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Палитры модулей: макет модуля gui — список, элементы, цели из кандидатов,
// бросок — вызовы тулов лентой GUI, идемпотентность («уже» → refused already), скилл на GUI — два вызова.
import { createMockSource } from '../../modules/gui/frontend/src/stream/mock/mock-source.js';
import { mockCommands } from './mock-commands.mjs';
import { INTENT } from '../../modules/gui/frontend/src/stream/command/schema.js';

let failed = 0;
const check = (c, what, d) => { if (!c) { failed++; console.log('FAIL', what, d ?? ''); } else console.log('ok  ', what); };
const src = createMockSource({ scenario: 'calm', seed: 7, manual: true });
const mc = mockCommands(src);
await src.start(() => {}, mc.onNotice);
const W = () => [...src.debugWorld().values()];
const gui = W().find((a) => a.kind === 'tool' && a.toolName === 'launch_gui');
const agents = W().filter((a) => a.kind === 'agent');
const tools = W().filter((a) => a.kind === 'tool' && a !== gui);

const list = await mc.cmd(INTENT.PALETTE_LIST, {});
const pals = list.value && list.value.palettes || [];
check(list.status === 'done' && pals.some((p) => p.module === 'skills') && pals.some((p) => p.module === 'roles'), 'palette_list: скиллы и роли', JSON.stringify(pals.map((p) => p.palette)));
check(pals.every((p) => p.title && p.title.ru && p.icon && typeof p.order === 'number'), 'у кнопки — название, значок, порядок');
check(pals.every((p) => p.hint && p.hint.ru && p.hint.en && /^#[0-9a-f]{6}$/i.test(p.color)), 'у палитры — инструкция ru / en и цвет по умолчанию');

const items = await mc.cmd(INTENT.PALETTE_ITEMS, { module: 'skills', palette: 'skills', language: 'en' });
const it0 = items.value.items[0];
check(items.value.items.every((x) => /^#[0-9a-f]{6}$/i.test(x.color)), 'у элементов — свои цвета');
check(items.status === 'done' && items.value.items.length >= 8 && it0.id && /[a-z]/i.test(it0.title), 'palette_items: элементы на языке запроса', JSON.stringify(it0));
const bad = await mc.cmd(INTENT.PALETTE_ITEMS, { module: 'skills', palette: 'nope' });
check(bad.status === 'refused' && bad.reason === 'no_palette', 'нет палитры — no_palette');

const cand = [gui.id, ...agents.slice(0, 5).map((a) => a.id), ...tools.slice(0, 3).map((a) => a.id), 'agent_nobody'];
const tg = await mc.cmd(INTENT.PALETTE_TARGETS, { module: 'skills', palette: 'skills', item: it0.id, candidates: cand });
const allow = tg.value.allow;
check(allow.includes(gui.id) && allow.every((id) => cand.includes(id)) && !tools.slice(0, 3).some((t) => allow.includes(t.id)), 'цели — только из кандидатов: агенты зоны и GUI, тулы — нет', JSON.stringify(allow));

const ag = W().find((a) => a.kind === 'agent' && allow.includes(a.id));
const n0 = ag.feed.length;
const d1 = await mc.cmd(INTENT.PALETTE_DROP, { module: 'skills', palette: 'skills', item: it0.id, activity: ag.id, language: 'ru' });
check(d1.status === 'done', 'скилл на агента — done', JSON.stringify(d1));
check(ag.feed.slice(n0).some((m) => m.meta && m.meta.some((e) => e[1] === 'skill_name' && e[3] === it0.id)), 'в ленте агента — методичка с меткой skill_name');
const st = W().find((a) => a.kind === 'tool' && a.emitter === gui.id && /^load_skill_for/.test(a.toolName));
check(!!st && /activity_id: /.test(st.feed[0].chunks[0].text), 'вызов — тул у GUI, первое сообщение — аргументы');
const d2 = await mc.cmd(INTENT.PALETTE_DROP, { module: 'skills', palette: 'skills', item: it0.id, activity: ag.id, language: 'ru' });
check(d2.status === 'refused' && d2.reason === 'already', 'повтор — «уже умею» (already)', JSON.stringify(d2));

const r1 = await mc.cmd(INTENT.PALETTE_DROP, { module: 'roles', palette: 'roles', item: 'reviewer', activity: ag.id });
const r2 = await mc.cmd(INTENT.PALETTE_DROP, { module: 'roles', palette: 'roles', item: 'reviewer', activity: ag.id });
const r3 = await mc.cmd(INTENT.PALETTE_DROP, { module: 'roles', palette: 'roles', item: 'tester', activity: ag.id });
check(r1.status === 'done' && r2.reason === 'already' && r3.status === 'done', 'роль: назначена, та же — already, другая — замена');
const roleMsgs = ag.feed.filter((m) => m.meta && m.meta.some((e) => e[1] === 'role'));
check(roleMsgs.length === 3 && roleMsgs.every((m) => m.meta.some((e) => e[1] === 'role' && e[3] === 'tester')) && ag.role === 'tester',
  'сообщения роли — только новой (проза, право и запрет), прежние убраны');

// мир макета живёт между командами (агенты рождаются и уходят): считать нельзя — новый агент тот, кого до броска не было
const before = new Set(W().filter((a) => a.kind === 'agent').map((a) => a.id));
const g1 = await mc.cmd(INTENT.PALETTE_DROP, { module: 'skills', palette: 'skills', item: 'tests', activity: gui.id });
const born = src.debugWorld().get(g1.value && g1.value.result);
check(g1.status === 'done' && born && born.kind === 'agent' && born.skills && born.skills.has('tests'), 'скилл на GUI — новый агент со скиллом (create_agent, затем load_skill_for по id)', JSON.stringify(g1));
check(!!born && !before.has(born.id), 'агент родился');
const tool0 = tools.find((t) => src.debugWorld().has(t.id));
if (tool0) { const x = await mc.cmd(INTENT.PALETTE_DROP, { module: 'skills', palette: 'skills', item: 'sql', activity: tool0.id }); check(x.status === 'refused' && x.reason === 'no_target', 'на тул — no_target'); }
src.stop();
if (failed) { console.log('\nПРОВАЛЕНО: ' + failed); process.exit(1); }
