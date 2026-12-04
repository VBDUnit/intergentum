// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* МАКЕТ ФАЙЛОВ — то, что в живой системе делает модуль файлов (дерево в снапшоте) и модуль gui (уточнение по запросу).
   Макет потока (mock-source.js) зовёт сюда; наружу — состояние модуля files в кадрах (I / P) и
   ответы на команды fs_list / fs_read. Фронтенд ничего этого не знает: он видит только кадры и ответы.

   - ФС макета: рабочая папка проекта (src, docs, assets, data с тысячами файлов, node_modules, скрытый .git, файлы с
     именами длиннее 512 символов, ссылка) и публичный диск, который подключается через минуту (FS_DISK_MS).
   - Дерево в кадре — по правилам плана, раздел 4: корни — всегда; дальше обход в ширину, на каждом уровне — по кругу между папками (одна
     толстая папка не съедает бюджет соседних); не влезло — счётчик «ещё N» у папки; состав пересчитывается только на
     I-кадре, между ними — устойчив (новое сверх бюджета — только счётчик). Размер записи — оценка поставляемого вида.
   - Агенты время от времени создают, правят, переименовывают, переносят и удаляют файлы → P-операции.
   - Превышение бюджета — оповещение ядра один раз при входе в «обрезано» и один раз при выходе.
   - Текст для редактора: fs_read_text / fs_write_text. Кодировку «разбирает бекенд» — у
     файла есть кодировка и стиль переводов строк (часть .txt — windows-1251 и \r\n, остальное — UTF-8 и \n), наружу
     текст всегда с \n. Записанный текст хранится (texts) и дальше отдаётся и чтением, и fs_read; правка агентом
     такого файла дописывает строку. expect — «mtime:size»: не совпало — отказ changed, ничего не записано.

   Всё на обычных объектах: инструмент разработки, не горячий путь. */

import { STATUS } from '../command/schema.js';
import { createRng } from '../../core/rng.js';
import { createPoemReader } from './poems.js';

export const NAME_MAX = 512;                 // предел длины поставляемого имени (Ф-4)
const FS_DISK_MS = 60000;                    // публичный диск подключается через минуту после старта
const READ_MAX = 256 * 1024;                 // кусок fs_read за раз
const TEXT_MAX = 10 * 1024 * 1024;           // запись текста больше — отказ too_large
const F_HIDDEN = 1, F_READONLY = 2, F_CUT = 4, F_SEALED = 8;

const enc = new TextEncoder();
// Описание папки (решение владельца 30.10; читает модуль файлов): записи модуля-образца «перемотка» — запечатанные
// папки со своим значком (внутрь модуль файлов не ходит, в дереве они как файлы)
const RECORDING_ICON = enc.encode('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#c08a2d" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="8" cy="12" r="2.5"/><circle cx="16" cy="12" r="2.5"/><path d="M8 14.5h8"/></svg>');
const utf8 = (s) => enc.encode(s).length;
// Оценка поставляемого размера записи: кортеж из 8 полей 078 (метки, целые, время) + имя в UTF-8.
const entryBytes = (n) => 48 + utf8(shownName(n));

function shownName(n) {
  return n.name.length > NAME_MAX ? n.name.slice(0, NAME_MAX - 1) + '…' : n.name;
}

const CODE = ['index', 'main', 'app', 'core', 'utils', 'store', 'model', 'view', 'router', 'api', 'client', 'server', 'config', 'state', 'events', 'format', 'parse', 'render'];
const DOCS = ['README', 'ARCHITECTURE', 'CHANGELOG', 'ROADMAP', 'notes', 'design', 'api', 'glossary', 'faq', 'howto'];
const PKGS = ['react', 'lodash', 'zod', 'vite', 'esbuild', 'rollup', 'chalk', 'debug', 'ms', 'semver', 'yaml', 'glob', 'minimatch', 'picomatch', 'fast-glob', 'ws', 'uuid', 'nanoid', 'dayjs', 'immer',
  'clsx', 'acorn', 'magic-string', 'postcss', 'tslib', 'typescript', 'prettier', 'eslint', 'jest', 'vitest', 'commander', 'yargs', 'dotenv', 'cross-env', 'rimraf', 'mkdirp', 'fs-extra', 'graceful-fs', 'source-map', 'buffer'];
