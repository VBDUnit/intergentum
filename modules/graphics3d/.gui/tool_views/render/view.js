// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Вид ноды тула render_scene (модуль graphics3d): финальный рендер по ходу работы. Тул держит в своей ленте одно
   сообщение хода — картинку PNG (промежуточный кадр: готовые тайлы на местах, прочее — фон) и мету
   graphics3d.render_progress: { fraction, unit, done, total, view, width_px, height_px, active: [[x0,y0,x1,y1],…],
   final }. Вид рисует кадр во всю ширину ноды, поверх — рамки тайлов в работе (проценты от размеров кадра, CSS),
   под ним — полосу и процент готового. Тело картинки — api.body(сообщение, номер чанка) окна; пока окно его не
   даёт — только рамки на сером поле и процент. Тул кончился — нода уходит вместе с ним. */

const KEY = 'graphics3d.render_progress';
const TEXTS = {
  waiting: { ru: 'Готовлю сцену…', en: 'Preparing the scene…' },
  tiles: { ru: 'тайлы', en: 'tiles' },
  passes: { ru: 'проходы', en: 'passes' },
  views: { ru: 'виды', en: 'views' },
  stages: { ru: 'этапы', en: 'stages' },
  view: { ru: 'вид', en: 'view' },
  done: { ru: 'Готово', en: 'Done' },
};

const STYLE = `
.r3 { box-sizing: border-box; padding: 8px; display: flex; flex-direction: column; gap: 6px; color: var(--ink); font-size: 13px; }
.r3__frame { position: relative; width: 100%; background: var(--bg-sunk); border-radius: 4px; overflow: hidden; }
.r3__frame > img { display: block; width: 100%; height: 100%; image-rendering: pixelated; }
.r3__box { position: absolute; box-sizing: border-box; border: 2px solid var(--accent, #4aa3ff); border-radius: 2px;
  box-shadow: 0 0 0 1px rgba(0,0,0,.35); pointer-events: none; }
.r3__bar { height: 6px; border-radius: 3px; background: var(--bg-sunk); overflow: hidden; }
.r3__bar > div { height: 100%; background: var(--accent, #4aa3ff); transition: width .2s linear; }
.r3__line { display: flex; justify-content: space-between; color: var(--ink-mut); font-variant-numeric: tabular-nums; }
.r3__note { color: var(--ink-mut); }
[data-lod="0"] .r3__line, [data-lod="0"] .r3__box { display: none; }
`;

// Последнее сообщение хода в ленте тула: { message, progress, index } или null.
export function latest(feed, meta) {
  for (let i = feed.length - 1; i >= 0; i--) {
    const m = feed[i];
    if (!m.own) continue;
    const p = meta(m, 'graphics3d', KEY);
    if (p && typeof p === 'object') {
      const index = m.chunks.findIndex((c) => c.kind === 'binary' && c.hint === 'image/png');
      return { message: m, progress: p, index };
    }
  }
  return null;
}

// Рамки тайлов в работе — в процентах от размеров кадра (кадр тянется по ширине ноды, рамки — вместе с ним).
export function boxes(progress) {
  const w = Number(progress.width_px) || 0, h = Number(progress.height_px) || 0;
  if (!w || !h || progress.final) return [];
  const out = [];
  for (const b of progress.active || []) {
    if (!Array.isArray(b) || b.length !== 4) continue;
    const [x0, y0, x1, y1] = b.map(Number);
    if (!(x1 > x0 && y1 > y0)) continue;
    out.push({ left: (100 * x0) / w, top: (100 * y0) / h, width: (100 * (x1 - x0)) / w, height: (100 * (y1 - y0)) / h });
  }
  return out;
}

export function percent(progress) {
  if (progress.final) return 100;
  const f = Number(progress.fraction);
  if (f >= 0) return Math.max(0, Math.min(100, Math.round(f * 100)));
  const t = Number(progress.total) || 0;
  return t ? Math.round((100 * (Number(progress.done) || 0)) / t) : 0;
}

export function mount(host, api) {
  const tx = (k) => api.pick(TEXTS[k] || { ru: k, en: k });
  api.el('style', null, host).textContent = STYLE;
  const root = api.el('div', 'r3', host);
  const frame = api.el('div', 'r3__frame', root);
  const img = api.el('img', null, frame);
  img.alt = '';
  const layer = api.el('div', null, frame);
  const bar = api.el('div', 'r3__bar', root);
  const fill = api.el('div', null, bar);
  const line = api.el('div', 'r3__line', root);
  const left = api.el('span', null, line);
  const right = api.el('span', null, line);
  const note = api.el('div', 'r3__note', root);

  let shownKey = '', url = '', generation = 0, alive = true;

  function setImage(entry) {
    // одна и та же картинка не тянется дважды: ключ — сообщение и размер тела
    const chunk = entry.message.chunks[entry.index];
    const key = `${entry.message.id}:${chunk ? chunk.size : 0}:${entry.progress.done}:${entry.progress.final}`;
    if (key === shownKey || entry.index < 0 || typeof api.body !== 'function') return;
    shownKey = key;
    const mine = ++generation;
    api.body(entry.message, entry.index).then((bytes) => {
      if (!alive || mine !== generation) return;
      const next = URL.createObjectURL(new Blob([bytes], { type: 'image/png' }));
      img.onload = () => { if (url) URL.revokeObjectURL(url); url = next; };
      img.src = next;
    }).catch(() => {});      // кадр не пришёл (сообщение переписано следующим) — покажется следующий
  }

  function render() {
    const entry = latest(api.feed, api.meta);
    if (!entry) {
      frame.style.aspectRatio = '4 / 3';
      note.textContent = tx('waiting');
      fill.style.width = '0%';
      left.textContent = right.textContent = '';
      return;
    }
    const p = entry.progress;
    note.textContent = '';
    if (p.width_px && p.height_px) frame.style.aspectRatio = `${p.width_px} / ${p.height_px}`;
    layer.replaceChildren();
    for (const b of boxes(p)) {
      const d = api.el('div', 'r3__box', layer);
      d.style.left = `${b.left}%`; d.style.top = `${b.top}%`; d.style.width = `${b.width}%`; d.style.height = `${b.height}%`;
    }
    const pct = percent(p);
    fill.style.width = `${pct}%`;
    left.textContent = p.final ? tx('done')
      : `${p.total ? `${tx(p.unit || 'tiles')} ${p.done}/${p.total}` : ''}${p.view ? ` · ${tx('view')} ${p.view + 1}` : ''}`;
    right.textContent = `${pct}%`;
    setImage(entry);
  }

  const off = api.on('feed', render);
  render();
  return { destroy() { alive = false; off(); if (url) URL.revokeObjectURL(url); } };
}
