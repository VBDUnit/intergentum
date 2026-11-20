// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ДЕРЕВО ФАЙЛОВ В ГЛАВНОМ ПОТОКЕ — слепок из кадров + живое уточнение через бекенд.

   Слепок (зеркало, mirror.files): корни и содержимое раскрытых папок — то, что модуль файлов положил в кадр (под
   бюджетом: имена до 512 символов, у папок «ещё N»). Подписка на папки — набором раскрытых видимых (mirror.fsWatch).

   Живой режим (не перемотка): уточняем ровно то, что человек смотрит, — содержимое корней сразу, раскрытой папки — при
   раскрытии (fs_list у тула gui): имена целиком, все записи. Пока ответа нет — слепок. P-кадр тронул уточнённую папку —
   правка из слепка видна сразу, папка переспрашивается (пачкой, REFRESH_MS) — но одна папка не чаще раза в
   REFINE_COOLDOWN_MS: уточнение — вызовы тулов модуля файлов лентой GUI, а файл, который растёт без остановки (архиватор
   пишет zip), трогает папку каждым кадром (Б-37). Между уточнениями правки видны из слепка. Папка вне бюджета (её нет в слепке) —
   уточняется только при раскрытии: правок о ней кадры не несут.

   Слепок (live = false): только кадр; «ещё N» и «…» как есть, файлы не открываются, уточнений нет. Включает его окно,
   пока показывает мир модуля вместо живого (app/main.js по app/world-view.js): дерево тогда — из кадров модуля, а
   уточнения (fs_list) окно на это время отклоняет само.

   Раскрытые папки помнятся в браузере (по пути корня: id записей стабильны, пока живёт модуль файлов).

   API: entriesOf(id) → { entries, more, loading, error } | null; roots(); isOpen(id); toggle(id); open(id);
   entry(id) → запись | null (из любой известной папки); learn(кортежи) — пополнить справочник; live; setLive(on, at?); watch(fn) → снять; destroy().

   Корень «Настройки» (settings-root.js) — ещё один корень после корней из кадров: его отдаёт модуль gui
   (settings_list), а не модуль файлов, поэтому подписки кадров и уточнения fs_list его не касаются. */

import { INTENT } from '../link/commands.js';
import { NOTICE } from '../stream/command/schema.js';
import { createSettingsRoot } from './settings-root.js';
import { loadValue, saveValue } from '../core/local-store.js';

const KEY = 'fmaos.files.open';
const REFRESH_MS = 200;
const REFINE_COOLDOWN_MS = 2000;
const DIR_KINDS = new Set(['d', 'w', 'v']);

function readOpen() { const v = loadValue(KEY, null); return v && typeof v === 'object' && !Array.isArray(v) ? v : {}; }
function writeOpen(v) { saveValue(KEY, v); }

// запись кадра (объект из воркера) или ответа fs_list (кортеж) → одна форма
// запечатанная папка (флаг 8, описание папки) — не раскрывается; свой значок приходит только в слепке кадров
const SEALED = 8;
// Строка листинга без номера записи (письмо сессии модуля файлов 04.11): файл на диске есть, а модель дерева о нём ещё не
// знает (номер дают события наблюдателя). Не выбрасываем — показываем «призраком»: подписан, не открывается и не
// раскрывается (access: false), id — строка, а не номер модуля файлов.
const fromTuple = (e) => {
  const ghost = typeof e[0] !== 'number';
  return { id: ghost ? `ghost:${e[1]}:${e[3]}` : e[0], parent: e[1], kind: e[2], name: e[3], size: e[4], ctime: e[5], mtime: e[6],
    flags: e[7], more: 0, dir: !ghost && DIR_KINDS.has(e[2]) && !((e[7] | 0) & SEALED), sealed: ((e[7] | 0) & SEALED) !== 0,
    ...(ghost ? { ghost: true, access: false } : {}) };
};

