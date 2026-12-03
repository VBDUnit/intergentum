// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* МОДЕЛЬ ФОРМЫ НАСТРОЕК из копии настроек (канон v26.131–v26.133: окно строит форму по объекту, не по тексту файла).

   Копию отдаёт команда read_settings модуля gui (тул read_settings с full = true лентой GUI-активности):
     { target, changed_since_start, header, sections: [{ path, markup }],
       settings: [{ key, path, markup, value, default, changed, apply?, secrets? } | { key, path, markup, secret, secret_set }] }
   — в порядке файла. Разметку к ключам уже приложило ядро; здесь её только раскладывают по дереву страницы.

   Поверх копии — ЧЕРНОВИК человека: Map ключ → значение (RESET — вернуть умолчание). Набор сущностей правится целиком:
   ключ набора → новое значение набора (словарь или массив).

   buildObjectModel(answer, draft?) → модель той же формы, что buildModel (model.js), — рендерер (form-render.js) один:
     { ok: true, page, fields, sets, sections, data, errors: [] }
   У поля сверх обычного: k — ключ настройки (строка, как в ответе тула), у поля сущности — set (набор) и fieldName.
   Чистые функции, без DOM и языка. */

import { inferType, sameValue, KERNEL_SECTIONS, KERNEL_MK } from './model.js';
import { literal } from './edit.js';

export const RESET = Symbol('settings.reset');
export const ENTITY_ROWS = Symbol('settings.entity_rows');
export const ENTITY_EDIT = Symbol('settings.entity_edit');
const SECRET_SHOWN = '•';          // «задан» для контрола секрета (значение не показывается никогда)

const pathKey = (path) => path.join('\u0000');
const hasMarkup = (mk) => !!mk && Object.keys(mk).length > 0;
const childrenOf = (mk) => Array.isArray(mk?.children) ? mk.children : [];

