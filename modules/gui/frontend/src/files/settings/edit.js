// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПРАВКА ФАЙЛА НАСТРОЕК ИЗ ФОРМЫ.

   Чистые функции: модель (model.js) + текст + действие → правки текста [{ from, to, text }] (по возрастанию, не
   пересекаются; применяются к TextDoc одной правкой). Меняется только то, что нужно: значение ключа, строка нового
   ключа, секция сущности. Комментарии, разметка, порядок и пустые строки остаются.

   setValue(text, model, field, value)        — значение ключа (ключа нет — вписать строку в его секцию)
   addEntity(text, model, set, name?)          — новая сущность с умолчаниями шаблона (именованная — name обязателен)
   removeEntity(text, model, set, entity)      — убрать сущность целиком
   renameEntity(text, model, set, entity, n)   — переименовать именованную
   duplicateEntity(text, model, set, entity, n?) — копия сущности
   setVariant(text, model, field, value)       — сменить вариант: поля прежнего убрать, нового вписать с умолчаниями
   literal(value, type, node?)                 — значение TOML (стиль кавычек прежнего значения сохраняется)
   keyPart(name)                               — часть ключа: голая или в кавычках */

const BARE = /^[A-Za-z0-9_-]+$/;

export function basicString(s) {
  let out = '"';
  for (const ch of s) {
    const c = ch.codePointAt(0);
    if (ch === '"') out += '\\"';
    else if (ch === '\\') out += '\\\\';
    else if (ch === '\n') out += '\\n';
    else if (ch === '\t') out += '\\t';
    else if (ch === '\r') out += '\\r';
    else if (c < 0x20 || c === 0x7f) out += '\\u' + c.toString(16).padStart(4, '0');
    else out += ch;
  }
  return out + '"';
}
function mlString(s) {
  // многострочная: переводы строк как есть, экранируем \ и тройные кавычки
  const body = s.replace(/\\/g, '\\\\').replace(/"""/g, '""\\"').replace(/[\x00-\x08\x0b-\x1f\x7f]/g, (c) => '\\u' + c.charCodeAt(0).toString(16).padStart(4, '0'));
  return '"""\n' + body + (body.endsWith('"') ? '\\\n' : '') + '"""';
}
export const keyPart = (name) => (BARE.test(name) ? name : basicString(name));
export const keyPath = (parts) => parts.map(keyPart).join('.');

function auto(v) {
  if (typeof v === 'boolean') return v ? 'true' : 'false';
  if (typeof v === 'number') {
    if (Number.isNaN(v)) return 'nan';
    if (!Number.isFinite(v)) return v > 0 ? 'inf' : '-inf';
    return String(v);
  }
  if (typeof v === 'string') return v.includes('\n') ? mlString(v) : basicString(v);
  if (Array.isArray(v)) return '[' + v.map(auto).join(', ') + ']';
  if (v && typeof v === 'object') return '{ ' + Object.entries(v).map(([k, x]) => `${keyPart(k)} = ${auto(x)}`).join(', ') + ' }';
  return '""';
}

const INT_TYPES = new Set(['int', 'size', 'duration']);
export function literal(value, type, node) {
  if (type === 'float' || (node && node.kind === 'float' && typeof value === 'number')) {
    if (!Number.isFinite(value)) return auto(value);
    const s = String(value);
    return /[.eE]/.test(s) ? s : s + '.0';
  }
  if (INT_TYPES.has(type) && typeof value === 'number') {
    if (node && node.kind === 'float') return literal(value, 'float');
    return String(Math.round(value));
  }
  if (typeof value === 'string') {
    // прежний стиль: литеральная строка '…' остаётся литеральной, если можно
    if (node && node.kind === 'string' && node.raw.startsWith("'") && !node.raw.startsWith("'''") && !/['\n\r]/.test(value)) return "'" + value + "'";
    if (type === 'text' && value.includes('\n')) return mlString(value);
  }
  return auto(value);
}

// конец строки, на которой стоит позиция (перед \n)
const eol = (text, at) => { const k = text.indexOf('\n', at); return k < 0 ? text.length : k; };
const lineStart = (text, at) => text.lastIndexOf('\n', at - 1) + 1;

export function setValue(text, model, field, value) {
  const lit = literal(value, field.type, field.node);
  if (field.node) return [{ from: field.node.from, to: field.node.to, text: lit }];
  return insertKey(text, model, field, lit);
}

// ключа нет в файле — строка «ключ = значение» в конец его секции (или сущности)
function insertKey(text, model, field, lit) {
  const line = `${keyPath(field.key)} = ${lit}`;
  const owner = field.entity || field.section;
  // последняя строка-ключ владельца
  let anchor = null;
  if (field.entity) {
    const kvs = field.entity.fields.filter((f) => f.kv);
    anchor = kvs.length ? kvs[kvs.length - 1].kv.to : field.entity.header.to;
  } else if (owner.lastKv) anchor = owner.lastKv.to;
  else if (owner.header) anchor = owner.header.to;
  if (anchor != null) {
    const at = eol(text, anchor);
    return [{ from: at, to: at, text: (at === text.length && !text.endsWith('\n') ? '\n' : '\n') + line }];
  }
  if (owner.root) {
    // корень без ключей — перед первым заголовком (или в конец)
    const first = model.items.find((it) => it.type === 'table');
    const at = first ? lineStart(text, first.from) : text.length;
    const pre = at === text.length && text.length && !text.endsWith('\n') ? '\n' : '';
    return [{ from: at, to: at, text: pre + line + '\n' + (first ? '\n' : '') }];
  }
  // секции нет в файле — заголовок и ключ в конец файла
  const pre = text.length && !text.endsWith('\n') ? '\n\n' : text.length ? '\n' : '';
  return [{ from: text.length, to: text.length, text: `${pre}[${keyPath(owner.path)}]\n${line}\n` }];
}

// --- вариант: сменить переключатель; поля прежнего варианта убрать, нового — вписать с умолчаниями ---
export function setVariant(text, model, field, value) {
  const edits = [{ from: field.node ? field.node.from : -1, to: field.node ? field.node.to : -1, text: literal(value, 'enum', field.node) }];
  if (!field.node) edits.length = 0;
  const vmk = (field.mk.variants && field.mk.variants[value]) || {};
  const sec = field.variant && field.variant.section;
  const out = [];
  if (sec) {
    // убрать строки ключей секции, которых нет в новом варианте (только своих: без собственной разметки)
    for (const c of sec.children) {
      if (c.kind !== 'field' || !c.kv || c.ownMk || c.key.length !== 1) continue;
      if (c.key[0] in vmk) continue;
      const from = lineStart(text, c.kv.from);
      let to = eol(text, c.kv.to); if (to < text.length) to++;
      out.push({ from, to, text: '' });
    }
    // вписать недостающие ключи нового варианта
    const have = new Set(sec.children.filter((c) => c.kind === 'field' && c.kv).map((c) => c.key[0]));
    const kept = sec.children.filter((c) => c.kind === 'field' && c.kv && (c.ownMk || c.key[0] in vmk));
    const lines = Object.entries(vmk).filter(([k, m]) => !have.has(k) && m && m.default !== undefined).map(([k, m]) => `${keyPart(k)} = ${literal(m.default, m.type)}`);
    if (lines.length) {
      if (sec.header) {
        const anchor = kept.length ? kept[kept.length - 1].kv.to : sec.header.to;
        const at = eol(text, anchor);
        out.push({ from: at, to: at, text: '\n' + lines.join('\n') });
      } else {
        const pre = text.length && !text.endsWith('\n') ? '\n\n' : text.length ? '\n' : '';
        out.push({ from: text.length, to: text.length, text: `${pre}[${keyPath(sec.path)}]\n${lines.join('\n')}\n` });
      }
    }
  }
  if (!field.node) return [...insertKey(text, model, field, literal(value, 'enum')), ...out].sort((a, b) => a.from - b.from);
  return [...edits, ...out].sort((a, b) => a.from - b.from);
}

// --- откат одного изменения (сводка «было → стало»): прежний текст значения, ключ, сущность — как были ---
// значение: вернуть прежний текст значения как есть; ключа сейчас нет — вписать строку «ключ = прежнее»
export function restoreRaw(text, model, field, raw) {
  if (field.node) return [{ from: field.node.from, to: field.node.to, text: raw }];
  return insertKey(text, model, field, raw);
}
// ключ, которого раньше не было: убрать строку целиком
export function removeKey(text, field) {
  if (!field.kv) return [];
  const from = lineStart(text, field.kv.from);
  let to = eol(text, field.kv.to); if (to < text.length) to++;
  return [{ from, to, text: '' }];
}
// сущность, которую удалили: вставить её прежний текст в конец набора
export function insertEntityBlock(text, model, set, block) {
  const last = set.entities[set.entities.length - 1];
  let at;
  if (last) { at = eol(text, last.to); at = at < text.length ? at + 1 : at; }
  else if (set.header) { at = eol(text, set.header.to); at = at < text.length ? at + 1 : at; }
  else at = text.length;
  const body = block.replace(/\n+$/, '') + '\n';
  const pre = at > 0 && text[at - 1] !== '\n' ? '\n\n' : '\n';
  const post = at < text.length && text[at] !== '\n' ? '\n' : '';
  return [{ from: at, to: at, text: pre + body + post }];
}
export function entityText(text, model, set, e) { const r = entityRange(text, model, e, set); return text.slice(r.from, r.to); }

// --- сущности ---
const header = (set, name) => (set.aot ? `[[${keyPath(set.path)}]]` : `[${keyPath([...set.path, name])}]`);
function templateLines(set) {
  const out = [];
  for (const [k, mk] of Object.entries(set.template)) {
    if (!mk || mk.default === undefined) continue;
    out.push(`${keyPart(k)} = ${literal(mk.default, mk.type)}`);
  }
  return out;
}
// место сущности в тексте: от строки заголовка до конца её последней строки. Пустые строки за ней — тоже её, если
// перед ней уже есть пустая (иначе останутся две подряд) или это первый элемент массива таблиц, за которым есть ещё
// (разметка набора должна прилегать к следующему элементу).
function entityRange(text, model, e, set) {
  const from = lineStart(text, e.header.from);
  let to = eol(text, e.to);
  if (to < text.length) to++;                                   // \n строки
  const blankBefore = from >= 2 && text[from - 1] === '\n' && text[from - 2] === '\n';
  const glue = set && set.aot && e.index === 0 && set.entities.length > 1;
  if (blankBefore || glue) {
    while (to < text.length) {
      const e2 = eol(text, to);
      if (text.slice(to, e2).trim() !== '') break;
      to = e2 < text.length ? e2 + 1 : e2;
    }
  }
  return { from, to };
}

export function addEntity(text, model, set, name) {
  if (!set.aot && !name) throw new Error('у именованной сущности нужно имя');
  const body = [header(set, name), ...templateLines(set)].join('\n') + '\n';
  const last = set.entities[set.entities.length - 1];
  // набор пуст, разметка «про запас»: первый элемент встаёт сразу под неё, строка key = … уходит (разметка снова
  // прилегает к заголовку)
  if (!last && set.spare && set.spare.keyItem) {
    const k = set.spare.keyItem;
    const ks = lineStart(text, k.from); let ke = eol(text, k.to); if (ke < text.length) ke++;
    let at = eol(text, set.spare.to); at = at < text.length ? at + 1 : at;
    const pre = at > 0 && text[at - 1] !== '\n' ? '\n' : '';
    return [{ from: ks, to: ke, text: '' }, { from: at, to: at, text: pre + body }];
  }
  let at;
  if (last) { at = eol(text, last.to); at = at < text.length ? at + 1 : at; }
  else if (set.header) { at = eol(text, set.header.to); at = at < text.length ? at + 1 : at; }
  else at = text.length;
  const pre = at > 0 && text[at - 1] !== '\n' ? '\n\n' : '\n';
  // после вставки — пустая строка, если дальше что-то есть
  const post = at < text.length && text[at] !== '\n' ? '\n' : '';
  return [{ from: at, to: at, text: pre + body + post }];
}

export function removeEntity(text, model, set, e) {
  const r = entityRange(text, model, e, set);
  const out = [{ from: r.from, to: r.to, text: '' }];
  // последний элемент массива таблиц уносит с собой цель разметки: разметка становится «про запас» (key = …)
  if (set.aot && set.entities.length === 1) {
    const mkStart = markupStart(text, model, e.header);
    if (mkStart != null) out.unshift({ from: mkStart, to: mkStart, text: `#@ key = ${basicString(set.path.join('.'))}\n` });
  }
  return out;
}
// начало блока разметки над строкой (или null)
function markupStart(text, model, item) {
  const idx = model.items.indexOf(item);
  let start = null;
  for (let k = idx - 1; k >= 0; k--) {
    const it = model.items[k];
    if (it.type === 'comment' && it.own) { if (it.text.startsWith('#@')) start = lineStart(text, it.from); continue; }
    break;
  }
  return start;
}

export function renameEntity(text, model, set, e, name) {
  if (set.aot) return [];
  return [{ from: e.header.from, to: e.header.to, text: header(set, name) }];
}

export function duplicateEntity(text, model, set, e, name) {
  const r = entityRange(text, model, e);
  let block = text.slice(r.from, r.to).replace(/\n+$/, '\n');
  const hdrLen = e.header.to - e.header.from;
  const off = e.header.from - r.from;
  if (!set.aot) block = block.slice(0, off) + header(set, name) + block.slice(off + hdrLen);
  const last = set.entities[set.entities.length - 1];
  let at = eol(text, last.to); at = at < text.length ? at + 1 : at;
  const post = at < text.length && text[at] !== '\n' ? '\n' : '';
  return [{ from: at, to: at, text: '\n' + block + post }];
}

// применить правки к строке (для тестов и проверок)
export function applyEdits(text, edits) {
  let out = text;
  for (const e of [...edits].sort((a, b) => b.from - a.from)) out = out.slice(0, e.from) + e.text + out.slice(e.to);
  return out;
}
