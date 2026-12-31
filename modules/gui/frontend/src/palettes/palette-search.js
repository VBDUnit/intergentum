// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПОИСК В ПАЛИТРЕ (владелец, 19.10.2026) — поиск ленты либы как он есть (CONTROLS_GUIDE §13): feed.find — по модели
   (в DOM только окно), feed.setHighlight — подсветка всех попаданий и текущего, feed.navigate — доехать до текущего.
   Здесь — только поле и счётчик. Поиск в ролях и скиллах — частный случай: это палитры.

   Поле — над элементами, в общей рамке с ними (palette-kind.js). Ввод — сразу к первому попаданию;
   Enter / ↓ — следующее, Shift+Enter / ↑ — предыдущее (по кругу), Esc — очистить.

   mountPaletteSearch(feed) → { el, refresh(), destroy() }; refresh — содержимое ленты сменилось (элементы пришли заново). */

import { TextField } from '../../vendor/controls/l4/textfield.js';
import { Lang, t } from '../core/lang/index.js';
import { paletteTexts as PT } from './texts.js';

export function mountPaletteSearch(feed) {
  const wrap = document.createElement('div');
  wrap.className = 'palette__search';
  const tf = TextField.lease();
  tf.mount(wrap, { value: '', placeholder: t(PT.find), onInput: (v) => run(v, 0) });
  const count = document.createElement('span');
  count.className = 'palette__count';
  wrap.append(count);
  const relabel = () => { tf.update({ placeholder: t(PT.find) }); tf.input.title = t(PT.findKeys); };
  relabel();
  const offLang = Lang.watch(relabel);

  let q = '', hits = [], cur = -1;
  function show() {
    const h = hits[cur];
    feed.setHighlight(q ? { text: q, curChunk: h ? h.chunkId : null, curStart: h ? h.start : null } : null);
    if (h) feed.navigate(h);
    count.textContent = q ? (hits.length ? `${cur + 1}/${hits.length}` : '0') : '';
    wrap.toggleAttribute('data-none', !!q && !hits.length);
  }
  function run(v, at) {
    q = String(v || '').trim();
    hits = q ? feed.find({ text: q }) : [];
    cur = hits.length ? Math.min(Math.max(at, 0), hits.length - 1) : -1;
    show();
  }
  function step(d) { if (hits.length) { cur = (cur + d + hits.length) % hits.length; show(); } }

  const onKey = (e) => {
    if (e.key === 'Enter' || e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      step(e.key === 'ArrowUp' || (e.key === 'Enter' && e.shiftKey) ? -1 : 1);
    } else if (e.key === 'Escape' && tf.input.value) {
      e.preventDefault(); e.stopPropagation();
      tf.input.value = ''; run('', 0);
    }
  };
  tf.update({ onKey });
  tf.input.addEventListener('keydown', onKey);

  return {
    el: wrap,
    refresh() { if (q) run(q, cur); },
    destroy() {
      offLang();
      tf.input.removeEventListener('keydown', onKey);
      tf.input.title = '';
      tf.reset(); tf.node.remove(); TextField.release(tf);
    },
  };
}
