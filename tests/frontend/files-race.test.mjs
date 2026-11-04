// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Живое уточнение папки и кадры (письмо сессии модуля файлов 04.11): (1) кадр, пришедший, пока первый fs_list в пути,
// не теряется — папка переспрашивается; (2) запись кадра, которой нет в ответе, видна; (3) строка без номера записи —
// «призрак»: видна, не открывается, и уступает записи кадра с тем же именем.
// Запуск: node tests/frontend/files-race.test.mjs
import { createFilesState } from '../../modules/gui/frontend/src/files/files-state.js';
import { INTENT } from '../../modules/gui/frontend/src/stream/command/schema.js';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };
const tick = () => new Promise((r) => setTimeout(r, 0));
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

const root = { id: 1, parent: 0, kind: 'w', name: '/work', size: 0, ctime: 0, mtime: 0, flags: 0, more: 0, dir: true };
const a = { id: 3, parent: 1, kind: 'f', name: 'a.txt', size: 1, ctime: 0, mtime: 0, flags: 0, more: 0, dir: false };
const fresh = { id: 5, parent: 1, kind: 'f', name: 'new.svg', size: 9, ctime: 0, mtime: 0, flags: 0, more: 0, dir: false };
const watchers = new Set();
const dirs = new Map([[1, { entries: [a], more: 0 }]]);
const mirror = { files: { roots: [root], dirs, budget: 0, used: 0, cut: false },
  watch(fn) { watchers.add(fn); return () => watchers.delete(fn); }, fsWatch() {} };
const frame = (ch) => { for (const fn of watchers) fn({ fs: { reset: false, roots: false, dirs: [], gone: [], ...ch } }); };

// листинг: первый ответ медленный и снят «до» нового файла; в нём ещё строка без номера (модель её не знает)
const answers = [];
let asks = 0;
const commands = {
  send(intent) {
    if (intent !== INTENT.FS_LIST) return Promise.resolve({ status: 'refused', reason: 'unavailable' });
    asks++;
    return new Promise((res) => answers.push(res));
  },
};
const files = createFilesState(mirror, commands);
for (const fn of watchers) fn({ fs: { reset: true, roots: true, dirs: [1], gone: [] } });
await tick();
check(asks === 1, 'корень уточняется сразу');

// пока первый ответ в пути — кадр с новым файлом
dirs.set(1, { entries: [a, fresh], more: 0 });
frame({ dirs: [1] });
answers.shift()({ status: 'done', value: { entries: [[3, 1, 'f', 'a.txt', 1, 0, 0, 0], [null, 1, 'f', 'ghost.txt', 2, 0, 0, 0],
  [null, 1, 'f', 'new.svg', 9, 0, 0, 0]], total: 3 } });
await tick(); await tick();
const names = files.entriesOf(1).entries.map((e) => e.name).sort();
check(JSON.stringify(names) === JSON.stringify(['a.txt', 'ghost.txt', 'new.svg']), 'новый файл из кадра виден поверх старого ответа', names);
const fileNew = files.entriesOf(1).entries.find((e) => e.name === 'new.svg');
check(fileNew && fileNew.id === 5 && !fileNew.ghost, 'призрак уступил записи кадра с тем же именем');
const ghost = files.entriesOf(1).entries.find((e) => e.name === 'ghost.txt');
check(ghost && ghost.ghost && ghost.access === false && !ghost.dir && typeof ghost.id === 'string', 'строка без номера — призрак, не открывается');
check(files.entry(ghost.id) === null, 'призрак не попадает в справочник записей');

await wait(2300);                                     // кулдаун уточнения одной папки — 2 с
check(asks === 2, 'папка переспрошена: кадр пришёл, пока первый ответ был в пути', asks);
answers.shift()({ status: 'done', value: { entries: [[3, 1, 'f', 'a.txt', 1, 0, 0, 0], [5, 1, 'f', 'new.svg', 9, 0, 0, 0]], total: 2 } });
await tick(); await tick();
check(files.entriesOf(1).entries.length === 2, 'свежий ответ — без призраков');

files.destroy();
console.log(failed ? `\nПРОВАЛЕНО: ${failed}` : '\nвсё прошло');
process.exit(failed ? 1 : 0);
