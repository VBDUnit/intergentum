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
   складки задан в chunk-types.js). Текст модели внутри — дословно. Складка открытая (либа её мигает: «модель ещё
   думает»), только пока размышление — последний чанк сообщения и сообщение ещё пишется (полулокальная мета инференса
   inference.token_receiving = true); иначе — закрыта.

   Служебное — под спойлер, свёрнутый по умолчанию (владелец, 29.10). Признаки — только мета, текст не разбирается:
   - роль: проза и права роли (полулокальная мета модуля ролей role) — заголовок «имя роли»;
   - навык: проза и права навыка (мета skill_name) — «навык: имя»;
   - прочие права на тул (глобальная type = tool) — «права на тул»;
   - вызов тула: чанк поля tool_calls (мета инференса inference.field) — только он; текстовый вызов — сообщение, под
     которым стоят слоты ответов распознавателя (мета answer, recognizer.tool) — все его текстовые чанки. Имена тулов
     для заголовка — из слотов: calls (их собирает модель ленты, feed-model.js).
   Спойлер — складка либы нашими маркерами FOLD_OPEN «код|имя» … FOLD_CLOSE (chunk-types.js); у сообщения-слота имя тула
   — lm.meta.answerTool, у вызова — lm.meta.calls.

   Запасной путь (владелец, 29.10): модель прислала размышление тегами прямо в тексте (<think>…</think>, <thinking>…) —
   складка по этим тегам (chunk-types.js). Сообщение уже не пишется, а тег не закрыт — закрывается здесь, иначе
   складка мигала бы вечно. Основной путь — вынос размышления модулем инференса. */

import { AUTHOR } from '../../world/world.js';

export const THINK_OPEN = '\uE000fmaos-think\uE001';
export const THINK_CLOSE = '\uE000/fmaos-think\uE001';
// спойлер служебного: захват — «код|имя» (role | skill | rights | call); заголовок по нему — chunk-types.js
export const FOLD_OPEN = '\uE000fmaos-fold:*\uE001';
export const FOLD_CLOSE = '\uE000/fmaos-fold\uE001';
const foldOpen = (code, name) => FOLD_OPEN.replace('*', `${code}|${String(name || '').replace(/[\uE000\uE001|]/g, '')}`);

const metaValue = (m, name, owner) => {
  for (const e of m.meta || []) if (e.name === name && (owner === undefined || e.owner === owner)) return e.value;
  return undefined;
};
// слот ответа распознавателя → имя тула; иначе null
export function answerToolOf(m) {
  if (metaValue(m, 'answer', 'recognizer') !== true) return null;
  const tool = metaValue(m, 'recognizer.tool', 'recognizer');
  return typeof tool === 'string' ? tool : '';
}
// спойлер всего сообщения по его мете → [код, имя] | null
function messageFold(m) {
  const skill = metaValue(m, 'skill_name');
  if (typeof skill === 'string' && skill) return ['skill', skill];
  const role = metaValue(m, 'role', 'roles');
  if (typeof role === 'string' && role) return ['role', role];
  if (metaValue(m, 'type') === 'tool') return ['rights', ''];
  return null;
}

// Тип чанка либы по подсказке типа: картинки — свой тип с ленивым телом (chunk-types.js — imageComplex, тело — bodies.js), остальное — плашка «Скачать»
// (незарегистрированный тип у либы).
export const IMAGE_TYPE = 'body-image';
const isImage = (hint) => typeof hint === 'string' && /^image\/(png|jpe?g|gif|webp|avif|bmp)$/i.test(hint);

export function messageKey(m) { return m.id || `${m.slot}:${m.sgen}`; }

// сообщение ещё пишется моделью (мета модуля инференса)
export const isReceiving = (m) => (m.meta || []).some((e) => e.name === 'inference.token_receiving' && e.value === true);

// теги размышлений, которые модели пишут прямо в текст (запасной путь; паттерны складок — chunk-types.js)
export const RAW_THINK_TAGS = ['think', 'thinking'];
function closeRawThink(text) {
  let out = text;
  for (const tag of RAW_THINK_TAGS) if (out.lastIndexOf(`<${tag}>`) > out.lastIndexOf(`</${tag}>`)) out += `</${tag}>`;
  return out;
}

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

/* Сообщение модели → сообщение либы. who(authorId) → { nature: 'agent'|'tool', name } — кто автор (из зеркала);
   calls — имена тулов слотов ответов сразу под сообщением (null — их нет; feed-model.js). */
export function toLibMessage(m, who, calls = null) {
  const chunks = [];
  const receiving = isReceiving(m);
  const answerTool = answerToolOf(m);
  // весь текст — под спойлер: роль, навык, права; текстовый вызов (под сообщением слоты, своего поля вызова нет)
  const whole = answerTool === null ? messageFold(m) : null;
  const nativeCall = m.chunks.some((c) => c.kind === 'text' && c.field === 'tool_calls');
  const callName = calls && calls.length ? calls.join(', ') : '';
  const wholeFold = whole || (calls && calls.length && !nativeCall ? ['call', callName] : null);
  for (let i = 0; i < m.chunks.length; i++) {
    const c = m.chunks[i];
    if (!(c.kind === 'text' && c.thinking)) {
      const lc = toLibChunk(c, m, i);
      if (lc.type === 'text' && !receiving) lc.text = closeRawThink(lc.text);
      if (lc.type === 'text' && lc.text) {
        const fold = c.field === 'tool_calls' ? ['call', callName] : wholeFold;
        // складка закрыта всегда: служебное не «пишется» (вызов модели допишется — сообщение заменится целиком)
        if (fold) lc.text = foldOpen(fold[0], fold[1]) + lc.text + FOLD_CLOSE;
      }
      chunks.push(lc);
      continue;
    }
    let j = i, text = THINK_OPEN;
    while (j < m.chunks.length && m.chunks[j].kind === 'text' && m.chunks[j].thinking) text += m.chunks[j++].text || '';
    if (j < m.chunks.length || !receiving) text += THINK_CLOSE;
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
    meta: { slot: m.slot, sgen: m.sgen, authorKind: m.authorKind, timeUs: m.timeUs, answerTool, calls },
  };
}

export const isServiceMessage = (lm) => !!lm && lm.meta && lm.meta.authorKind === AUTHOR.SERVICE;