// ключ строкой по пути (часть с точкой — в двойных кавычках), как в ответе тула
export function dottedKey(path) {
  return path.map(String).map((part) => /[."]/.test(part) || part.trim() !== part
    ? '"' + part.replaceAll('"', '""') + '"' : part).join('.');
}

const nameOrder = new Intl.Collator('und', { numeric: true, sensitivity: 'base' });
const clone = (v) => (v === undefined ? v : JSON.parse(JSON.stringify(v)));
const nodeOf = (value) => (value === null || value === undefined ? null
  : { raw: literal(value, typeof value === 'number' && !Number.isInteger(value) ? 'float' : ''), kind: typeof value === 'number' && !Number.isInteger(value) ? 'float' : typeof value });

// значение ключа с черновиком: { value, changed, drafted }
export function effectiveOf(entry, draft) {
  if (draft && draft.has(entry.key)) {
    const d = draft.get(entry.key);
    if (d === RESET) return { value: clone(entry.default), changed: false, drafted: true };
    const value = d?.[ENTITY_ROWS] ? d.value : d;
    return { value, changed: entry.default == null || !sameValue(value, entry.default), drafted: true };
  }
  return { value: entry.value, changed: !!entry.changed, drafted: false };
}

function assign(tree, path, value) {
  const put = (owner, key, item) => Object.defineProperty(owner, key,
    { value: item, writable: true, enumerable: true, configurable: true });
  let node = tree;
  for (let i = 0; i < path.length - 1; i++) {
    const p = path[i];
    if (!Object.hasOwn(node, p) || !node[p] || typeof node[p] !== 'object' || Array.isArray(node[p])) put(node, p, {});
    node = node[p];
  }
  put(node, path[path.length - 1], value);
}

export function buildObjectModel(answer, draft = new Map()) {
  if (!answer || !Array.isArray(answer.settings)) return { ok: false, error: { line: 0, code: 'no_settings', message: 'no settings' } };
  const header = answer.header || {};
  const page = { kind: 'page', title: header.title || null, help: header.help || null, tabs: [], children: [], mk: header };
  if (Array.isArray(header.tabs)) {
    page.tabs = header.tabs.filter((x) => x && x.id).map((x) => ({ id: String(x.id), title: x.title || { ru: x.ru, en: x.en } }));
  }

  const root = { kind: 'section', path: [], title: null, help: null, tab: null, collapsed: false, advanced: false, kernel: false, header: null, children: [], root: true };
  const sections = new Map([['', root]]);
  const sets = new Map();                  // 'a.b' → набор сущностей
  const fields = new Map();                // 'a.b' → поле вне сущностей
  const entityFields = new Map();
  const data = {};
  const entries = new Map(answer.settings.map((e) => [e.key, e]));
  const nested = new Set(answer.settings.flatMap((e) => childrenOf(e.markup)));
  const sectionMk = new Map((answer.sections || []).map((s) => [pathKey(s.path), s.markup || {}]));
  const setPaths = answer.settings.filter((e) => e.markup && e.markup.type === 'entities').map((e) => e.path);
  const underSet = (path) => setPaths.some((sp) => path.length >= sp.length && sp.every((p, i) => path[i] === p));

  function sectionFor(path) {
    const k = pathKey(path);
    if (sections.has(k)) return sections.get(k);
    const dk = path.join('.');
    const s = { kind: 'section', path, title: null, help: null, tab: null, collapsed: false, advanced: false, kernel: KERNEL_SECTIONS.has(path[0]), header: null, children: [] };
    const km = KERNEL_MK[dk];
    if (km) Object.assign(s, { title: km.title, help: km.help || null, collapsed: !!km.collapsed });
    const m = sectionMk.get(k);
    if (m) {
      if (m.title) s.title = m.title;
      if (m.help) s.help = m.help;
      if (m.tab) s.tab = String(m.tab);
      if (m.collapsed) s.collapsed = true;
      if (m.advanced) s.advanced = true;
      if (m.order != null) s.order = m.order;
    }
    sections.set(k, s);
    // родитель — ближайшая известная секция по префиксу (или корень): промежуточных заголовков не выдумываем
    let parent = root;
    for (let n = path.length - 1; n > 0; n--) { const q = sections.get(pathKey(path.slice(0, n))); if (q) { parent = q; break; } }
    parent.children.push(s);
    return s;
  }
  // секции с разметкой — в порядке файла: перед первым ключом секции встают и все секции, что в файле выше неё
  const ordered = (answer.sections || []).filter((s) => Array.isArray(s.path) && s.path.length && !underSet(s.path));
  let next = 0;
  function sectionsUpTo(path) {
    const i = ordered.findIndex((s) => pathKey(s.path) === pathKey(path));
    if (i < 0) return;
    while (next <= i) sectionFor(ordered[next++].path);
  }
  const parentOf = (path) => {
    for (let n = path.length - 1; n > 0; n--) sectionsUpTo(path.slice(0, n));
    return path.length > 1 ? sectionFor(path.slice(0, -1)) : root;
  };

  function makeField(entry, path, mk, value, def, changed, present, section, extra) {
    const node = present ? nodeOf(value) : null;
    const type = mk.type === 'secret' ? 'secret' : inferType(mk, node, value === null ? undefined : value);
    return { kind: 'field', path, key: [path[path.length - 1]], mk, type, value, node, kv: null, def: def === null ? undefined : def,
      changed: !!changed, title: mk.title || (KERNEL_MK[path.join('.')] || {}).title || null,
      help: mk.help || (KERNEL_MK[path.join('.')] || {}).help || null, section, entity: null, markupError: null,
      ownMk: hasMarkup(mk), k: entry ? entry.key : dottedKey(path), apply: entry ? entry.apply || null : null, ...extra };
  }

  for (const entry of answer.settings) {
    const path = entry.path;
    const mk = { ...(KERNEL_MK[path.join('.')] || {}), ...(entry.markup || {}) };
    if (mk.type === 'entities') {
      const eff = effectiveOf(entry, draft);
      assign(data, path, clone(eff.value));
      if (!nested.has(entry.key)) {
        const catalog = mk.catalog ? answer.catalogs?.[mk.catalog] || { unavailable: true } : null;
        parentOf(path).children.push(entitySet(entry, mk, eff, catalog));
      }
      continue;
    }
    const parent = parentOf(path);
    if (entry.secret) {
      const f = makeField(entry, path, mk, entry.secret_set ? SECRET_SHOWN : '', '', !!entry.secret_set, true, parent, { secretSet: entry.secret_set });
      f.type = 'secret';
      parent.children.push(f);
      fields.set(path.join('.'), f);
      continue;
    }
    const eff = effectiveOf(entry, draft);
    const present = !(eff.value === null || eff.value === undefined);
    const f = makeField(entry, path, mk, present ? eff.value : entry.default ?? undefined, entry.default, eff.changed, present, parent, { drafted: eff.drafted });
    parent.children.push(f);
    fields.set(path.join('.'), f);
    if (present) assign(data, path, eff.value);
  }
  for (const edit of draft.values()) if (edit?.[ENTITY_EDIT]) assign(data, edit.path, edit.value);

  function entitySet(entry, mk, eff, catalog, rows, lineage = []) {
    const value = eff.value;
    const rules = entry.entity_write;
    const aot = Array.isArray(value) || (value == null && Array.isArray(entry.default));
    const set = { kind: 'entities', path: entry.path, aot, title: mk.title || null, help: mk.help || null, item: mk.item || null, label: mk.label || null,
      template: mk.template || {}, unique: mk.unique || null, def: mk.default, tab: mk.tab ? String(mk.tab) : null, header: null, entities: [],
      k: entry.key, value, changed: eff.changed, drafted: eff.drafted, mk, managed: !!catalog,
      status: rows?.status || (catalog?.unavailable ? { ref: 'catalogUnavailable' } : null),
      writable: rules?.writable === true, writableFields: rules?.fields || {} };
    sets.set(lineage.length ? JSON.stringify([...lineage, entry.key]) : entry.path.join('.'), set);
    const secrets = entry.secrets || {};
    const rowDraft = draft.get(entry.key);
    const rowIds = rowDraft?.[ENTITY_ROWS] ? rowDraft.ids : null;
    const retainedOwners = new Set(rowIds?.values());
    const list = rows ? (rows.rows || []).map((row) => [row.id, Object.hasOwn(value || {}, row.id) ? value[row.id] : {}, row])
      : aot ? (value || []).map((v, i) => [i, v]) : Object.entries(value || {}).map(([name, fields]) =>
        [name, fields, Object.hasOwn(catalog?.rows || {}, name) ? catalog.rows[name] : null]);
    if (mk.numbered && !aot && !catalog) list.sort(([a], [b]) => nameOrder.compare(a, b));
    list.forEach(([name, fieldsOf, record], index) => {
      const e = { name: aot ? null : name, index, header: null, fields: [], children: [], set,
        scope: {}, record, canCopy: true };
      const own = fieldsOf && typeof fieldsOf === 'object' ? fieldsOf : {};
      const readonly = Object.hasOwn(rules?.readonly || {}, name) ? rules.readonly[name] : [];
      const names = [...Object.keys(set.template), ...Object.keys(own).filter((n) => !Object.hasOwn(set.template, n))];
      for (const fname of names) {
        const markup = Object.hasOwn(set.template, fname) ? set.template[fname] : {};
        const writable = set.writable && !readonly.includes(fname) &&
          (Object.hasOwn(set.writableFields, fname) ? set.writableFields[fname] === true : rules.other_fields === true);
        const tmk = writable ? markup : { ...markup, readonly: true };
        if (!writable && Object.hasOwn(own, fname)) e.canCopy = false;
        const path = [...entry.path, aot ? String(index) : name, fname];
        const secretKey = dottedKey([name, fname]);
        let f;
        if (tmk.type === 'secret' || Object.hasOwn(secrets, secretKey)) {
          const owner = rowIds?.get(name) ?? name;
          const fresh = typeof owner === 'symbol';
          const sourceKey = fresh ? null : dottedKey([owner, fname]);
          const isSet = !fresh && secrets[sourceKey];
          // A pending rename still owns the original credential until the move is saved.
          const newOwner = fresh && tmk.save_with_entity && !retainedOwners.has(name) ? owner : null;
          f = makeField(null, path, tmk, isSet ? SECRET_SHOWN : '', '', !!isSet, true, null, { newOwner, destination: own[tmk.bind_origin], secretSet: isSet ?? null, binding: fresh ? undefined : entry.bindings?.[sourceKey],
            unsavedEntity: !Object.hasOwn(entry.value || {}, name) ||
              (tmk.bind_origin && own[tmk.bind_origin] !== entry.value?.[name]?.[tmk.bind_origin]) ||
              owner !== name });
          f.type = 'secret';
        } else {
          const present = Object.hasOwn(own, fname);
          const saved = present ? own[fname] : tmk.default;
          const edit = draft.get(dottedKey(path));
          const fieldDrafted = !!edit?.[ENTITY_EDIT];
          const current = fieldDrafted ? edit.value : saved;
          const sparse = !!catalog && !aot && !tmk.readonly && tmk.default !== undefined;
          f = makeField(null, path, tmk, current, tmk.default, sparse && !sameValue(current, tmk.default),
            present || sparse, null, { sparse, saved, drafted: fieldDrafted });
          e.scope[fname] = current;
        }
        f.key = [fname];
        f.entity = e;
        f.set = set;
        f.fieldName = fname;
        f.k = dottedKey(path);
        e.fields.push(f);
        entityFields.set(f.k, f);
      }
      for (const key of childrenOf(mk)) {
        const child = entries.get(key);
        if (!child || child.markup?.type !== 'entities' || key === entry.key ||
          lineage.some(([ancestor]) => ancestor === key)) continue;
        const childRows = record?.children?.[key] || { rows: [] };
        const next = entitySet(child, child.markup, effectiveOf(child, draft), catalog || {}, childRows,
          [...lineage, [entry.key, name]]);
        next.parentEntity = e;
        e.children.push(next);
      }
      set.entities.push(e);
    });
    return set;
  }

  // секции без единого ключа — в конец, в порядке файла
  while (next < ordered.length) sectionFor(ordered[next++].path);

  // вариант: ключ-переключатель (type = "variant", values) и секция его полей (fields = "путь"); разметка полей —
  // variants.<вариант>.<ключ> у переключателя. Поле секции без своей разметки берёт разметку выбранного варианта;
  // поля варианта, которых нет в копии, — «нет» с умолчанием; лишние (от прежнего варианта) — stray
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
      const nf = { ...c, mk: m || {}, type: m ? inferType(m, c.node, c.value) : c.type, title: m ? m.title || null : c.title, help: m ? m.help || null : c.help, ownMk: false, stray: !m };
      fields.set(c.path.join('.'), nf);
      return nf;
    });
    for (const [k, m] of Object.entries(vmk)) {
      if (sec.children.some((c) => c.kind === 'field' && c.key.length === 1 && c.key[0] === k)) continue;
      const path = [...spath, k];
      const drafted = draft.has(dottedKey(path)) ? draft.get(dottedKey(path)) : undefined;
      const present = drafted !== undefined && drafted !== RESET;
      const nf = makeField(null, path, m, present ? drafted : m.default, m.default, present && !sameValue(drafted, m.default), present, sec, { drafted: drafted !== undefined });
      nf.ownMk = false;
      sec.children.push(nf);
      fields.set(path.join('.'), nf);
    }
  }

  // порядок: по файлу, order — если задан; секции ядра — в конец
  (function sortTree(s) {
    s.children.sort((a, b) => (kernelRank(a) - kernelRank(b)) || ((a.order ?? 0) - (b.order ?? 0)));
    for (const c of s.children) if (c.kind === 'section') sortTree(c);
  })(root);
  function kernelRank(x) { return x.kind === 'section' && x.kernel ? 1 : 0; }

  page.children = root.children;
  page.root = root;
  return { ok: true, page, fields, entityFields, sets, sections, data, errors: [], target: answer.target,
    changedSinceStart: !!answer.changed_since_start };
}

