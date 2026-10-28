// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* МОДЕЛЬ ФОРМЫ НАСТРОЕК из текста settings.toml.

   buildModel(text) → { ok: true, page, fields, errors } | { ok: false, error: { line, col, message } }

   Разметка #@ — комментарии над строкой; блок — строки #@ подряд (обычные комментарии между ними пропускаются, пустая
   строка обрывает). Блок относится:
     - к следующей строке-ключу или заголовку секции, если между ними нет пустой строки;
     - к модулю целиком — первый блок файла, отделённый пустой строкой, до первого ключа и секции (шапка);
     - «про запас» — блок с key = "путь", стоящий особняком: ключ, которого в файле нет.
   Тело блока — TOML; ошибка в нём не мешает форме (поле без разметки, ошибка — в errors и у поля).

   Дерево страницы:
     page:     { kind: 'page', title, help, tabs: [{ id, title }], children, mk — вся разметка шапки }
     section:  { kind: 'section', path, title, help, tab, collapsed, advanced, kernel, header: item | null, children }
     entities: { kind: 'entities', path, aot, title, help, item, label, template: { поле: разметка }, unique,
                 header: item | null, entities: [{ name, index, header, from, to, fields }] }
     field:    { kind: 'field', path, key, mk (разметка), type, value, node (значение в тексте) | null, kv | null,
                 def (умолчание) | undefined, changed, title, help, section }
   Подпись (title, help, item…) — как в разметке: строка или { ru, en }; у секций ядра — { ref: ключ текста }.

   Тип поля: mk.type → иначе values → enum → иначе по умолчанию или значению (bool, int, float, string, text — если
   есть перевод строки, list — массив простых, raw — таблица и массив таблиц). Чистые функции, без DOM и языка. */

import { parse } from './toml-cst.js';

// секции, которые читает ядро (навык modules §7): модулю не отдаются; разметку к ним знает GUI
export const KERNEL_SECTIONS = new Set(['module', 'tool_timeouts']);
export const KERNEL_MK = {
  module: { title: { ref: 'settingsForm.k.module' }, collapsed: true, kernel: true },
  'module.name': { title: { ref: 'settingsForm.k.name' }, readonly: true },
  'module.priority': { title: { ref: 'settingsForm.k.priority' }, help: { ref: 'settingsForm.k.priorityHelp' }, type: 'int' },
  'module.disabled': { title: { ref: 'settingsForm.k.disabled' }, type: 'bool', default: false },
  'module.requires_modules': { title: { ref: 'settingsForm.k.requires' }, type: 'list', default: [] },
  'module.hash_include': { title: { ref: 'settingsForm.k.hashInclude' }, type: 'list', advanced: true },
  'module.hash_exclude': { title: { ref: 'settingsForm.k.hashExclude' }, type: 'list', advanced: true },
  tool_timeouts: { title: { ref: 'settingsForm.k.toolTimeouts' }, help: { ref: 'settingsForm.k.toolTimeoutsHelp' }, collapsed: true, kernel: true },
};

const isMarkup = (it) => it.type === 'comment' && it.own && it.text.startsWith('#@');
const markupLine = (text) => text.slice(2).replace(/^ /, '');

// разметка: блоки и к чему они относятся
function collectMarkup(items) {
  const byItem = new Map();      // item (kv | table) → { mk, error }
  const spare = [];              // [{ mk, error }] — «про запас» (key = …)
  let header = null;
  const errors = [];
  let block = [], seenStmt = false, firstBlock = true;
  const flush = (target) => {
    if (!block.length) return;
    const body = block.map((c) => markupLine(c.text)).join('\n');
    const r = parse(body);
    const at = block[0].line;
    const rec = r.ok ? { mk: r.data, line: at } : { mk: {}, line: at, error: { line: at + r.error.line - 1, code: r.error.code, params: r.error.params, message: r.error.message } };
    rec.from = block[0].from; rec.to = block[block.length - 1].to;
    rec.keyItem = block.find((c) => /^key\s*=/.test(markupLine(c.text))) || null;
    if (rec.error) errors.push(rec.error);
    if (target) byItem.set(target, rec);
    else if (rec.mk.key) spare.push(rec);
    else if (!seenStmt && firstBlock) header = rec;
    else errors.push({ line: at, code: 'markup_orphan', message: 'markup_orphan' });
    firstBlock = false;
    block = [];
  };
  for (const it of items) {
    if (isMarkup(it)) { block.push(it); continue; }
    if (it.type === 'comment') continue;                       // обычный комментарий блока не рвёт
    if (it.type === 'blank') { flush(null); continue; }
    flush(it);
    seenStmt = true;
    firstBlock = false;
  }
  flush(null);
  return { byItem, spare, header, errors };
}

