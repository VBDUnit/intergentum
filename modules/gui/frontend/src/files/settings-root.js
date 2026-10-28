// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* КОРЕНЬ «НАСТРОЙКИ» в дереве файлов.

   Файлы настроек ядра и модулей лежат в папках модулей и почти все называются settings.toml. Модуль gui отдаёт их
   командой settings_list одним корнем — для дерева, вкладок и редактора это обычные записи файлов, только с ролью
   («настройки модуля X»: по ней реестр видов выбирает вид), подписью на языках интерфейса (title) и настоящим путём.

   Порядок: сначала ядро (его файлы — как пришли), потом модули по подписи на языке интерфейса.

   Свежесть: модуль файлов за этими файлами не следит (они вне его корней), правок о них в кадрах нет. Пока модуль gui не
   присылает их сам (вопрос к бекенду, §4), список переспрашивается раз в POLL_MS, пока страница видна. Затереть чужую
   правку нельзя и так: запись — изменениями, тул кладёт их на свежие настройки.

   createSettingsRoot({ commands, onChange }) → { roots(), isRoot(id), has(id), entriesOf(id), entries(), refresh(), destroy() } */

import { INTENT } from '../link/commands.js';
import { Lang } from '../core/lang/index.js';

const POLL_MS = 4000;

const pick = (title, fallback) => {
  if (!title) return fallback;
  if (typeof title === 'string') return title;
  return title[Lang.current()] || title.en || Object.values(title)[0] || fallback;
};
const collator = () => new Intl.Collator(Lang.current() || undefined, { numeric: true, sensitivity: 'base' });

/* Ответ settings_list модуля gui (протокол, §5): { files: [{ name, kind: 'kernel' | 'module', pending, icon, icon_type }],
   read, write } — корня и записей дерева в нём нет: собираются здесь. id файла — «settings:<имя>», подпись — имя
   (подписи модулей на языках придут вместе с чтением настроек), доступ — право на чтение настроек у GUI-активности,
   writable — право на запись.
   Ответ уже в форме дерева ({ root, files: [записи] }) — как есть. */
const ROOT_ID = 'settings';
function normalize(v) {
  if (v.root) return v;
  const files = (v.files || []).map((f) => ({
    id: 'settings:' + f.name, parent: ROOT_ID, kind: 'f', name: f.name, size: 0, ctime: 0, mtime: 0, flags: 0,
    role: { kind: 'settings', of: f.kind === 'kernel' ? 'kernel' : f.name, name: f.name },
    title: f.title || f.name, path: f.path || null, pending: !!f.pending, access: v.read !== false, writable: v.write !== false,
    icon: f.icon || null, icon_type: f.icon_type || null,
  }));
  return { root: { id: ROOT_ID, name: 'settings' }, files };
}

export function createSettingsRoot({ commands, onChange }) {
  let root = null, list = [], busy = false, alive = true, sig = '';

  async function refresh() {
    if (busy || !alive) return;
    busy = true;
    let r = null;
    try { r = await commands.send(INTENT.SETTINGS_LIST, {}); } catch (e) { r = null; }
    busy = false;
    if (!alive) return;
    if (!r || r.status !== 'done' || !r.value) return;    // бекенд не умеет — корня нет, дерево как было
    const v = normalize(r.value);
    const nroot = { id: v.root.id, parent: null, kind: 's', name: v.root.name || 'settings', size: 0, mtime: 0, flags: 0, dir: true, more: 0 };
    const nlist = (v.files || []).map((f) => ({ ...f, dir: false, more: 0 }));
    const nsig = nroot.id + '|' + nlist.map((f) => `${f.id}:${f.mtime}:${f.size}:${f.pending ? 1 : 0}:${f.access ? 1 : 0}:${f.writable ? 1 : 0}`).join(',');
    if (nsig === sig) return;
    sig = nsig; root = nroot; list = nlist;
    onChange();
  }

  function sorted() {
    const c = collator();
    const kernel = list.filter((f) => f.role && f.role.of === 'kernel');
    const mods = list.filter((f) => !(f.role && f.role.of === 'kernel')).sort((a, b) => c.compare(pick(a.title, a.name), pick(b.title, b.name)));
    return [...kernel, ...mods].map((f, i) => ({ ...f, order: i }));
  }

  const timer = setInterval(() => { if (typeof document === 'undefined' || document.visibilityState !== 'hidden') refresh(); }, POLL_MS);
  refresh();

  return {
    roots: () => (root ? [root] : []),
    isRoot: (id) => !!root && root.id === id,
    has: (id) => !!root && (root.id === id || list.some((f) => f.id === id)),
    entriesOf: (id) => (root && root.id === id ? { entries: sorted(), more: 0, loading: false, error: null, unknown: false } : null),
    entries: () => (root ? [root, ...list] : []),
    refresh,
    destroy() { alive = false; clearInterval(timer); },
  };
}

export const settingsTitle = pick;
