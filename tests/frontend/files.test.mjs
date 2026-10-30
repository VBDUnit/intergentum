// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Дерево файлов: макет модуля files → настоящие кадры → модель в воркере. Сверка модели с тем,
// что макет включил в дерево (бюджет, «ещё N», обрезка имён), после сотен P-кадров; fs_list / fs_read.
import { createMockSource } from '../../modules/gui/frontend/src/stream/mock/mock-source.js';
import { createWorld, takeChanges } from '../../modules/gui/frontend/src/world/world.js';
import { applyFrameBytes } from '../../modules/gui/frontend/src/world/apply.js';
import { dirListing, rootsListing } from '../../modules/gui/frontend/src/world/files.js';
import { encodeCommand, decodeReply } from '../../modules/gui/frontend/src/stream/command/codec.js';
import { INTENT } from '../../modules/gui/frontend/src/stream/command/schema.js';
import { mockCommands } from './mock-commands.mjs';

let failed = 0;
const check = (ok, what, extra = '') => { if (!ok) failed++; console.log(`${ok ? 'ok  ' : 'FAIL'} ${what}${extra ? ' — ' + extra : ''}`); };

for (const budget of [4 * 1024 * 1024, 48 * 1024]) {
  const frames = [];
  const src = createMockSource({ scenario: 'calm', seed: 11, manual: true, fsBudget: budget });
  const mc = mockCommands(src);
  await src.start((u8) => frames.push(u8), mc.onNotice);
  const w = createWorld();
  const fs = src.debugFs();
  let req = 0;
  const cmd = (intent, args) => mc.cmd(intent, args);
  async function run(n) {
    for (let i = 0; i < n; i++) {
      if (frames.length === 0) src.pump();
      const r = await applyFrameBytes(w, frames.shift());
      if (!r.ok) { check(false, 'кадр применён', JSON.stringify(r)); return; }
      takeChanges(w);
    }
  }
  function compare(label) {
    const F = w.files;
    const { included, more } = fs.debugIncluded();
    const byId = fs.debugById();
    const problems = [];
    if (F.live !== included.size) problems.push(`записей ${F.live}, у макета ${included.size}`);
    for (const id of included) {
      const n = byId.get(id), s = F.bySid.get(id);
      if (s === undefined) { problems.push(`нет ${id}`); continue; }
      const pid = F.parent[s] >= 0 ? F.id[F.parent[s]] : 0;
      if (pid !== n.parent) problems.push(`${id}: родитель ${pid} ≠ ${n.parent}`);
      if (F.name[s] !== fs.debugShownName(n)) problems.push(`${id}: имя`);
      if (F.size[s] !== n.size && n.kind === 'f') problems.push(`${id}: размер`);
      if ((F.more[s] || 0) !== (more.get(id) || 0)) problems.push(`${id}: ещё ${F.more[s]} ≠ ${more.get(id) || 0}`);
      if (problems.length > 5) break;
    }
    check(problems.length === 0, `${label}: модель = дерево макета (${F.live} записей, бюджет ${budget})`, problems.slice(0, 5).join('; '));
  }
  await run(1);
  compare('I');
  const F = w.files;
  check(F.used <= budget, 'занято не больше бюджета', `${F.used} из ${budget}`);
  const cut = [...fs.debugIncluded().more.keys()].length > 0;
  check(budget < 1e6 ? cut : !cut, budget < 1e6 ? 'малый бюджет — дерево обрезано, есть «ещё N»' : 'большой бюджет — дерево целиком');
  // длинные имена обрезаны до 512 с флагом cut
  let long = 0;
  for (let s = 0; s < F.top; s++) if (F.name[s] && (F.flags[s] & 4)) { long++; if (F.name[s].length !== 512 || !F.name[s].endsWith('…')) check(false, 'обрезанное имя — 512 символов с «…»'); }
  if (budget > 1e6) check(long >= 2, 'длинные имена пришли обрезанными с флагом', `${long}`);
  await run(600);
  compare('после 600 P-кадров');
  fs.debugMountDisk();
  await run(3);
  compare('диск подключён');
  check(rootsListing(F).some((r) => r.kind === 'v'), 'корень-диск в дереве');
  // уточнение: fs_list по корню — все дети с полными именами
  const root = rootsListing(F)[0];
  const L = await cmd(INTENT.FS_LIST, { id: root.id });
  const kids = fs.debugById().get(root.id).children.length;
  check(L.status === 'done' && L.value.entries.length === kids && L.value.total === kids, 'fs_list корня — все дети', `${L.value && L.value.entries.length} из ${kids}`);
  const docs = L.value.entries.find((e) => e[3] === 'docs');
  const D = await cmd(INTENT.FS_LIST, { id: docs[0] });
  check(D.value.entries.some((e) => e[3].length > 512), 'fs_list — длинные имена целиком');
  const dataEntry = L.value.entries.find((e) => e[3] === 'data');
  const listing = dirListing(F, dataEntry[0]);
  const full = await cmd(INTENT.FS_LIST, { id: dataEntry[0] });
  if (budget < 1e6) check(listing && full.value.entries.length > listing.entries.length, 'не влезшее в бюджет — есть в fs_list', `${listing && listing.entries.length} в кадре, ${full.value.entries.length} всего`);
  const md = D.value.entries.find((e) => e[2] === 'f' && e[3].endsWith('.md'));
  const R = await cmd(INTENT.FS_READ, { id: md[0] });
  check(R.status === 'done' && R.value.bytes.length > 0 && R.value.hint === 'text/markdown', 'fs_read текста');
  const png = (await cmd(INTENT.FS_LIST, { id: L.value.entries.find((e) => e[3] === 'assets')[0] })).value.entries.find((e) => e[3].endsWith('.png'));
  const P = await cmd(INTENT.FS_READ, { id: png[0] });
  check(P.value.bytes[1] === 0x50 && P.value.hint === 'image/png', 'fs_read картинки — PNG');
  check((await cmd(INTENT.FS_LIST, { id: md[0] })).reason === 'not_dir', 'fs_list файла — not_dir');
  check((await cmd(INTENT.FS_READ, { id: 999999 })).reason === 'not_found', 'fs_read неизвестного — not_found');
  const link = L.value.entries.find((e) => e[2] === 'l');
  check((await cmd(INTENT.FS_READ, { id: link[0] })).reason === 'denied', 'ссылка — denied');
  src.stop();
}