const typeOf = (v) => {
  if (typeof v === 'boolean') return 'bool';
  if (typeof v === 'number') return Number.isInteger(v) ? 'int' : 'float';
  if (typeof v === 'string') return v.includes('\n') ? 'text' : 'string';
  if (Array.isArray(v)) return v.every((x) => x === null || typeof x !== 'object') ? 'list' : 'raw';
  if (v && typeof v === 'object') return 'raw';
  return 'string';
};
export function inferType(mk, node, val) {
  if (mk.type) return mk.type;
  if (Array.isArray(mk.values)) return 'enum';
  if (mk.default !== undefined) {
    if (node && node.kind === 'float' && typeof mk.default === 'number') return 'float';
    return typeOf(mk.default);
  }
  if (node) {
    if (node.kind === 'float') return 'float';
    if (node.kind === 'datetime') return 'string';
  }
  return val === undefined ? 'string' : typeOf(val);
}

const same = (a, b) => {
  if (a === b) return true;
  if (typeof a === 'number' && typeof b === 'number') return a === b || (Number.isNaN(a) && Number.isNaN(b));
  if (Array.isArray(a) && Array.isArray(b)) return a.length === b.length && a.every((x, i) => same(x, b[i]));
  if (a && b && typeof a === 'object' && typeof b === 'object') {
    const ka = Object.keys(a), kb = Object.keys(b);
    return ka.length === kb.length && ka.every((k) => same(a[k], b[k]));
  }
  return false;
};
export const sameValue = same;

const keyStr = (path) => path.join('.');

