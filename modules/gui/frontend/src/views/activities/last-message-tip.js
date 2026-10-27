// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПОДСКАЗКА «ПОСЛЕДНЕЕ СООБЩЕНИЕ» У СТРОКИ ДЕРЕВА (владелец, 13.10.2026).

   Наведение на строку активности — через DELAY_MS рядом с деревом (справа от строки) появляется последнее сообщение её
   ленты: первая строка — автор и время, дальше текст. Размышление модели — с пометкой, вложения — по имени. Длинное —
   конец сообщения (в стриме интересен хвост), не больше CAP символов; переносы — примерно каждые WRAP символов по
   границе слова. Пустая лента — «(в ленте нет сообщений)».

   Дёшево: работает только строка под мышью. Модель ленты берётся из общего реестра (feed-models.js) при наведении и
   отдаётся при уходе — подписка не больше одной; если лента этой активности уже открыта в графе, модель общая.
   Стрим: модель допечатывает хвост по такту, мы перерисовываем подсказку не чаще раза в кадр — текст идёт вживую.

   Своя подсказка, а не Tooltip либы: та узкая (max-width 260px) и встаёт над целью; здесь нужна широкая, сбоку от
   дерева, с переводами строк. Вид — по теме (тёмная в тёмной), как подсказки движка у курсора. */

import { t, Lang, format } from '../../core/lang/index.js';
import { activitiesTexts as AT } from './texts.js';

const DELAY_MS = 400, CAP = 600, WRAP = 100, GAP = 10;

// перенос по границе слова примерно каждые WRAP символов; свои переводы строк сохраняются
function wrap(text) {
  const out = [];
  for (const line of text.split('\n')) {
    let s = line;
    while (s.length > WRAP) {
      let k = s.lastIndexOf(' ', WRAP);
      if (k < WRAP * 0.6) k = WRAP;
      out.push(s.slice(0, k).trimEnd());
      s = s.slice(k).trimStart();
    }
    out.push(s);
  }
  return out.join('\n');
}

function bodyOf(m) {
  const parts = [];
  for (const c of m.chunks || []) {
    if (c.type === 'text') { if (c.text) parts.push(c.thinking ? t(AT.tipThinking, { text: c.text }) : c.text); }
    else parts.push(t(AT.tipAttachment, { name: c.name || c.id || '?' }));
  }
  let s = parts.join('\n').trim();
  if (s.length > CAP) s = '…' + s.slice(s.length - CAP).replace(/^\S*\s/, '');
  return wrap(s);
}

function textOf(list) {
  const m = list[list.length - 1];
  if (!m) return t(AT.tipEmpty);
  const us = m.meta && m.meta.timeUs;
  const time = us ? format.date(us / 1000, { timeStyle: 'short' }) : '';
  // автор: подпись активности; сообщение без автора (служебное, authorKind none) — «система»
  const author = m.name || (m.author && !String(m.author).startsWith('~') ? m.author : t(AT.tipSystem));
  const head = [author, time].filter(Boolean).join(' · ');
  const body = bodyOf(m);
  return head ? head + '\n' + body : body;
}

export function createLastMessageTip(feeds, rowElOf) {
  const el = document.createElement('div');
  el.className = 'last-msg-tip';
  el.setAttribute('role', 'tooltip');
  el.hidden = true;
  document.body.appendChild(el);

  let id = null, model = null, off = null, timer = 0, raf = 0, shown = false;

  function place() {
    const row = id && rowElOf(id);
    if (!row) { el.hidden = true; shown = false; return; }
    const r = row.getBoundingClientRect(), panel = row.closest('.activity-tree') || row;
    const pr = panel.getBoundingClientRect();
    el.hidden = false;
    const w = el.offsetWidth, h = el.offsetHeight;
    let x = pr.right + GAP;
    if (x + w > innerWidth - 4) x = Math.max(4, r.left - w - GAP);
    const y = Math.max(4, Math.min(innerHeight - h - 4, r.top));
    el.style.transform = `translate(${Math.round(x)}px, ${Math.round(y)}px)`;
  }
  function render() {
    raf = 0;
    if (!shown || !model) return;
    el.textContent = model.ready ? textOf(model.list) : '…';
    place();
  }
  const later = () => { if (!raf) raf = requestAnimationFrame(render); };
  // сток модели ленты: любое изменение — перерисовать в следующем кадре
  const sink = { reset: later, append: later, insert: later, remove: later, changed: later, tail: later };

  function clear() {
    clearTimeout(timer); timer = 0;
    if (raf) { cancelAnimationFrame(raf); raf = 0; }
    if (off) { off(); off = null; }
    if (model) { feeds.release(id); model = null; }
    id = null; shown = false; el.hidden = true;
  }

  const offLang = Lang.watch(() => { if (shown) later(); });

  return {
    // строка под мышью: id активности или null
    hover(next) {
      if (next === id) return;
      clear();
      if (!next) return;
      id = next;
      model = feeds.acquire(id);
      off = model.attach(sink);
      timer = setTimeout(() => { timer = 0; shown = true; render(); }, DELAY_MS);
    },
    hide: clear,
    destroy() { clear(); offLang(); el.remove(); },
  };
}
