// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// «Написать всем» и пустой «Создать агента»: макет рендера ядра (варианты, iif по языку ядра),
// макет бекенда message_reach / message_all. Запуск: node tests/frontend/write-all.test.mjs
import { encodeCommand, decodeReply } from '../../modules/gui/frontend/src/stream/command/codec.js';
import { INTENT } from '../../modules/gui/frontend/src/stream/command/schema.js';
import { createMockSource } from '../../modules/gui/frontend/src/stream/mock/mock-source.js';
import { mockRender, MockRenderError } from '../../modules/gui/frontend/src/stream/mock/mock-render.js';
import { createWorld, takeChanges, chunkText } from '../../modules/gui/frontend/src/world/world.js';
import { applyFrameBytes } from '../../modules/gui/frontend/src/world/apply.js';
import { mockCommands } from './mock-commands.mjs';

let failed = 0;
const check = (c, what, d) => { if (!c) { failed++; console.log('FAIL', what, d ?? ''); } };

// --- макет рендера ---
const TPL = '{{#iif global.kernel_language\nassert = "str.value_in"\nvalues = ["ru"]\n}}{Привет!|Ку!|Как дела?}{{else}}{Hi!|Hey!|How are you?}{{/iif}}';
const seen = { ru: new Set(), en: new Set() };
for (let k = 0; k < 60; k++) { seen.ru.add(mockRender(TPL, { kernel_language: 'ru' })); seen.en.add(mockRender(TPL, { kernel_language: 'en' })); }
check([...seen.ru].sort().join() === ['Привет!', 'Ку!', 'Как дела?'].sort().join(), 'ru — все три варианта', [...seen.ru]);
check([...seen.en].every((x) => ['Hi!', 'Hey!', 'How are you?'].includes(x)) && seen.en.size === 3, 'en — свои варианты', [...seen.en]);
check(mockRender('{a} и {"x": 1}', {}) === '{a} и {"x": 1}', 'группа без | — текст');
check(mockRender('{3::a|0::b}', {}, () => 0.99) === 'a', 'вес 0 не выбирается');
check(mockRender('{x|{y|z}}', {}, () => 0.9) === 'z', 'вложенность');
check(mockRender('язык {{global.kernel_language}}', { kernel_language: 'en' }) === 'язык en', 'подстановка global');
let bad = null; try { mockRender('{{#iif global.k\nassert = "str.value_in"\nvalues = ["ru"]\n}}x', {}); } catch (e) { bad = e; }
check(bad instanceof MockRenderError, 'незакрытый iif — ошибка');

// --- макет бекенда ---
const frames = [];
const src = createMockSource({ scenario: 'calm', seed: 3, manual: true });
const mc = mockCommands(src);
await src.start((u8) => frames.push(u8), mc.onNotice);
const w = createWorld();
const pump = async () => { if (!frames.length) src.pump(); for (const u8 of frames.splice(0)) await applyFrameBytes(w, u8); return takeChanges(w); };
await pump();
let rid = 100;
const cmd = (intent, args) => mc.cmd(intent, args);
const gui = [...src.debugWorld().values()].find((a) => a.kind === 'tool' && a.toolName === 'launch_gui');
const agents = () => [...src.debugWorld().values()].filter((a) => a.kind === 'agent').map((a) => a.id);

const r1 = await cmd(INTENT.MESSAGE_REACH, { from: gui.id });
check(r1.status === 'done' && Array.isArray(r1.value.targets), 'message_reach — перечень', JSON.stringify(r1));
const all = new Set(agents());
check(r1.value.targets.length > 0 && r1.value.targets.every((id) => all.has(id)), 'в перечне — только агенты');
check((await cmd(INTENT.MESSAGE_REACH, { from: 'nobody' })).reason === 'activity_gone', 'нет активности — отказ');

const to = r1.value.targets.slice(0, 3);
const before = to.map((id) => w.A.feed[w.byId.get(id)].length);
const r2 = await cmd(INTENT.MESSAGE_ALL, { targets: [...to, 'agent_nobody'], chunks: [{ kind: 'text', text: 'всем привет' }] });
check(r2.status === 'done' && r2.value.sent.join() === to.join() && r2.value.refused.agent_nobody === 'activity_gone', 'message_all — ушло и отказ', JSON.stringify(r2));
await pump(); await pump();
const got = to.map((id, k) => { const f = w.A.feed[w.byId.get(id)]; return f.slice(before[k]).some((m) => w.M.author[m] === gui.id && w.M.chunks[m].map((c) => chunkText(w, c)).join('') === 'всем привет'); });
check(got.every(Boolean), 'каждый получил сообщение от GUI', got);
check((await cmd(INTENT.MESSAGE_ALL, { targets: to, chunks: [] })).reason === 'empty_message', 'пустое — отказ');
src.stop();

// --- пустой старт: приветствие и порог ---
{
  const frames = [];
  const src = createMockSource({ scenario: 'empty', seed: 5, manual: true, overrides: { noProvider: false } })   // провайдер выбран;
  const mc = mockCommands(src);
  await src.start((u8) => frames.push(u8), mc.onNotice);
  const w = createWorld();
  const pump = async () => { if (!frames.length) src.pump(); for (const u8 of frames.splice(0)) await applyFrameBytes(w, u8); return takeChanges(w); };
  await pump();
  let rid = 500;
  const cmd = (intent, args) => mc.cmd(intent, args);
  const greets = new Set(['Привет!', 'Ку!', 'Как дела?', 'Hi!', 'Hey!', 'How are you?']);
  const made = [];
  for (let k = 0; k < 4; k++) {
    const r = await cmd(INTENT.CREATE_AGENT, { task: '' });
    check(r.status === 'done', `пустой старт ${k + 1} — принят`, JSON.stringify(r));
    made.push(r.value && r.value.activity);
    await pump();
  }
  const first = w.A.feed[w.byId.get(made[0])][0];
  check(greets.has(w.M.chunks[first].map((c) => chunkText(w, c)).join('')), 'первое сообщение — приветствие');
  const fifth = await cmd(INTENT.CREATE_AGENT, { task: '' });
  check(fifth.status === 'refused' && fifth.reason === 'task_required', 'агентов больше порога — нужна задача', JSON.stringify(fifth));
  const withTask = await cmd(INTENT.CREATE_AGENT, { task: 'посчитай' });
  check(withTask.status === 'done', 'с задачей — можно');
  src.stop();
}

if (failed) { console.log(failed, 'FAILED'); process.exit(1); }
console.log('write-all: ok');