const LEVELS = ['INFO', 'INFO', 'INFO', 'WARN', 'DEBUG'];
const ascii = (t) => t.replace(/[\u2014\u2013]/g, '-').replace(/[\u2018\u2019]/g, '').replace(/["'\\`$]/g, '')
  .normalize('NFD').replace(/[^\x20-\x7e]/g, '');
const WORDS_EN = 'the agent tool room feed message chunk frame snapshot world kernel module role call answer task plan step file disk memory stream node graph link emitter lineage meta context token result check run and to of in for with from that this as so then'.split(' ');

export function createMockFs({ rnd, nowUs, budget = 4 * 1024 * 1024, notify }) {
  const byId = new Map();          // id → узел
  let seq = 0;
  const roots = [];
  const looks = new Map();         // id папки → байты значка из её описания (запечатанные записи образца)
  const startedMs = Date.now();
  let diskMounted = false;

  // --- состояние дерева в кадре (что включено) ---
  const included = new Set();      // id включённых записей
  const more = new Map();          // id папки → сколько её детей не включено
  let used = 0;
  let cutWarned = false;
  let ops = [];                    // P-операции следующего кадра

  const pick = (a) => a[Math.floor(rnd() * a.length)];
  const nowT = () => nowUs();

  function node(parent, kind, name, size = 0, flags = 0) {
    const t = nowT() - Math.floor(rnd() * 86400e6 * 30);   // создан до 30 дней назад
    const n = { id: ++seq, parent: parent ? parent.id : 0, kind, name, size, ctime: t, mtime: t + Math.floor(rnd() * 86400e6), flags, children: kind === 'f' || kind === 'l' ? null : [] };
    byId.set(n.id, n);
    if (parent) parent.children.push(n.id);
    return n;
  }
  const dir = (p, name, flags = 0) => node(p, 'd', name, 0, flags);
  const file = (p, name, size, flags = 0) => node(p, 'f', name, size ?? 200 + Math.floor(rnd() * 20000), flags);
  const ext = (n) => { const m = /\.([a-z0-9]{1,8})$/i.exec(n.name); return m ? m[1].toLowerCase() : ''; };

  // --- текст файлов (редактор) ---
  const texts = new Map();         // id → записанный текст (с \n)
  const isTextHint = (h) => h.startsWith('text/') || h === 'application/json' || h === 'application/toml' || h === 'image/svg+xml';   // SVG — текст (XML)
  function codingOf(n) {
    const legacy = ext(n) === 'txt' && (n.name.includes('cp1251') || n.id % 3 === 0);
    return legacy ? { encoding: 'windows-1251', newline: '\r\n', bom: false } : { encoding: 'utf-8', newline: '\n', bom: false };
  }
  // размер файла на диске по тексту: переводы строк — стилем файла, однобайтовая кодировка — символ = байт
  function sizeFromText(n) {
    const t = texts.get(n.id), c = codingOf(n);
    const lines = (t.match(/\n/g) || []).length * (c.newline.length - 1);
    n.size = (c.encoding === 'utf-8' ? utf8(t) : t.length) + lines;
  }
  const expectOf = (n) => `${n.mtime}:${n.size}`;

  // --- начальная ФС ---
  function seedFs() {
    const w = node(null, 'w', '/home/operator/projects/intergentum-demo');
    roots.push(w);
    const src = dir(w, 'src');
    for (const part of ['app', 'core', 'views', 'world', 'stream']) {
      const d = dir(src, part);
      const n = 4 + Math.floor(rnd() * 8);
      for (let i = 0; i < n; i++) file(d, `${pick(CODE)}${i ? '-' + i : ''}.js`);
      if (part === 'views') for (const sub of ['graph', 'feed', 'tree']) { const s = dir(d, sub); for (let i = 0; i < 5; i++) file(s, `${sub}-${pick(CODE)}${i}.js`); }
    }
    const docs = dir(w, 'docs');
    for (const n of DOCS) file(docs, `${n}.md`);
    // имена длиннее 512 символов (Ф-4) — поставляются обрезанными
    file(docs, 'очень-длинное-имя-заметки-' + 'про-устройство-системы-'.repeat(30) + 'конец.md', 4096);
    const longDir = dir(docs, 'папка-с-очень-длинным-именем-' + 'и-ещё-немного-слов-'.repeat(32) + 'хвост');
    for (let i = 0; i < 3; i++) file(longDir, `внутри-${i}.txt`);
    const assets = dir(w, 'assets');
    for (let i = 0; i < 8; i++) file(assets, `picture-${i + 1}.png`, 900 + i * 300);   // точный размер — при чтении
    file(assets, 'logo.svg', 1800);
    node(assets, 'f', 'poster-huge.png', 30 * 1024 * 1024);   // больше предела картинки в md (8 МБ) — не грузится, видна подпись
    const data = dir(w, 'data');
    for (let i = 0; i < 3000; i++) file(data, `sample_${String(i + 1).padStart(5, '0')}.csv`, 1000 + Math.floor(rnd() * 50000));
    const nm = dir(w, 'node_modules');
    for (const p of PKGS) {
      const d = dir(nm, p);
      file(d, 'package.json', 600 + Math.floor(rnd() * 2000));
      file(d, 'README.md');
      const lib = dir(d, 'lib');
      const k = 5 + Math.floor(rnd() * 25);
      for (let i = 0; i < k; i++) file(lib, `${pick(CODE)}-${i}.js`);
    }
    const git = dir(w, '.git', F_HIDDEN);
    const objs = dir(git, 'objects', F_HIDDEN);
    for (let i = 0; i < 64; i++) { const d = dir(objs, i.toString(16).padStart(2, '0'), F_HIDDEN); for (let j = 0; j < 6; j++) file(d, Math.floor(rnd() * 2 ** 40).toString(16).padStart(38, '0'), 300 + Math.floor(rnd() * 3000), F_HIDDEN | F_READONLY); }
    file(git, 'HEAD', 23, F_HIDDEN);
    const readme = file(w, 'README.md', 3200);
    texts.set(readme.id, README);                    // md с картинкой и ссылками — для редактора
    sizeFromText(readme);
    const logs = dir(w, 'logs');
    file(logs, 'build.log', 5 * 1024 * 1024);        // большой текст: правится, 5 МБ
    file(logs, 'agents-full.log', 12 * 1024 * 1024); // больше потолка правки (10 МБ) — только начало, только чтение
    file(w, 'settings.toml', 1400);
    file(w, 'notes-cp1251.txt', 2600);               // «кодировка» windows-1251 и \r\n
    file(w, 'package.json', 900);
    file(w, '.env', 120, F_HIDDEN);
    file(w, 'LICENSE', 1070, F_READONLY);
    node(w, 'l', 'shared', 0);                       // ссылка — показываем строкой, внутрь не ходим (Ф-8)
    const recs = dir(w, 'recordings');
    for (const name of ['rec-2026-10-30-1402', 'rec-2026-10-30-1517', 'rec-2026-10-30-1630']) {
      const r = dir(recs, name, F_SEALED);
      looks.set(r.id, RECORDING_ICON);
    }
  }

  function mountDisk() {
    diskMounted = true;
    const v = node(null, 'v', 'Ъ:', 256 * 1024 * 1024);
    roots.push(v);
    const shared = dir(v, 'shared');
    for (let i = 0; i < 6; i++) file(shared, `report-${i + 1}.md`);
    const out = dir(v, 'results');
    for (let i = 0; i < 4; i++) file(out, `run-${i + 1}.csv`);
    file(v, 'readme.txt', 400);
    // корень и сколько влезет из его дерева — в ширину (новый корень между I-кадрами)
    fit([v], true);
  }

  // --- выбор состава (I-кадр): в ширину, по кругу между папками уровня ---
  function fit(start, emit) {
    let level = start.slice();
    let full = false;
    while (level.length && !full) {
      // уровень: сами записи (корни на первом шаге), дальше — дети папок по кругу
      for (const n of level) {
        if (included.has(n.id)) continue;
        const b = entryBytes(n);
        // корни — всегда (их единицы, без них дерева нет), даже сверх бюджета
        if (n.parent && (full || used + b > budget)) { full = true; bumpMore(n.parent, 1, emit); continue; }
        include(n, b, emit);
      }
      const dirs = level.filter((n) => n.children && n.kind !== 'l' && included.has(n.id));
      const next = [];
      const queues = dirs.map((d) => d.children.slice());
      for (let k = 0; queues.some((q) => k < q.length); k++) for (const q of queues) if (k < q.length) next.push(byId.get(q[k]));
      if (full) { for (const n of next) bumpMore(n.parent, 1, emit); break; }
      level = next;
    }
    // всё, что глубже не дошло — тоже «не включено» у своих включённых родителей (они уже посчитаны выше на своём уровне)
    syncWarn();
  }
  function include(n, b, emit) {
    included.add(n.id); used += b;
    if (emit) ops.push(['+', entry(n)]);
  }
  function bumpMore(parentId, d, emit) {
    if (!parentId || !included.has(parentId)) return;
    const v = Math.max(0, (more.get(parentId) || 0) + d);
    if (v) more.set(parentId, v); else more.delete(parentId);
    if (emit) ops.push(['n', parentId, v]);
  }
  function syncWarn() {
    const cut = more.size > 0;
    if (cut === cutWarned) return;
    cutWarned = cut;
    if (notify) notify(cut ? 'WARNING' : 'INFO', cut ? 'files.tree_cut' : 'files.tree_whole',
      cut ? `дерево файлов в снапшоте обрезано по бюджету ${budget} байт` : 'дерево файлов в снапшоте снова целиком');
  }

  function entry(n) {
    const flags = n.flags | (n.name.length > NAME_MAX ? F_CUT : 0);
    return [n.id, n.parent, n.kind, shownName(n), n.size, n.ctime, n.mtime, flags];
  }
  const fullEntry = (n) => [n.id, n.parent, n.kind, n.name, n.size, n.ctime, n.mtime, n.flags];

  // --- I / P ---
  function stateI() {
    included.clear(); more.clear(); used = 0; ops = [];
    fit(roots, false);
    const entries = [];
    for (const r of roots) walk(r, (n) => { if (included.has(n.id)) entries.push(entry(n)); });
    return { budget, used, cut: more.size > 0, entries, more: [...more],
      looks: [...looks].filter(([id]) => included.has(id)).map(([id, icon]) => [id, icon, 'image/svg+xml']) };
  }
  function walk(n, fn) { fn(n); if (n.children) for (const c of n.children) walk(byId.get(c), fn); }
  function stateP() {
    if (!ops.length) return null;
    const out = { used, cut: more.size > 0, ops };
    ops = [];
    return out;
  }

  // --- жизнь ФС: агенты что-то делают с файлами ---
  const dirsOf = (pred) => [...byId.values()].filter((n) => (n.kind === 'd' || n.kind === 'w' || n.kind === 'v') && pred(n));
  const workDirs = () => dirsOf((n) => !isUnder(n, 'node_modules') && !isUnder(n, '.git') && n.name !== 'data');
  function isUnder(n, name) { for (let x = n; x; x = byId.get(x.parent)) if (x.name === name) return true; return false; }

  function step() {
    if (!diskMounted && Date.now() - startedMs > FS_DISK_MS) mountDisk();
    const r = rnd();
    if (r < 0.04) createFile();
    else if (r < 0.08) modifyFile();
    else if (r < 0.095) renameOrMove();
    else if (r < 0.105) removeFile();
    else if (r < 0.11) createInData();
    syncWarn();
  }
  function createFile() {
    const p = pick(workDirs());
    const n = file(p, `${pick(['draft', 'out', 'tmp', 'note', 'result', 'log'])}-${seq + 1}.${pick(['md', 'txt', 'js', 'json', 'csv'])}`);
    n.ctime = n.mtime = nowT();
    added(n);
  }
  function createInData() {
    const d = [...byId.values()].find((n) => n.name === 'data' && n.kind === 'd');
    if (!d) return;
    const n = file(d, `sample_${String(d.children.length + 1).padStart(5, '0')}.csv`);
    n.ctime = n.mtime = nowT();
    added(n);
  }
  function added(n) {
    if (!included.has(n.parent)) return;              // папка не включена — о новом в ней дерево не знает
    const b = entryBytes(n);
    if (used + b <= budget && !more.has(n.parent)) include(n, b, true);
    else bumpMore(n.parent, 1, true);
  }
  const files = () => [...byId.values()].filter((n) => n.kind === 'f' && !isUnder(n, '.git') && !isUnder(n, 'node_modules') && ext(n) !== 'png' && ext(n) !== 'svg');
  function modifyFile() {
    const n = pick(files());
    if (!n) return;
    touch(n);
  }
  // Правка «агентом»: записанный текст — дописать строку; иначе — новый размер (содержимое выводится из mtime).
  function touch(n) {
    if (texts.has(n.id)) { texts.set(n.id, texts.get(n.id) + `\n${pick(WORDS_EN)} ${pick(WORDS_EN)} — дописал агент.\n`); sizeFromText(n); }
    else n.size = Math.max(1, n.size + Math.floor((rnd() - 0.3) * 4000));
    n.mtime = nowT();
    if (included.has(n.id)) ops.push(['~', n.id, n.size, n.mtime, entry(n)[7]]);
  }
  function renameOrMove() {
    const n = pick(files());
    if (!n) return;
    const oldParent = byId.get(n.parent);
    const toDir = rnd() < 0.5 ? pick(workDirs()) : oldParent;
    const newName = toDir === oldParent ? n.name.replace(/(\.[a-z0-9]+)?$/i, (m) => `-v${seq % 97}${m}`) : n.name;
    const wasIn = included.has(n.id), parentIn = included.has(toDir.id) && !more.has(toDir.id);
    if (wasIn) drop(n, !parentIn);                    // вес записи — по старому имени
    else bumpMore(oldParent.id, -1, true);
    oldParent.children.splice(oldParent.children.indexOf(n.id), 1);
    toDir.children.push(n.id);
    n.parent = toDir.id; n.name = newName;
    if (wasIn && parentIn) { const b = entryBytes(n); included.add(n.id); used += b; ops.push(['>', n.id, toDir.id, shownName(n), entry(n)[7]]); }
    else if (wasIn) bumpMore(toDir.id, 1, true);
    else added(n);
  }
  function removeFile() {
    const n = pick(files());
    if (!n) return;
    const p = byId.get(n.parent);
    p.children.splice(p.children.indexOf(n.id), 1);
    byId.delete(n.id);
    if (included.has(n.id)) drop(n); else bumpMore(p.id, -1, true);
  }
  // Убрать из дерева (с поддеревом); emit — операция «удалена» (перенос внутри дерева её не шлёт: будет «переехала»).
  function drop(n, emit = true) {
    walk(n, (x) => { if (included.delete(x.id)) used -= entryBytes(x); more.delete(x.id); });
    if (emit) ops.push(['-', n.id]);
  }

  // --- команды уточнения (модуль gui) ---
  function list({ id }) {
    const n = byId.get(id);
    if (!n) return { status: STATUS.REFUSED, reason: 'not_found' };
    if (!n.children) return { status: STATUS.REFUSED, reason: 'not_dir' };
    if (n.kind === 'l') return { status: STATUS.REFUSED, reason: 'denied' };
    const entries = n.children.map((c) => fullEntry(byId.get(c)));
    return { status: STATUS.DONE, value: { entries, total: entries.length } };
  }
  async function read({ id, offset = 0, limit = READ_MAX }, png) {
    const n = byId.get(id);
    if (!n) return { status: STATUS.REFUSED, reason: 'not_found' };
    if (n.kind === 'l') return { status: STATUS.REFUSED, reason: 'denied' };
    if (n.kind !== 'f') return { status: STATUS.REFUSED, reason: 'not_file' };
    const bytes = await contentOf(n, png);
    const from = Math.max(0, offset | 0), to = Math.min(bytes.length, from + Math.min(READ_MAX, limit | 0 || READ_MAX));
    return { status: STATUS.DONE, value: { size: bytes.length, hint: hintOf(n), bytes: bytes.slice(from, to) } };
  }
  // --- текст для редактора ---
  async function readText({ id, limit = TEXT_MAX }) {
    const n = byId.get(id);
    if (!n) return { status: STATUS.REFUSED, reason: 'not_found' };
    if (n.kind === 'l') return { status: STATUS.REFUSED, reason: 'denied' };
    if (n.kind !== 'f') return { status: STATUS.REFUSED, reason: 'not_file' };
    if (!isTextHint(hintOf(n))) return { status: STATUS.REFUSED, reason: 'not_text' };
    let text = texts.get(n.id);
    if (text == null) text = new TextDecoder().decode(await contentOf(n));
    const max = Math.max(0, limit | 0 || TEXT_MAX), truncated = utf8(text) > max;
    if (truncated) text = text.slice(0, max);       // символов не больше, чем байт
    return { status: STATUS.DONE, value: { text, ...codingOf(n), mtime: n.mtime, size: n.size, expect: expectOf(n), truncated } };
  }
  function writeText({ id, text, expect }) {
    const n = byId.get(id);
    if (!n) return { status: STATUS.REFUSED, reason: 'not_found' };
    if (n.kind !== 'f') return { status: STATUS.REFUSED, reason: 'not_file' };
    if (n.flags & F_READONLY) return { status: STATUS.REFUSED, reason: 'no_right' };
    if (typeof text !== 'string') return { status: STATUS.REFUSED, reason: 'bad_args' };
    if (utf8(text) > TEXT_MAX) return { status: STATUS.REFUSED, reason: 'too_large' };
    if (expect != null && expect !== expectOf(n)) return { status: STATUS.REFUSED, reason: 'changed', value: { mtime: n.mtime, size: n.size, expect: expectOf(n) } };
    texts.set(n.id, text.replace(/\r\n?/g, '\n'));
    sizeFromText(n);
    n.mtime = Math.max(nowT(), n.mtime + 1);
    if (included.has(n.id)) ops.push(['~', n.id, n.size, n.mtime, entry(n)[7]]);
    return { status: STATUS.DONE, value: { mtime: n.mtime, size: n.size, expect: expectOf(n) } };
  }

  function hintOf(n) {
    const e = ext(n);
    return { png: 'image/png', svg: 'image/svg+xml', md: 'text/markdown', txt: 'text/plain', js: 'text/javascript', json: 'application/json', csv: 'text/csv', log: 'text/plain', toml: 'application/toml' }[e]
      || (n.name === 'LICENSE' || n.name === 'HEAD' || n.name === '.env' ? 'text/plain' : 'application/octet-stream');
  }
  // Содержимое — из id и времени изменения (правка меняет содержимое); размер записи подгоняется под него.
  async function contentOf(n, png) {
    if (texts.has(n.id)) return enc.encode(texts.get(n.id));
    const r = seeded(n.id * 7919 + Math.floor(n.mtime / 1e6));
    const e = ext(n);
    if (e === 'png') { const b = await png(32 + (n.id % 5) * 24, 24 + (n.id % 3) * 16, n.id % 4); if (n.size < 1024 * 1024) n.size = b.length; return b; }
    if (e === 'svg') return enc.encode(`<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64"><circle cx="32" cy="32" r="${10 + (n.id % 20)}" fill="hsl(${n.id % 360} 60% 55%)"/></svg>`);
    const hint = hintOf(n);
    if (!isTextHint(hint)) { const b = new Uint8Array(Math.min(n.size, 1 << 20)); for (let i = 0; i < b.length; i++) b[i] = Math.floor(r() * 256); return b; }
    const head = e === 'csv' ? 'id,name,value,score\n' : e === 'json' ? '{\n  "name": "' + n.name + '",\n  "items": [\n' : e === 'js' ? `// ${n.name}\n` : e === 'md' ? `# ${n.name.replace(/\.md$/, '')}\n\n` : e === 'toml' ? '# настройки демо\n\n' : '';
    // текст — английские стихи подряд (poems.js), приведённые к ASCII: длина строки = байты; без кавычек и обратных
    // слешей — слова ложатся и в строки JSON / JS
    const poem = createPoemReader(r, 'en');
    const words = () => ascii(poem(4 + Math.floor(r() * 10)));
    // все слова — ASCII: длина строки = байты; копим куски и счётчик (5 МБ — линейно)
    const parts = [head];
    let len = head.length, i = 0;
    while (len < n.size) {
      i++;
      let t;
      if (e === 'csv') t = `${i},${words().split(' ')[0]},${Math.floor(r() * 1000)},${(r() * 100).toFixed(2)}\n`;
      else if (e === 'json') t = `    { "id": ${i}, "text": "${words()}" },\n`;
      else if (e === 'js') t = `export function ${WORDS_EN[i % WORDS_EN.length]}${i}() { return '${words()}'; }\n`;
      else if (e === 'log') t = `[${String(i).padStart(7, '0')}] ${LEVELS[Math.floor(r() * LEVELS.length)]} ${words()}\n`;
      else if (e === 'toml') t = (i % 5 === 1 ? `\n[${WORDS_EN[i % WORDS_EN.length]}]\n` : '') + `${WORDS_EN[(i * 7) % WORDS_EN.length]}_${i} = ${i % 3 ? i * 10 : '"' + words() + '"'}\n`;
      else t = (i % 6 === 0 ? `\n## ${words()}\n\n` : '') + words() + '.\n';
      parts.push(t); len += t.length;
    }
    const b = enc.encode(parts.join(''));
    return b.length > n.size ? b.slice(0, n.size) : b;
  }

  seedFs();

  // путь записи, как его отдаёт модуль файлов (рабочая папка — путь ОС от корня) или null
  function pathOf(id) {
    const parts = [];
    for (let n = byId.get(id); n; n = n.parent ? byId.get(n.parent) : null) parts.unshift(n.name);
    return parts.length ? parts.join('/') : null;
  }

  return {
    step, stateI, stateP, list, read, readText, writeText, pathOf,
    // «Правка снаружи» для стенда: файл меняет кто-то другой (агент)
    debugTouch: (id) => { const n = byId.get(id); if (n && n.kind === 'f') touch(n); return !!n; },
    debug: () => ({ entries: byId.size, included: included.size, used, budget, cut: more.size > 0, roots: roots.map((r) => r.name) }),
    debugById: () => byId,
    debugIncluded: () => ({ included, more, used }),
    debugMountDisk: () => { if (!diskMounted) mountDisk(); },
    debugShownName: shownName,
  };
}

// содержимое поддельного файла — от зерна (core/rng.js): тот же файл — те же байты
function seeded(seed) {
  const r = createRng(seed);
  return () => r.next();
}

// Демонстрационный README: заголовки, список, таблица, код, картинка из дерева и ссылки (на файл, на якорь, наружу).
const README = `# intergentum-demo

Рабочая папка демо-стенда. Файлы здесь правят агенты — и вы, во вкладке файла.

![Логотип](assets/logo.svg)

![Постер на 30 МБ — не грузится](assets/poster-huge.png)

## Что внутри

- \`src/\` — код
- \`docs/\` — документация, см. [архитектуру](docs/ARCHITECTURE.md)
- \`data/\` — тысячи CSV
- \`logs/\` — большие логи

## Таблица

| Модуль | Файлов |
|---|---|
| files | 12 |
| gui | 7 |

## Код

\`\`\`js
export function hello() { return 'привет'; }
\`\`\`

Подробнее — [ниже](#ссылки) и на [сайте](https://example.org).

## Ссылки

- [ ] проверить сохранение
- [x] открыть файл
`;
