// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Уточнение папки (fs_list — листинг тулами модуля файлов) заменяет записи слепка, но не теряет того, что знает только
// кадр: свой значок папки и «запечатана» (описание папки). Запечатанная после уточнения по-прежнему не раскрывается.
// Запуск: node tests/frontend/files-refine.test.mjs
import { createFilesState } from '../../modules/gui/frontend/src/files/files-state.js';
import { INTENT } from '../../modules/gui/frontend/src/stream/command/schema.js';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };
const tick = () => new Promise((r) => setTimeout(r, 0));

const root = { id: 1, parent: 0, kind: 'w', name: '/work', size: 0, ctime: 0, mtime: 0, flags: 0, more: 0, dir: true };
const rec = { id: 2, parent: 1, kind: 'd', name: 'rec', size: 0, ctime: 0, mtime: 0, flags: 8, more: 0, dir: false, sealed: true,
  icon: new Uint8Array([1]), icon_type: 'image/svg+xml' };
const plain = { id: 3, parent: 1, kind: 'f', name: 'a.txt', size: 1, ctime: 0, mtime: 0, flags: 0, more: 0, dir: false };
const watchers = new Set();
const mirror = {
  files: { roots: [root], dirs: new Map([[1, { entries: [rec, plain], more: 1 }]]), budget: 0, used: 0, cut: true },
  watch(fn) { watchers.add(fn); return () => watchers.delete(fn); },
  fsWatch() {},
};
const commands = {
  async send(intent) {
    if (intent === INTENT.FS_LIST) {
      // листинг: флагов «запечатана» и значков нет — только скрытый / только чтение
      return { status: 'done', value: { entries: [[2, 1, 'd', 'rec', 0, 5, 6, 0], [3, 1, 'f', 'a.txt', 1, 5, 6, 0], [4, 1, 'f', 'b.txt', 2, 5, 6, 2]], total: 3 } };
    }
    return { status: 'refused', reason: 'unavailable' };
  },
};
const files = createFilesState(mirror, commands);
for (const fn of watchers) fn({ fs: { reset: true, roots: true, dirs: [1], gone: [] } });
await tick(); await tick();

const list = files.entriesOf(1);
const byId = new Map(list.entries.map((e) => [e.id, e]));
check(list.entries.length === 3 && list.more === 0, 'уточнение — вся папка, без «ещё»', JSON.stringify(list.entries.map((e) => e.name)));
check(byId.get(2).sealed && !byId.get(2).dir && (byId.get(2).flags & 8), 'запечатанная осталась запечатанной (не раскрывается)');
check(byId.get(2).icon && byId.get(2).icon_type === 'image/svg+xml', 'свой значок папки — из кадра');
check(!byId.get(3).sealed && byId.get(4).flags === 2, 'остальные — как в листинге');

console.log(failed ? `\nПРОВАЛЕНО: ${failed}` : '\nвсё прошло');
process.exit(failed ? 1 : 0);
