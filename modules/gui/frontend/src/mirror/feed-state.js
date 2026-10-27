// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Лента подписки в зеркале: накатить пачку ядра на состояние ленты → дельта для слушателей.
// Чистая функция без DOM и связи — её делят зеркало (mirror.js) и тесты (tests/frontend/feed.test.mjs).
//
// state: {id, order: Int32Array слотов, msgs: Map слот → сообщение, closed, ready}
// f (из пачки ядра, core.js buildFeeds): {closed} | {full, order, msgs} | {msgs, tails, order|null}
// → delta: {full, closed, changed: [слоты], tails: [хвосты, применённые к state], order: bool}

export function createFeedState(id) {
  return { id, order: new Int32Array(0), msgs: new Map(), closed: false, ready: false };
}

export function applyFeedPack(s, f) {
  const delta = { full: !!f.full, closed: !!f.closed, changed: [], tails: [], order: false };
  if (f.closed) { s.closed = true; return delta; }
  if (f.full) {
    s.closed = false;
    s.order = f.order;
    s.msgs = new Map(f.msgs.map((x) => [x.slot, x]));
    s.ready = true;
    return delta;
  }
  for (const x of f.msgs) { s.msgs.set(x.slot, x); delta.changed.push(x.slot); }
  for (const t of f.tails) {
    const msg = s.msgs.get(t.slot);
    if (!msg || msg.sgen !== t.sgen) continue;
    const chunks = msg.chunks.slice(0, t.from);
    t.chunks.forEach((c, k) => {
      if (c.kind === 'text-tail') chunks.push({ ...msg.chunks[t.from + k], text: msg.chunks[t.from + k].text + c.text });
      else chunks.push(c);
    });
    msg.chunks = chunks;
    delta.tails.push(t);
  }
  if (f.order) {
    s.order = f.order;
    delta.order = true;
    const keep = new Set(f.order);
    for (const slot of s.msgs.keys()) if (!keep.has(slot)) s.msgs.delete(slot);
  }
  return delta;
}
