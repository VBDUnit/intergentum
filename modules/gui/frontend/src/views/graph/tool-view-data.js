// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Данные видов нод тулов без DOM (tool-views.js): маска имени тула, лента активности для вида, мета сообщения.
   Проверяется тестами в Node (tests/frontend/tool-views.test.mjs). */

// маска имени тула: * — любые знаки, ? — один; без учёта регистра
const maskRe = new Map();
export function maskMatches(mask, name) {
  let re = maskRe.get(mask);
  if (!re) {
    re = new RegExp('^' + String(mask).replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '.*').replace(/\?/g, '.') + '$', 'i');
    maskRe.set(mask, re);
  }
  return re.test(String(name));
}

// Лента активности → сообщения для вида.
export function viewMessages(state, activityId) {
  const out = [];
  if (!state || !state.order) return out;
  for (const slot of state.order) {
    const m = state.msgs.get(slot);
    if (!m) continue;
    out.push({
      id: m.id, author: m.author, own: m.author === activityId, timeUs: m.timeUs,
      text: m.chunks.filter((c) => c.kind === 'text' && !c.thinking).map((c) => c.text).join(''),
      chunks: m.chunks.map((c) => (c.kind === 'text' ? { kind: 'text', hint: c.hint, text: c.text } : { kind: 'binary', hint: c.hint, size: c.size })),
      meta: m.meta || [],
    });
  }
  return out;
}

export function metaOf(message, owner, name) {
  const e = (message && message.meta || []).find((x) => x.name === name && (owner == null ? x.area === 'global' : x.owner === owner));
  return e ? e.value : undefined;
}

