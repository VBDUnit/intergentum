// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* СООБЩЕНИЕ МОДЕЛИ → СООБЩЕНИЕ ЛИБЫ (CONTROLS_GUIDE либы, 10.2 и 11).

   Сообщение модели (зеркало, world/core.js plainMessage): { slot, sgen, id, authorKind, author, timeUs, gen, chunks }.
   Чанк модели: { kind: 'text', id, hint, ext, text } | { kind: 'binary', id, hint, ext, size, body }.

   Сообщение либы (MessageRow): { id, author, nature, name, chunks, chars, editable, meta }. Здесь только данные:
   никаких надписей интерфейса (их добавляет лента: подвал, плашка служебных — центр языка и словарь либы).

   Ключ сообщения в ленте — id сообщения ядра (переживает I-кадр и перезагрузку слотов); нет id — «слот:поколение».

   Размышление модели (Р-10): бекенд кладёт его отдельным текстовым чанком с метой thinking (у чанка модели —
   thinking: true). Подряд идущие такие чанки — одна складка: здесь они склеиваются в один текстовый чанк либы,
   обёрнутый нашими маркерами складки (символы личного пользования Юникода — в тексте модели их не бывает; паттерн
   складки задан в chunk-types.js). Текст модели внутри — дословно. Складка закрыта, когда за ней в сообщении есть
   другой чанк; размышление — последний чанк сообщения — складка открытая (либа её мигает: «модель ещё думает»). */

import { AUTHOR } from '../../world/world.js';

export const THINK_OPEN = '\uE000fmaos-think\uE001';
export const THINK_CLOSE = '\uE000/fmaos-think\uE001';

// Тип чанка либы по подсказке типа: картинки — свой тип с ленивым телом (chunk-types.js — imageComplex, тело — bodies.js), остальное — плашка «Скачать»
// (незарегистрированный тип у либы).
export const IMAGE_TYPE = 'body-image';
const isImage = (hint) => typeof hint === 'string' && /^image\/(png|jpe?g|gif|webp|avif|bmp)$/i.test(hint);

export function messageKey(m) { return m.id || `${m.slot}:${m.sgen}`; }

/* Чанк модели → чанк либы. msgKey — ключ сообщения (для id чанка без своего id: состояние складок в банке либы). */
export function toLibChunk(c, msg, index) {
  if (c.kind === 'text') return { type: 'text', id: c.id || `${messageKey(msg)}#${index}`, text: c.text || '' };
  // имя файла — id чанка (по канону оканчивается расширением); нет расширения — добавить из ext
  const base = c.id || 'file';
  const name = c.ext && !base.toLowerCase().endsWith(`.${c.ext.toLowerCase()}`) ? `${base}.${c.ext}` : base;
  // id бинарного чанка у либы — имя файла: по нему либа подписывает плашку «Скачать» (своего id у чанка нет — имя
  // с ключом сообщения, чтобы не совпасть с чужим)
  const id = c.id ? name : `${messageKey(msg)}#${index}${c.ext ? '.' + c.ext : ''}`;
  const ref = { slot: msg.slot, sgen: msg.sgen, index };   // где взять тело (mirror.fetchBody)
  if (isImage(c.hint)) return { type: IMAGE_TYPE, id, mime: c.hint, size: c.size, name, ref };
  return { type: 'blob', id, mime: c.hint || null, size: c.size, name, ref };
}

/* Сообщение модели → сообщение либы. who(authorId) → { nature: 'agent'|'tool', name } — кто автор (из зеркала). */
export function toLibMessage(m, who) {
  const chunks = [];
  for (let i = 0; i < m.chunks.length; i++) {
    const c = m.chunks[i];
    if (!(c.kind === 'text' && c.thinking)) { chunks.push(toLibChunk(c, m, i)); continue; }
    let j = i, text = THINK_OPEN;
    while (j < m.chunks.length && m.chunks[j].kind === 'text' && m.chunks[j].thinking) text += m.chunks[j++].text || '';
    if (j < m.chunks.length) text += THINK_CLOSE;
    chunks.push({ type: 'text', id: c.id || `${messageKey(m)}#${i}`, text, thinking: true });
    i = j - 1;
  }
  let chars = 0;
  for (const c of chunks) if (c.type === 'text') chars += c.text.length;
  let author, nature = 'tool', name = '';
  if (m.authorKind === AUTHOR.ACTIVITY && m.author) {
    author = m.author;
    const w = who(m.author);
    nature = w.nature; name = w.name;
  } else author = m.authorKind === AUTHOR.SERVICE ? '~service' : '~none';
  return {
    id: messageKey(m), author, nature, name, chunks, chars, editable: false,
    meta: { slot: m.slot, sgen: m.sgen, authorKind: m.authorKind, timeUs: m.timeUs },
  };
}

export const isServiceMessage = (lm) => !!lm && lm.meta && lm.meta.authorKind === AUTHOR.SERVICE;
