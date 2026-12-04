// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПРИБОР «ЗАПИСЬ» — запись движений движка графа для автора движка (владелец, 19.10.2026). Запись делает движок
   (ручка Graph.recorderOf, доступ — views/graph/graph-rec.js); прибор — кнопки и сводка.

   - «запись» / «стоп» — с текущего момента;
   - «с начала сценария» — перезапуск «ядра» макета тем же сценарием и запись с первого кадра нового мира (как при
     открытии стенда: всё, что плывёт в начале, попадает в запись);
   - «сохранить файл» — последняя запись файлом JSON (формат движка intergentum-rec-1). */

import { Button } from '../../../vendor/controls/l4/button.js';
import { instrumentView, el, kb } from './instrument.js';
import { GraphRec } from '../graph/graph-rec.js';

export const REC_TITLE = 'Запись';   // прибор для разработки — не переводится

export const createRecView = instrumentView({
  name: 'inst-rec', period: 250,
  mount(host, ctx, api) {
    const mirror = ctx.mirror;
    const s = { buttons: [], note: '' };
    const root = el('div', 'inst'), row = el('div', 'inst-row');
    const add = (label, onClick, variant) => { const b = Button.lease(); b.mount(row, { label, onClick, variant }); s.buttons.push(b); return b; };
    row.appendChild(el('span', 'inst-label', 'движок'));
    s.toggle = add('● запись', () => {
      if (GraphRec.on) { GraphRec.stop(); s.note = 'запись остановлена — можно сохранить'; }
      else { s.note = GraphRec.start() ? '' : 'движок не готов'; }
      api.invalidate();
    }, 'primary');
    s.fromStart = add('● с начала сценария', () => {
      if (GraphRec.on) GraphRec.stop();
      if (!GraphRec.start()) { s.note = 'движок не готов'; api.invalidate(); return; }
      mirror.start({ ...mirror.sourceCfg });   // тот же сценарий заново — запись уже идёт
      s.note = 'сценарий перезапущен, пишу с первого кадра';
      api.invalidate();
    }, 'ghost');
    s.save = add('сохранить файл', async () => {
      s.note = 'готовлю файл…'; api.invalidate();
      const r = await GraphRec.save();
      s.note = r.ok ? `сохранено: ${r.name}, ${kb(r.bytes)}` : r.reason === 'no_record' ? 'записи нет' : r.reason === 'declined' ? 'сохранение отменено' : `не сохранилось: ${r.reason}`;
      api.invalidate();
    }, 'ghost');
    s.text = el('pre', 'inst-text');
    root.append(row, s.text);
    host.appendChild(root);
    return s;
  },
  render(now, s) {
    const i = GraphRec.info();
    s.toggle.update({ label: i && i.on ? '■ стоп' : '● запись' });
    s.save.update({ disabled: !i || i.on || !i.last });
    const lines = [];
    if (!i) lines.push('движок графа ещё не запущен');
    else if (i.on) lines.push(`ИДЁТ ЗАПИСЬ: ${i.sec.toFixed(1)} с, кадров ${i.frames}, объектов ${i.objs}${i.full ? ' — ПОЛНО (лимит движка), остановите' : ''}`);
    else if (i.last) lines.push(`последняя запись: ${i.last.sec.toFixed(1)} с, кадров ${i.last.frames}, объектов ${i.last.objs}${i.last.full ? ' (упёрлась в лимит)' : ''}`);
    else lines.push('записи нет. «запись» — с этого момента; «с начала сценария» — перезапуск мира и запись с первого кадра');
    if (s.note) lines.push(s.note);
    s.text.textContent = lines.join('\n');
  },
  unmount(s) { for (const b of s.buttons) Button.release(b); },
});