// --- наборы сущностей: новое значение набора целиком ---

const templateDefaults = (set) => {
  const out = {};
  for (const [n, m] of Object.entries(set.template)) {
    if (set.writableFields[n] === true && m.default !== undefined && m.type !== 'secret') out[n] = clone(m.default);
  }
  return out;
};
// секретные поля в значении набора — пустая строка: «не менять» (ядро держит значение у себя)
const withoutSecrets = (set, fieldsOf) => {
  const out = { ...fieldsOf };
  for (const [n, m] of Object.entries(set.template)) if (m && m.type === 'secret') out[n] = '';
  return out;
};

export function setValueWithField(set, entity, fname, v) {
  const value = clone(set.value) ?? (set.aot ? [] : {});
  if (set.aot) value[entity.index] = { ...(value[entity.index] || {}), [fname]: v };
  else value[entity.name] = { ...(value[entity.name] || {}), [fname]: v };
  return value;
}
// A preset materializes writable fields once. Ordinary edits and reads keep the saved values.
function presetFields(set, preset) {
  const values = {};
  for (const [k, v] of Object.entries(preset?.values || {})) {
    if (set.writableFields[k] === true && set.template[k]?.type !== 'secret') values[k] = clone(v);
  }
  return values;
}
export function matchingPreset(set, entity) {
  const entries = Object.entries(set.mk?.presets || {});
  const match = set.mk?.preset_match || [];
  const matches = entries.filter(([, p]) => match.length && match.every(k => entity.scope[k] === p.values[k]));
  if (matches.length === 1) return matches[0][0];
  return matches.find(([, p]) => Object.entries(p.values).every(([k, v]) => sameValue(entity.scope[k], v)))?.[0] ?? null;
}
export function setValueWithPreset(set, entity, preset) {
  const row = { ...set.value[entity.name] };
  for (const k of set.mk.preset_reset || []) {
    if (set.writableFields[k] === true && set.template[k]?.type !== 'secret') delete row[k];
  }
  return { ...set.value, [entity.name]: { ...row, ...presetFields(set, preset) } };
}
export function setValueWithAdded(set, name, preset) {
  const value = clone(set.value) ?? (set.aot ? [] : {});
  if (!set.aot) return { ...value, [name]: { ...templateDefaults(set), ...presetFields(set, preset) } };
  value.push(templateDefaults(set));
  return value;
}
export function setValueWithout(set, entity) {
  const value = clone(set.value) ?? (set.aot ? [] : {});
  if (set.aot) value.splice(entity.index, 1); else delete value[entity.name];
  return value;
}
export function setValueRenamed(set, entity, name) {
  const value = clone(set.value) || {};
  return Object.fromEntries(Object.entries(value).map(([k, v]) => [k === entity.name ? name : k, v]));
}
export function setValueDuplicated(set, entity, name) {
  const value = clone(set.value) ?? (set.aot ? [] : {});
  if (!set.aot) return { ...value, [name]: withoutSecrets(set, value[entity.name] || {}) };
  value.splice(entity.index + 1, 0, withoutSecrets(set, value[entity.index] || {}));
  return value;
}
