// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Текст файлов для редактора в макете: fs_read_text / fs_write_text через канал команд,
// expect («пиши, только если файл ещё такой»), отказы, кодировка у файла, правка снаружи. Запуск: node tests/frontend/editfs.test.mjs
import { encodeCommand, decodeReply } from '../../modules/gui/frontend/src/stream/command/codec.js';
import { INTENT } from '../../modules/gui/frontend/src/stream/command/schema.js';
import { createMockSource } from '../../modules/gui/frontend/src/stream/mock/mock-source.js';
import { mockCommands } from './mock-commands.mjs';

let failed = 0;
const check = (c, what, d) => { if (!c) { failed++; console.log('FAIL', what, d ?? ''); } else console.log('ok  ', what); };
const src = createMockSource({ scenario: 'calm', seed: 21, manual: true });
const mc = mockCommands(src);
await src.start(() => {}, mc.onNotice);
let rid = 1;
const send = (intent, args) => mc.cmd(intent, args);
const fsMap = src.debugFs().debugById();
// файл по имени: в корне рабочей папки или в её папке dir (не из node_modules и т. п.)
const byName = (name, dir = null) => [...fsMap.values()].find((n) => {
  const p = fsMap.get(n.parent);
  return n.name === name && p && (dir ? p.name === dir && fsMap.get(p.parent).kind === 'w' : p.kind === 'w');
});

const readme = byName('README.md');
const r = await send(INTENT.FS_READ_TEXT, { id: readme.id, limit: 10 * 1024 * 1024 });
check(r.status === 'done' && r.value.text.startsWith('# intergentum-demo') && r.value.encoding === 'utf-8' && r.value.newline === '\n', 'README читается текстом, utf-8, \\n');
check(typeof r.value.expect === 'string' && r.value.truncated === false, 'есть expect, не обрезан');

const w1 = await send(INTENT.FS_WRITE_TEXT, { id: readme.id, text: r.value.text + '\nновая строка\n', expect: r.value.expect });
check(w1.status === 'done' && w1.value.expect !== r.value.expect, 'запись с верным expect — принята, новый expect');
// запись видна в мире как тул write_file у GUI (итог тула приходит после кадра с ним)
check([...src.debugWorld().values()].some((a) => a.toolName === 'write_file'), 'запись — тул write_file у GUI');
const r2 = await send(INTENT.FS_READ_TEXT, { id: readme.id });
check(r2.value.text.endsWith('новая строка\n'), 'прочитано записанное');

const stale = await send(INTENT.FS_WRITE_TEXT, { id: readme.id, text: 'затёр', expect: r.value.expect });
check(stale.status === 'refused' && stale.reason === 'changed' && stale.value && stale.value.expect === w1.value.expect, 'старый expect — отказ changed, в ответе текущий');
const r3 = await send(INTENT.FS_READ_TEXT, { id: readme.id });
check(r3.value.text === r2.value.text, 'после отказа файл не тронут');

src.debug('fs_touch', { id: readme.id });
const r4 = await send(INTENT.FS_READ_TEXT, { id: readme.id });
check(r4.value.expect !== r3.value.expect && r4.value.text.includes('дописал агент'), 'правка снаружи меняет текст и expect');

const lic = byName('LICENSE');
const rl = await send(INTENT.FS_READ_TEXT, { id: lic.id });
const wl = await send(INTENT.FS_WRITE_TEXT, { id: lic.id, text: 'x', expect: rl.value.expect });
check(wl.status === 'refused' && wl.reason === 'no_right', 'файл только для чтения — no_right');

const cp = byName('notes-cp1251.txt');
const rc = await send(INTENT.FS_READ_TEXT, { id: cp.id });
check(rc.value.encoding === 'windows-1251' && rc.value.newline === '\r\n', 'cp1251 и \\r\\n — сведения файла');

const huge = byName('agents-full.log', 'logs');
const t0 = performance.now();
const rh = await send(INTENT.FS_READ_TEXT, { id: huge.id, limit: 10 * 1024 * 1024 });
check(rh.value.truncated === true && rh.value.text.length === 10 * 1024 * 1024, `12 МБ — обрезано до 10 МБ (${(performance.now() - t0).toFixed(0)} мс)`);
const png = byName('picture-1.png', 'assets');
const rp = await send(INTENT.FS_READ_TEXT, { id: png.id });
check(rp.status === 'refused' && rp.reason === 'not_text', 'картинка — not_text');
const big = await send(INTENT.FS_WRITE_TEXT, { id: readme.id, text: 'x'.repeat(10 * 1024 * 1024 + 1) });
check(big.status === 'refused' && big.reason === 'too_large', 'больше 10 МБ — too_large');

// Файлы настроек: файловым тулам закрыты; тулы настроек — копия и изменения (канон v26.131), target — имя модуля
const sf = await send(INTENT.FS_READ_TEXT, { id: 'settings:gui', limit: 1e6 });
check(sf.status === 'refused' && sf.reason === 'settings_file', 'файл настроек файловым тулом — отказ settings_file', JSON.stringify(sf));
const rs = await send(INTENT.READ_SETTINGS, { target: 'gui' });
const fps = rs.value && rs.value.settings.find((e) => e.key === 'create_agent.empty_max');
check(rs.status === 'done' && fps && Array.isArray(fps.path) && fps.markup, 'read_settings — копия: ключ, путь, разметка', JSON.stringify(fps));
const ws = await send(INTENT.WRITE_SETTINGS, { target: 'gui', changes: [['create_agent.empty_max', 7]] });
const after = ws.value && ws.value.settings.settings.find((e) => e.key === 'create_agent.empty_max');
check(ws.status === 'done' && after.value === 7 && after.changed, 'write_settings — изменение легло, свежая копия');
const wr = await send(INTENT.WRITE_SETTINGS, { target: 'gui', changes: [['create_agent.empty_max', null]] });
check(wr.status === 'done' && !wr.value.settings.settings.find((e) => e.key === 'create_agent.empty_max').changed, 'null — вернуть умолчание');
const wb = await send(INTENT.WRITE_SETTINGS, { target: 'gui', changes: [] });
check(wb.status === 'refused' && wb.reason === 'bad_changes', 'пустые изменения — bad_changes');

src.stop();
if (failed) { console.log(`\n${failed} FAIL`); process.exit(1); }
console.log('\nвсё ok');
