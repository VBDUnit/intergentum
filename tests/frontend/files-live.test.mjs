// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Дерево файлов, пока окно показывает мир модуля (письмо сессии рекордера 30.10): дерево — слепком из кадров, без
// уточнений; отказы уточнений, пришедшие на смене режима, не висят строками ошибок после возврата к живому миру.
// Запуск: node tests/frontend/files-live.test.mjs
import { createFilesState } from '../../modules/gui/frontend/src/files/files-state.js';
import { INTENT } from '../../modules/gui/frontend/src/stream/command/schema.js';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };
const tick = () => new Promise((r) => setTimeout(r, 0));

const root = { id: 1, parent: 0, kind: 'w', name: '/work', size: 0, ctime: 0, mtime: 0, flags: 0, more: 0, dir: true };
const watchers = new Set();
const mirror = {
  files: { roots: [root], dirs: new Map([[1, { entries: [], more: 0 }]]), budget: 0, used: 0, cut: false },
  watch(fn) { watchers.add(fn); return () => watchers.delete(fn); },
  fsWatch() {},
};
let blocked = true, lists = 0;
const commands = {
  async send(intent) {
    if (intent === INTENT.FS_LIST) {
      lists++;
      // живой бекенд уточнений пока не умеет (unavailable — «не сделано», не ошибка)
      return { status: 'refused', reason: blocked ? 'world_view' : 'unavailable', text: null, value: null };
    }
    return { status: 'refused', reason: 'unavailable', text: null, value: null };
  },
};
const files = createFilesState(mirror, commands);
const frame = () => { for (const fn of watchers) fn({ fs: { reset: true, roots: true, dirs: [1], gone: [] } }); };

// отказ уточнения обогнал смену режима (окно уже отклоняет, а дерево ещё живое) — строка ошибки
frame(); await tick();
check(files.entriesOf(1).error === 'world_view', 'отказ на смене режима — ошибка у папки', JSON.stringify(files.entriesOf(1)));

// окно показывает мир модуля: слепок, ошибок и уточнений нет
files.setLive(false);
const before = lists;
frame(); await tick();
check(!files.live && files.entriesOf(1).error === null, 'мир модуля — слепок без ошибок');
check(lists === before, 'в слепке уточнения не шлются', `${before} → ${lists}`);

// снова живой: ошибки пропали, раскрытые папки уточняются заново
blocked = false;
files.setLive(true); await tick();
check(files.live && files.entriesOf(1).error === null, 'живой мир — строк ошибок нет');
check(lists > before, 'раскрытые папки спрошены заново');

console.log(failed ? `\nПРОВАЛЕНО: ${failed}` : '\nвсё прошло');
process.exit(failed ? 1 : 0);