// Форма модуля файлов (tree_model.combine): дерево — ключом tree словаря состояния; P с операцией reset — дерево заново
{
  const { applyFilesState, createFiles } = await import('../../modules/gui/frontend/src/world/files.js');
  const F = createFiles();
  const e = (id, parent, kind, name) => [id, parent, kind, name, 0, 0, 0, 0];
  applyFilesState(F, 'i', { disks: {}, tree: { budget: 100, used: 10, cut: false, entries: [e(1, 0, 'w', '/work'), e(2, 1, 'f', 'poems.md')], more: [] } });
  check(F.roots.length === 1 && F.live === 2, 'I: корень рабочей папки и файл из ключа tree', `корней ${F.roots.length}, записей ${F.live}`);
  applyFilesState(F, 'p', { disks: {} });
  check(F.live === 2, 'P без tree — дерево не менялось');
  applyFilesState(F, 'p', { tree: { used: 5, cut: false, ops: [['reset', { budget: 100, used: 5, cut: false, entries: [e(7, 0, 'w', '/work2')], more: [] }]] } });
  check(F.live === 1 && F.bySid.has(7) && !F.bySid.has(2), 'P reset — дерево заново из тела I');
  applyFilesState(F, 'i', { disks: {} });
  check(F.live === 0 && F.roots.length === 0, 'I без tree — дерева нет');
}

// Описание папки (30.10): запечатанная папка (флаг 8) не раскрывается; свой значок — looks у I и операция look у P
{
  const { applyFilesState, createFiles, dirListing: listing } = await import('../../modules/gui/frontend/src/world/files.js');
  const F = createFiles();
  const svg = new TextEncoder().encode('<svg/>');
  applyFilesState(F, 'i', { tree: { budget: 100, used: 10, cut: false, more: [],
    entries: [[1, 0, 'w', '/work', 0, 0, 0, 0], [2, 1, 'd', 'rec-1', 0, 0, 0, 8], [3, 1, 'd', 'plain', 0, 0, 0, 0]],
    looks: [[2, svg, 'image/svg+xml']] } });
  const kids = listing(F, 1).entries;
  const rec = kids.find((x) => x.id === 2), plain = kids.find((x) => x.id === 3);
  check(rec.sealed && !rec.dir && rec.icon === svg && rec.icon_type === 'image/svg+xml', 'запечатанная папка: не раскрывается, свой значок', JSON.stringify({ ...rec, icon: !!rec.icon }));
  check(!plain.sealed && plain.dir && plain.icon === null, 'обычная папка — как прежде');
  applyFilesState(F, 'p', { tree: { used: 10, cut: false, ops: [['look', 2, null, null], ['look', 3, svg, 'image/png']] } });
  const after = listing(F, 1).entries;
  check(after.find((x) => x.id === 2).icon === null && after.find((x) => x.id === 3).icon_type === 'image/png', 'P look: значок снят и поставлен');
  check(F.dirty.has(1), 'смена значка трогает папку-родителя');
}

console.log(failed ? `\nПРОВАЛЕНО: ${failed}` : '\nвсё прошло');
process.exit(failed ? 1 : 0);
