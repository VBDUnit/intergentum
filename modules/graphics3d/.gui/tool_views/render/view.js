// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Вид ноды тула render_scene (модуль graphics3d): финальный рендер по ходу работы (решение владельца 13.11). Каждое
   обновление хода — новое сообщение ленты тула: строка хода, картинки и мета graphics3d.render_progress: { fraction,
   unit, done, total, view, width_px, height_px, tile_size_px, active: [[x0,y0,x1,y1],…], layer: 'key' | 'tiles', boxes: [рамка на
   каждую картинку], final }. Опорный (key) — кадр целиком; tiles — только тайлы, готовые с прошлого раза, кусками с
   рамками. Вид держит свой холст: опорный рисует целиком, куски — поверх по рамкам; всю стопку заново не перерисовывает.
   При первом показе (или после скрытия ноды) начинает с последнего опорного и накладывает куски после него. Поверх
   холста — рамки тайлов в работе (CSS), под ним — полоса и процент. Тела картинок — api.body(сообщение, номер чанка). */

const KEY = 'graphics3d.render_progress';
const TEXTS = {
  waiting: { ru: 'Готовлю сцену…', en: 'Preparing the scene…' },
  tiles: { ru: 'тайлы', en: 'tiles' },
  passes: { ru: 'проходы', en: 'passes' },
  views: { ru: 'виды', en: 'views' },
  stages: { ru: 'этапы', en: 'stages' },
  view: { ru: 'вид', en: 'view' },
  done: { ru: 'Готово', en: 'Done' },
  tile: { ru: 'тайл', en: 'tile' },
};

const STYLE = `
.r3 { box-sizing: border-box; padding: 8px; display: flex; flex-direction: column; gap: 6px; color: var(--ink); font-size: 13px; }
.r3__frame { position: relative; width: 100%; background: var(--bg-sunk); border-radius: 4px; overflow: hidden; }
.r3__frame > canvas { display: block; width: 100%; height: 100%; image-rendering: pixelated; }
/* тайл в работе — уголки-скобки, как у рендера по тайлам в 3ds Max: белые тонкие углы, середины сторон пусты */
.r3__box { position: absolute; box-sizing: border-box; pointer-events: none; --c: 28%; --w: 1px; --ink: #fff;
  background:
    linear-gradient(var(--ink), var(--ink)) top left / var(--c) var(--w) no-repeat,
    linear-gradient(var(--ink), var(--ink)) top left / var(--w) var(--c) no-repeat,
    linear-gradient(var(--ink), var(--ink)) top right / var(--c) var(--w) no-repeat,
    linear-gradient(var(--ink), var(--ink)) top right / var(--w) var(--c) no-repeat,
    linear-gradient(var(--ink), var(--ink)) bottom left / var(--c) var(--w) no-repeat,
    linear-gradient(var(--ink), var(--ink)) bottom left / var(--w) var(--c) no-repeat,
    linear-gradient(var(--ink), var(--ink)) bottom right / var(--c) var(--w) no-repeat,
    linear-gradient(var(--ink), var(--ink)) bottom right / var(--w) var(--c) no-repeat; }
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

// Что дорисовать: сообщения хода по порядку; с пустым холстом — от последнего опорного, иначе — новые после
// нарисованных. → [{ message, layer, pieces: [{ index, box }] }].
export function plan(feed, meta, drawn) {
  const steps = [];
  for (const m of feed) {
    if (!m.own) continue;
    const p = meta(m, 'graphics3d', KEY);
    if (!p || typeof p !== 'object' || (p.final && !p.shot)) continue;
    const pictures = [];
    m.chunks.forEach((c, i) => { if (c.kind === 'binary' && c.hint === 'image/png') pictures.push(i); });
    const boxes = Array.isArray(p.boxes) ? p.boxes : [];
    steps.push({ message: m, layer: p.layer === 'tiles' ? 'tiles' : 'key',
                 pieces: pictures.map((index, k) => ({ index, box: boxes[k] || null })) });
  }
  let from = 0;
  if (!drawn.size) {
    for (let i = steps.length - 1; i >= 0; i--) if (steps[i].layer === 'key') { from = i; break; }
  } else {
    for (let i = steps.length - 1; i >= 0; i--) if (drawn.has(steps[i].message.id)) { from = i + 1; break; }
  }
  return steps.slice(from);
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
  const canvas = api.el('canvas', null, frame);
  const layer = api.el('div', null, frame);
  const bar = api.el('div', 'r3__bar', root);
  const fill = api.el('div', null, bar);
  const line = api.el('div', 'r3__line', root);
  const left = api.el('span', null, line);
  const right = api.el('span', null, line);
  const note = api.el('div', 'r3__note', root);
  const ctx = canvas.getContext('2d');

  const drawn = new Set();
  let queue = Promise.resolve(), alive = true;

  async function picture(message, index) {
    const bytes = await api.body(message, index);
    return createImageBitmap(new Blob([bytes], { type: 'image/png' }));
  }

  // Рисование — строго по порядку сообщений: одна цепочка обещаний; кусок, который не пришёл, пропускается.
  function paint(p) {
    if (typeof api.body !== 'function') return;
    for (const step of plan(api.feed, api.meta, drawn)) {
      drawn.add(step.message.id);
      queue = queue.then(async () => {
        if (!alive) return;
        if (canvas.width !== p.width_px || canvas.height !== p.height_px) {
          canvas.width = p.width_px; canvas.height = p.height_px;
        }
        for (const piece of step.pieces) {
          try {
            const bitmap = await picture(step.message, piece.index);
            if (!alive) return;
            const [x0, y0] = step.layer === 'tiles' && piece.box ? piece.box : [0, 0];
            if (step.layer === 'key') ctx.clearRect(0, 0, canvas.width, canvas.height);
            ctx.drawImage(bitmap, x0, y0);
            bitmap.close && bitmap.close();
          } catch (e) { /* тело не пришло — следующий опорный кадр всё поправит */ }
        }
      });
    }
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
    const resolution = p.width_px > 0 && p.height_px > 0 ? `${p.width_px} × ${p.height_px} px` : '';
    const tile = p.unit === 'tiles' && p.tile_size_px > 0
      ? `${tx('tile')} ${p.tile_size_px} × ${p.tile_size_px} px` : '';
    const shot = p.shot ? `${p.shot.index}/${p.shot.total} · ${p.shot.label}` : '';
    note.textContent = [shot, resolution, tile].filter(Boolean).join(' · ');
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
    paint(p);
  }

  const off = api.on('feed', render);
  render();
  return { destroy() { alive = false; off(); } };
}