export function buildModel(text) {
  const r = parse(text);
  if (!r.ok) return { ok: false, error: r.error };
  const { items, data } = r;
  const { byItem, spare, header, errors } = collectMarkup(items);
  const fields = new Map();           // 'a.b' → field (поля вне сущностей)

  const page = { kind: 'page', title: null, help: null, tabs: [], children: [], mk: header ? header.mk : {} };
  if (header) {
    const h = header.mk;
    page.title = h.title || null; page.help = h.help || null;
    if (Array.isArray(h.tabs)) page.tabs = h.tabs.filter((x) => x && x.id).map((x) => ({ id: String(x.id), title: x.title || { ru: x.ru, en: x.en } }));
  }

  // секции по заголовкам; корень — ключи до первого заголовка
  const root = { kind: 'section', path: [], title: null, help: null, tab: null, collapsed: false, advanced: false, kernel: false, header: null, children: [], root: true };
  const sections = new Map([['', root]]);
  const entitySets = new Map();       // 'a.b' → набор
  let cur = root, curEntity = null;

  // «про запас» с наборами сущностей — по пути (массив таблиц мог появиться в файле позже разметки)
  const spareSets = new Map();
  for (const rec of spare) if (rec.mk.type === 'entities') spareSets.set(String(rec.mk.key), rec);
  function sectionFor(path) {
    const k = keyStr(path);
    if (sections.has(k)) return sections.get(k);
    const s = { kind: 'section', path, title: null, help: null, tab: null, collapsed: false, advanced: false, kernel: KERNEL_SECTIONS.has(path[0]), header: null, children: [] };
    const km = KERNEL_MK[k];
    if (km) Object.assign(s, { title: km.title, help: km.help || null, collapsed: !!km.collapsed });
    sections.set(k, s);
    // родитель — ближайшая известная секция по префиксу (или корень)
    let parent = root;
    for (let n = path.length - 1; n > 0; n--) { const p = sections.get(keyStr(path.slice(0, n))); if (p) { parent = p; break; } }
    parent.children.push(s);
    return s;
  }
  function applySectionMk(s, rec) {
    const m = rec.mk;
    if (m.title) s.title = m.title;
    if (m.help) s.help = m.help;
    if (m.tab) s.tab = String(m.tab);
    if (m.collapsed) s.collapsed = true;
    if (m.advanced) s.advanced = true;
    if (m.order != null) s.order = m.order;
    if (rec.error) s.markupError = rec.error;
  }
  function entitySetFor(path, aot, rec, parent) {
    const k = keyStr(path);
    let set = entitySets.get(k);
    if (set) return set;
    const m = rec ? rec.mk : {};
    set = { kind: 'entities', path, aot, title: m.title || null, help: m.help || null, item: m.item || null, label: m.label || null,
      template: m.template || {}, unique: m.unique || null, def: m.default, tab: m.tab ? String(m.tab) : null, header: null, entities: [] };
    entitySets.set(k, set);
    parent.children.push(set);
    return set;
  }
  // сущность — из какого набора таблица path (именованная [набор.имя] или элемент [[набор]])
  const namedSetOf = (path) => (path.length > 1 ? entitySets.get(keyStr(path.slice(0, -1))) : null);

  function makeField(path, keyParts, node, kv, rec, section, entity, set) {
    const k = keyStr(path);
    let mk = rec ? rec.mk : {};
    if (!rec || !Object.keys(mk).length) mk = (set && set.template[keyParts[keyParts.length - 1]]) || KERNEL_MK[k] || mk;
    const val = node ? node.value : mk.default;
    const type = inferType(mk, node, val);
    const f = { kind: 'field', path, key: keyParts, mk, type, value: val, node: node || null, kv: kv || null, def: mk.default,
      title: mk.title || null, help: mk.help || null, section, entity: entity || null, markupError: rec && rec.error || null,
      ownMk: !!(rec && Object.keys(rec.mk).length) };
    // «изменено» — относительно умолчания ключа; у полей сущности умолчание шаблона — только для новой сущности
    f.changed = !entity && f.def !== undefined && node ? !same(node.value, f.def) : false;
    return f;
  }

  for (const it of items) {
    if (it.type === 'table') {
      const rec = byItem.get(it);
      const mk = rec ? rec.mk : {};
      curEntity = null;
      if (it.array) {
        // массив таблиц: набор сущностей, если размечен (на первом элементе) или уже известен; иначе — сырой
        const k = keyStr(it.path);
        let set = entitySets.get(k);
        if (!set && (mk.type === 'entities' || spareSets.has(k))) {
          const parent = it.path.length > 1 ? sectionFor(it.path.slice(0, -1)) : root;
          set = entitySetFor(it.path, true, mk.type === 'entities' ? rec : spareSets.get(k), parent);
        }
        if (set) {
          curEntity = { name: null, index: set.entities.length, header: it, from: it.from, to: it.to, fields: [], set };
          set.entities.push(curEntity);
          cur = null;
          continue;
        }
        cur = sectionFor(it.path); cur.aot = true; cur.header = cur.header || it;
        continue;
      }
      if (mk.type === 'entities') {
        const parent = it.path.length > 1 ? sectionFor(it.path.slice(0, -1)) : root;
        const set = entitySetFor(it.path, false, rec, parent);
        set.header = it;
        cur = null;
        continue;
      }
      const set = namedSetOf(it.path);
      if (set && !set.aot) {
        curEntity = { name: it.path[it.path.length - 1], index: set.entities.length, header: it, from: it.from, to: it.to, fields: [], set };
        set.entities.push(curEntity);
        cur = null;
        continue;
      }
      cur = sectionFor(it.path);
      cur.header = it;
      if (rec) applySectionMk(cur, rec);
      continue;
    }
    if (it.type !== 'kv') continue;
    const rec = byItem.get(it);
    if (curEntity) {
      const f = makeField(it.path, it.key, it.value, it, rec, null, curEntity, curEntity.set);
      curEntity.fields.push(f);
      curEntity.to = it.to;
      continue;
    }
    const sec = cur || root;
    const f = makeField(it.path, it.key, it.value, it, rec, sec, null, null);
    sec.children.push(f);
    fields.set(keyStr(it.path), f);
    if (sec.header || sec.root) sec.lastKv = it;
  }

  // поля сущностей: недостающие по шаблону — «нет в файле», с умолчанием шаблона
  for (const set of entitySets.values()) {
    for (const e of set.entities) {
      for (const [name, tmk] of Object.entries(set.template)) {
        if (e.fields.some((f) => f.key.length === 1 && f.key[0] === name)) continue;
        const base = set.aot ? [...set.path, String(e.index)] : [...set.path, e.name];
        e.fields.push(makeField([...base, name], [name], null, null, { mk: tmk }, null, e, set));
      }
      e.fields.sort((a, b) => order(set, a) - order(set, b));
    }
  }
  function order(set, f) { const ks = Object.keys(set.template); const i = ks.indexOf(f.key[0]); return i < 0 ? 1e6 : i; }

  // «про запас»: ключ, которого в файле нет, — поле с умолчанием в своей секции; набор сущностей без элементов
  for (const rec of spare) {
    const path = String(rec.mk.key).split('.');
    if (rec.mk.type === 'entities') {
      let set = entitySets.get(keyStr(path));
      if (!set) {
        const parent = path.length > 1 ? sectionFor(path.slice(0, -1)) : root;
        set = entitySetFor(path, rec.mk.aot !== false, rec, parent);
      }
      set.spare = rec;                      // где разметка: туда встанет первый элемент (edit.addEntity)
      continue;
    }
    if (fields.has(keyStr(path))) continue;
    const sec = path.length > 1 ? sectionFor(path.slice(0, -1)) : root;
    const f = makeField(path, [path[path.length - 1]], null, null, rec, sec, null, null);
    sec.children.push(f);
    fields.set(keyStr(path), f);
  }

  // вариант: ключ-переключатель (type = "variant", values) и секция его полей (fields = "путь"); разметка полей —
  // variants.<вариант>.<ключ> = { … } у переключателя. Поле секции без своей разметки берёт разметку выбранного
  // варианта; поля варианта, которых нет в файле, — «нет в файле» с умолчанием; лишние (от прежнего варианта) — stray
  for (const f of [...fields.values()]) {
    if (f.type !== 'variant' || !f.mk.fields) continue;
    const spath = String(f.mk.fields).split('.');
    const sec = sectionFor(spath);
    const vmk = (f.mk.variants && f.mk.variants[f.value]) || {};
    sec.variantOf = f;
    if (!sec.title) sec.title = f.title;
    f.variant = { section: sec, keys: Object.keys(vmk) };
    sec.children = sec.children.map((c) => {
      if (c.kind !== 'field' || c.ownMk || c.key.length !== 1) return c;
      const m = vmk[c.key[0]];
      const nf = makeField(c.path, c.key, c.node, c.kv, m ? { mk: m } : null, sec, null, null);
      nf.ownMk = false;
      if (!m) nf.stray = true;
      fields.set(keyStr(c.path), nf);
      return nf;
    });
    for (const [k, m] of Object.entries(vmk)) {
      if (sec.children.some((c) => c.kind === 'field' && c.key.length === 1 && c.key[0] === k)) continue;
      const nf = makeField([...spath, k], [k], null, null, { mk: m }, sec, null, null);
      nf.ownMk = false;
      sec.children.push(nf);
      fields.set(keyStr([...spath, k]), nf);
    }
  }

  // порядок секций: по файлу, order — если задан; секции ядра — в конец
  (function sortTree(s) {
    s.children.sort((a, b) => (kernelRank(a) - kernelRank(b)) || ((a.order ?? 0) - (b.order ?? 0)));
    for (const c of s.children) if (c.kind === 'section') sortTree(c);
  })(root);
  function kernelRank(x) { return x.kind === 'section' && x.kernel ? 1 : 0; }

  // вкладки: секции первого уровня по tab; без вкладок — одна страница
  page.children = root.children;
  page.root = root;
  return { ok: true, page, fields, sets: entitySets, sections, data, items, errors };
}

// подпись: { ref } — текст GUI, { ru, en } — по языку, строка — как есть; нет — запасная
export function pickTitle(title, lang, fallback) {
  if (!title) return fallback;
  if (typeof title === 'string') return title;
  if (title.ref) return null;                     // текст GUI — разрешает вид (t)
  return title[lang] || title.en || Object.values(title).find((x) => typeof x === 'string') || fallback;
}
