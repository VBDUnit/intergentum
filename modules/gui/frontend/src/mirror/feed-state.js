// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Лента подписки в зеркале: накатить пачку ядра на состояние ленты → дельта для слушателей.
// Чистая функция без DOM и связи — её делят зеркало (mirror.js) и тесты (tests/frontend/feed.test.mjs).
//
// state: {id, order: Int32Array слотов, msgs: Map слот → сообщение, closed, ready}
// f (из пачки ядра, core.js buildFeeds): {closed} | {full, order, msgs} | {msgs, tails, order|null}
// → delta: {full, closed, changed: [слоты], tails: [хвосты, применённые к state], order: bool}

export function createFeedState(id) {
  return { id, order: new Int32Array(0), msgs: new Map(), byId: new Map(), closed: false, ready: false };
}

export function applyFeedPack(s, f) {
  const delta = { full: !!f.full, archive: !!f.archive, closed: !!f.closed, changed: [], tails: [], order: false };
  if (f.closed) { s.closed = true; return delta; }
  if (f.full) {
    s.closed = false;
    s.order = f.order;
    s.msgs = new Map(f.msgs.map((x) => [x.slot, x]));
    s.byId = new Map(f.msgs.map(x => [x.id, x]));
    s.ready = true;
    return delta;
  }
  for (const x of f.msgs) {
    const previous = s.msgs.get(x.slot);
    if (previous && s.byId.get(previous.id) === previous) s.byId.delete(previous.id);
    s.msgs.set(x.slot, x); s.byId.set(x.id, x); delta.changed.push(x.slot);
  }
  for (const t of f.tails) {
    const msg = s.msgs.get(t.slot);
    if (!msg || msg.sgen !== t.sgen) continue;
    const chunks = msg.chunks.slice(0, t.from);
    t.chunks.forEach((c, k) => {
      if (c.kind === 'text-tail') chunks.push({ ...msg.chunks[t.from + k], id: c.id ?? msg.chunks[t.from + k].id, text: msg.chunks[t.from + k].text + c.text });
      else chunks.push(c);
    });
    msg.chunks = chunks;
    delta.tails.push(t);
  }
  if (f.order) {
    s.order = f.order;
    delta.order = true;
    const keep = new Set(f.order);
    for (const [slot, msg] of s.msgs) if (!keep.has(slot)) {
      s.msgs.delete(slot);
      if (s.byId.get(msg.id) === msg) s.byId.delete(msg.id);
    }
  }
  return delta;
}
