// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Вид ноды тула render_scene (модуль graphics3d): последнее сообщение хода, рамки тайлов в процентах кадра, процент
// готового. Запуск: node tests/frontend/graphics3d-render-view.test.mjs
import { metaOf } from '../../modules/gui/frontend/src/views/graph/tool-view-data.js';
import { latest, boxes, percent, plan, mount } from '../../modules/graphics3d/.gui/tool_views/render/view.js';

let failed = 0;
const check = (cond, what, extra) => { if (!cond) { failed++; console.log('FAIL', what, extra ?? ''); } else console.log('ok  ', what); };

const progress = { fraction: 0.25, unit: 'tiles', done: 3, total: 12, view: 0, width_px: 200, height_px: 100,
  active: [[0, 0, 50, 50], [50, 0, 100, 50], [7, 7, 7, 9]], final: false };
const feed = [
  { id: 'm0', own: false, chunks: [], meta: [] },
  { id: 'm1', own: true, chunks: [{ kind: 'binary', hint: 'image/png', size: 900 }],
    meta: [{ area: 'semilocal', name: 'graphics3d.render_progress', owner: 'graphics3d', value: progress }] },
];
const entry = latest(feed, metaOf);
check(entry && entry.message.id === 'm1' && entry.index === 0, 'сообщение хода и номер картинки');
check(latest([feed[0]], metaOf) === null, 'хода ещё нет — null');
const b = boxes(progress);
check(b.length === 2, 'пустая рамка отброшена', b);
check(b[1].left === 25 && b[1].top === 0 && b[1].width === 25 && b[1].height === 50, 'рамка — в процентах кадра', b[1]);
check(boxes({ ...progress, final: true }).length === 0, 'итог — без рамок');
check(percent(progress) === 25 && percent({ ...progress, fraction: -1 }) === 25 && percent({ final: true }) === 100, 'процент');
const step = (id, layer, n) => ({ id, own: true, chunks: [{ kind: 'text', text: 'Rendering' }].concat(
  Array.from({ length: n }, () => ({ kind: 'binary', hint: 'image/png', size: 10 }))),
  meta: [{ area: 'semilocal', name: 'graphics3d.render_progress', owner: 'graphics3d',
           value: { layer, boxes: Array.from({ length: n }, (_, i) => [i * 8, 0, i * 8 + 8, 8]), width_px: 64, height_px: 8 } }] });
const run = [step('k1', 'key', 1), step('t1', 'tiles', 2), step('k2', 'key', 1), step('t2', 'tiles', 3)];
const first = plan(run, metaOf, new Set());
check(first.map((s) => s.message.id).join() === 'k2,t2', 'пустой холст — от последнего опорного', first.map((s) => s.message.id));
check(first[1].pieces.length === 3 && first[1].pieces[2].index === 3 && first[1].pieces[2].box[0] === 16, 'куски: номер чанка и рамка');
const later = plan(run.concat([step('t3', 'tiles', 1)]), metaOf, new Set(['k2', 't2']));
check(later.length === 1 && later[0].message.id === 't3', 'дальше — только новые сообщения');
let note, repaint;
const display = mount({}, {
  feed: [feed[1]], meta: metaOf, pick: words => words.ru,
  on(_event, fn) { repaint = fn; return () => {}; },
  el(_tag, cls) {
    const el = {style: {}, getContext: () => null, replaceChildren() {}};
    if (cls === 'r3__note') note = el;
    return el;
  },
});
check(note.textContent === '200 × 100 px', 'старые записи показывают только разрешение');
progress.tile_size_px = 64;
repaint();
check(note.textContent === '200 × 100 px · тайл 64 × 64 px', 'у тайлов показан номинальный размер из события');
progress.unit = 'passes';
repaint();
check(note.textContent === '200 × 100 px', 'ход по проходам не показывает размер тайла');
display.destroy();

console.log(failed ? `\n${failed} FAIL` : '\nвсё ok');
if (failed) process.exitCode = 1;
