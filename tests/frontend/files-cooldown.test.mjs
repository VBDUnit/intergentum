// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Папка, которую кадры трогают без остановки (архиватор пишет zip — время изменения растёт каждым кадром), уточняется
// (fs_list — вызовы тулов модуля файлов лентой GUI) не чаще раза в 2 с, а не на каждый кадр (Б-37).
// Запуск: node tests/frontend/files-cooldown.test.mjs
import { createFilesState } from '../../modules/gui/frontend/src/files/files-state.js';
import { INTENT } from '../../modules/gui/frontend/src/stream/command/schema.js';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const root = { id: 1, parent: 0, kind: 'w', name: '/work', size: 0, ctime: 0, mtime: 0, flags: 0, more: 0, dir: true };
const watchers = new Set();
const mirror = {
  files: { roots: [root], dirs: new Map([[1, { entries: [], more: 0 }]]), budget: 0, used: 0, cut: false },
  watch(fn) { watchers.add(fn); return () => watchers.delete(fn); },
  fsWatch() {},
};
let lists = 0;
const commands = {
  async send(intent) {
    if (intent === INTENT.FS_LIST) { lists++; return { status: 'done', value: { entries: [[2, 1, 'f', 'a.zip', lists, 0, lists, 0]], total: 1 } }; }
    return { status: 'refused', reason: 'unavailable' };
  },
};
createFilesState(mirror, commands);
const frame = (reset = false) => { for (const fn of watchers) fn({ fs: { reset, roots: reset, dirs: [1], gone: [] } }); };
frame(true); await sleep(50);
const first = lists;
check(first === 1, 'корень уточнён при появлении');
// 3 с кадры трогают папку каждые 100 мс
for (let i = 0; i < 30; i++) { frame(); await sleep(100); }
await sleep(2200);
const asked = lists - first;
check(asked >= 1 && asked <= 3, 'за 3 с тронутая 30 раз папка уточнена не чаще раза в 2 с', `уточнений: ${asked}`);
const before = lists;
await sleep(2500);
check(lists === before, 'перестали трогать — уточнения прекратились', `${before} → ${lists}`);

console.log(failed ? `\nПРОВАЛЕНО: ${failed}` : '\nвсё прошло');
process.exit(failed ? 1 : 0);