export function createFilesState(mirror, commands) {
  const M = mirror.files;
  const open = new Set();            // id раскрытых папок (корни раскрыты по умолчанию — см. rootKey)
  const closedRoots = new Set();     // корни, которые человек свернул
  const liveLists = new Map();       // id папки → { entries, at } — ответ fs_list
  const pending = new Set();         // id папок, по которым fs_list в пути
  const errors = new Map();          // id папки → причина отказа
  const stale = new Set();           // уточнённые папки, тронутые кадром — переспросить
  const askedAt = new Map();         // id папки → когда последний раз уточняли (performance.now) — кулдаун
  const known = new Map();           // id → запись (из слепка и уточнений) — для вкладки файла и подписей
  const watchers = new Set();
  let live = true, at = null, timer = 0, saved = readOpen(), lastWatch = '';
  // Уточнения у бекенда нет (ответ unavailable — возможность ещё не сделана): дерево — слепок из кадров, это не ошибка
  // и не повод спрашивать снова. Снова спросить — с новым миром (I-кадр: бекенд мог смениться).
  let refineOff = false;

  const emit = () => { for (const fn of watchers) fn(); };
  const rootKey = () => (M.roots[0] ? M.roots[0].name : '');

  function remember(list) { for (const e of list) known.set(e.id, e); }

  const extra = createSettingsRoot({ commands, onChange: () => { remember(extra.entries()); emit(); } });
  const allRoots = () => { const x = extra.roots(); return x.length ? [...M.roots, ...x] : M.roots; };

  // цель тулов настроек по записи корня «Настройки»: имя модуля или kernel
  const settingsTarget = (id) => {
    const e = known.get(id);
    if (e && e.role && e.role.kind === 'settings') return e.role.name;
    return String(id).replace(/^settings:/, '');
  };
  const extraOpen = new Set();       // корень «Настройки» по умолчанию свёрнут: раскрыл — помним
  function isOpen(id) {
    if (extra.isRoot(id)) return extraOpen.has(id);
    const r = allRoots().find((x) => x.id === id);
    if (r) return !closedRoots.has(id);
    return open.has(id);
  }

  // Уточнение (fs_list) значков папок не несёт: значок из описания папки — только в слепке кадров, берём оттуда
  // Уточнение (листинг тулами модуля файлов) не знает того, что знает только кадр: свой значок папки и «запечатана»
  // (описание папки) — берём у той же записи слепка.
  function withLooks(entries, snap) {
    if (!snap || !snap.entries.some((e) => e.icon || e.sealed)) return entries;
    const known = new Map();
    for (const e of snap.entries) if (e.icon || e.sealed) known.set(e.id, e);
    return entries.map((e) => {
      const x = known.get(e.id);
      if (!x) return e;
      let out = e;
      if (x.icon && !e.icon) out = { ...out, icon: x.icon, icon_type: x.icon_type };
      if (x.sealed && !e.sealed) out = { ...out, sealed: true, dir: false, flags: (e.flags | 0) | SEALED };
      return out;
    });
  }
  // Живой ответ и слепок вместе (письмо сессии модуля файлов 04.11): запись, которая есть в кадре папки и которой нет в
  // ответе, видна, пока следующее уточнение не скажет иначе (ответ мог быть снят до её появления); «призрак» ответа,
  // который кадр уже знает по имени, — уступает записи кадра.
  function merged(liveEntries, snap) {
    if (!snap) return liveEntries;
    const ids = new Set(liveEntries.map((e) => e.id)), names = new Set(snap.entries.map((e) => e.name));
    const out = liveEntries.filter((e) => !(e.ghost && names.has(e.name)));
    for (const e of snap.entries) if (!ids.has(e.id)) out.push(e);
    return out;
  }
  function entriesOf(id) {
    const ex = extra.entriesOf(id);
    if (ex) return ex;
    const snap = M.dirs.get(id) || null;
    const L = live ? liveLists.get(id) : null;
    if (!snap && !L) return { entries: [], more: 0, loading: live && pending.has(id), error: errors.get(id) || null, unknown: true };
    const entries = L ? withLooks(merged(L.entries, snap), snap) : snap.entries;
    return { entries, more: L ? 0 : snap.more, loading: live && pending.has(id) && !L, error: errors.get(id) || null, unknown: false };
  }

  // --- уточнение ---
  async function refine(id) {
    if (!live || refineOff || pending.has(id)) return;
    pending.add(id);
    stale.delete(id);
    askedAt.set(id, performance.now());
    const r = await commands.send(INTENT.FS_LIST, { id });
    pending.delete(id);
    if (!live) return;
    if (r.status === 'done' && r.value) {
      const entries = (r.value.entries || []).map(fromTuple);
      remember(entries.filter((e) => !e.ghost));
      liveLists.set(id, { entries, at: performance.now() });
      errors.delete(id);
    } else if (r.reason === 'unavailable') {
      refineOff = true;
      liveLists.delete(id);
      stale.clear();
    } else {
      liveLists.delete(id);
      errors.set(id, r.reason || r.status);
    }
    if (stale.has(id)) schedule();                    // пока спрашивали, кадр тронул её ещё раз
    emit();
  }
  // Переспросить тронутые папки пачкой; папку, которую уточняли недавно, — когда выйдет её кулдаун (Б-37)
  function schedule(delay = REFRESH_MS) {
    if (timer) return;
    timer = setTimeout(() => {
      timer = 0;
      const now = performance.now(), shown = visibleOpen();
      let next = Infinity;
      for (const id of [...stale]) {
        if (!shown.has(id)) { stale.delete(id); liveLists.delete(id); continue; }
        const wait = (askedAt.get(id) ?? -Infinity) + REFINE_COOLDOWN_MS - now;
        if (wait > 0) next = Math.min(next, wait);
        else refine(id);
      }
      if (next !== Infinity) schedule(Math.max(REFRESH_MS, next));
    }, delay);
  }

  // раскрытые папки, чьи предки тоже раскрыты (их и показываем, на них и подписка)
  function visibleOpen() {
    const out = new Set();
    (function walk(list) {
      for (const e of list) {
        if (!e.dir || !isOpen(e.id)) continue;
        out.add(e.id);
        walk(entriesOf(e.id).entries);
      }
    })(M.roots);
    return out;
  }
  function syncWatch() {
    const ids = [...visibleOpen()].sort((a, b) => a - b);
    const sig = ids.join(',');
    if (sig === lastWatch) return;
    lastWatch = sig;
    mirror.fsWatch(ids);
    if (live) for (const id of ids) if (!liveLists.has(id) && !pending.has(id)) refine(id);
  }

  function save() {
    const k = rootKey();
    if (!k) return;
    saved[k] = { open: [...open], closedRoots: [...closedRoots], extraOpen: [...extraOpen] };
    writeOpen(saved);
  }
  function restore() {
    const k = rootKey(), v = k && saved[k];
    open.clear(); closedRoots.clear(); extraOpen.clear();
    if (v) { for (const id of v.open || []) open.add(id); for (const id of v.closedRoots || []) closedRoots.add(id); for (const id of v.extraOpen || []) extraOpen.add(id); }
  }

  function toggle(id) {
    if (extra.isRoot(id)) { if (extraOpen.has(id)) extraOpen.delete(id); else { extraOpen.add(id); extra.refresh(); } save(); emit(); return; }
    const r = allRoots().some((x) => x.id === id);
    if (r) { if (closedRoots.has(id)) closedRoots.delete(id); else closedRoots.add(id); }
    else if (open.has(id)) { open.delete(id); liveLists.delete(id); errors.delete(id); }
    else open.add(id);
    save(); syncWatch(); emit();
  }

  let rootSig = '';
  const off = mirror.watch((ch) => {
    const f = ch.fs;
    if (!f) return;
    if (f.reset) { liveLists.clear(); errors.clear(); stale.clear(); refineOff = false; }
    if (f.roots) {
      remember(M.roots);
      const sig = rootKey();
      if (sig !== rootSig) { rootSig = sig; restore(); }
    }
    for (const id of f.dirs) {
      const d = M.dirs.get(id);
      if (d) remember(d.entries);
      // уточнённая или уточняемая: кадр, пришедший, пока ответ в пути, ответ уже не учтёт — переспросить после него
      if (live && (liveLists.has(id) || pending.has(id))) { stale.add(id); schedule(); }
    }
    for (const id of f.gone) { if (!liveLists.has(id)) errors.delete(id); }
    syncWatch();
    emit();
  });

  return {
    get roots() { return allRoots(); },
    get live() { return live; },
    get at() { return at; },
    get budget() { return { budget: M.budget, used: M.used, cut: M.cut }; },
    entriesOf, isOpen, toggle,
    open(id) { if (!isOpen(id)) toggle(id); },
    entry(id) { return known.get(id) || null; },
    // Текст файла — тулами модуля файлов (fs_read_text / fs_write_text).
    readText(id, limit) { return commands.send(INTENT.FS_READ_TEXT, { id, limit }); },
    writeText(args) { return commands.send(INTENT.FS_WRITE_TEXT, args); },
    // Настройки ядра и модулей — копией, не текстом (канон v26.131): тулы настроек лентой GUI-активности. target —
    // имя модуля или kernel (по записи корня «Настройки»)
    readSettings(id) { return commands.send(INTENT.READ_SETTINGS, { target: settingsTarget(id) }); },
    writeSettings(id, changes, entityChanges = []) {
      return commands.send(INTENT.WRITE_SETTINGS, { target: settingsTarget(id), changes,
        ...(entityChanges.length ? { entity_changes: entityChanges } : {}) });
    },
    watchSettings(id, fn) {
      return mirror.listen('notice', ({ kind, value }) => {
        if (kind === NOTICE.SETTINGS_CHANGED && value?.target === settingsTarget(id)) fn();
      });
    },
    writeSecret(id, field, value) { return commands.send(INTENT.WRITE_SECRET_SETTING, { target: settingsTarget(id), field, value }); },
    // Файлы настроек (корень «Настройки»): все и файл модуля по имени
    settingsFiles() { return extra.entries().filter((e) => !e.dir); },
    settingsFileOf(module) { return extra.entries().find((e) => e.role && e.role.of === 'module' && e.role.name === module) || null; },
    /* Записи, которые узнал кто-то ещё (ответ fs_list в обход дерева: ссылки md) — в справочник entry(). */
    learn(tuples) { remember(tuples.map(fromTuple)); },
    /* Слепок: live = false — только кадр, уточнений нет; at — момент слепка (мс) или null (не известен). Отказы
       уточнений чистятся в обе стороны: при входе — старые живые, при выходе — те, что пришли, пока окно не было
       живым (отказ мог обогнать смену режима); раскрытые папки уточняются заново (syncWatch). */
    setLive(on, when = null) {
      live = !!on; at = live ? null : when;
      liveLists.clear(); pending.clear(); stale.clear(); errors.clear();
      lastWatch = ''; syncWatch(); emit();
    },
    watch(fn) { watchers.add(fn); return () => watchers.delete(fn); },
    /* Переспросить корень «Настройки» (после своей записи, при показе вкладки настроек). */
    refreshSettings() { extra.refresh(); },
    destroy() { off(); clearTimeout(timer); extra.destroy(); watchers.clear(); },
  };
}
