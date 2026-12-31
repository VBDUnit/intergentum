// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Правка принадлежит полю и его модели. Наличие DOM-узла, черновика
// или подключённой клавиатуры не открывает правку.
const documents = new WeakMap();

export function writer(node, model, hooks = {}) {
  const doc = node.ownerDocument;
  let owners = documents.get(doc);
  if (!owners) documents.set(doc, owners = new Map());
  let entry;
  function can(key) {
    const current = owners.get(model());
    return !current || (current === entry && entry.key === key);
  }
  function begin(key) {
    if (!can(key)) {
      node.setAttribute('data-edit-busy', '');
      return false;
    }
    node.removeAttribute('data-edit-busy');
    if (entry) return true;
    const first = hooks.message && ![...owners.values()].some(e => e.first);
    entry = { key, first, model: model() };
    owners.set(entry.model, entry);
    hooks.start?.(key, first);
    return true;
  }
  function end(key) {
    if (!entry || entry.key !== key) return;
    owners.delete(entry.model);
    entry = null;
    node.removeAttribute('data-edit-busy');
    hooks.end?.(key);
  }
  return {
    begin, can, end,
    close() { if (entry) end(entry.key); node.removeAttribute('data-edit-busy'); },
    owns: key => entry?.key === key && !!entry,
    get active() { return !!entry; },
    get pointer() { return entry?.key; },
  };
}
