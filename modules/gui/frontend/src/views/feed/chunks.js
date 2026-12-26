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

   Служебное — под спойлер, свёрнутый по умолчанию (владелец, 29.10 и 30.10). Признаки — мета:
   - пачка роли (полулокальная мета модуля ролей role: проза роли, её права и запреты) — одна группа ленты (опция
     group либы, Л-39) с заголовком «Роль: имя»; пачка навыка (мета skill_name) — группа «Навык: имя». Группу даёт
     lm.meta.group = [код, имя] (feed-view.js);
   - право на тул (глобальная type = tool) — свой спойлер «право на инструмент», запрет — «запрет на инструмент».
     Запрет отличается только текстом права: это строгий YAML ядра (формат права, навык tool-rights) с ключом верхнего
     уровня deny: true — его и смотрим (одна строка формата, не текст модели; меты запрета у модуля ролей нет);
   - вызов тула (владелец 03.11: вызов и ответ — одним блоком снаружи сообщений) — не в сообщении: его чанки уходят в
     meta.callChunks, модель ленты (feed-model.js) показывает их отдельной строкой «вызов» под сообщением и кладёт её
     вместе с ответами в группу «Вызов тула …». Что такое вызов: чанк поля tool_calls (мета инференса inference.field)
     — сразу, с первого токена; текстовый вызов — когда под сообщением уже стоят слоты ответов распознавателя (мета
     answer, recognizer.tool): все его текстовые чанки, кроме размышления (где в тексте кончилась проза, окно не
     знает — текст модели не разбирает; метку вызова в потоке просили у распознавателя). Имена тулов — из слотов:
     calls (их собирает модель ленты).
   Спойлер — складка либы нашими маркерами FOLD_OPEN «код|имя» … FOLD_CLOSE (chunk-types.js); у сообщения-слота имя тула
   — lm.meta.answerTool, у вызова — lm.meta.calls.

   Теги размышлений в тексте модели (<think>…) разбирает модуль инференса: размышление приходит чанком с метой
   inference.field = thinking (решение владельца 30.10: фронтенд текст модели не разбирает). */

import { AUTHOR } from '../../world/world.js';
import { moduleViewers } from '../../viewers/module-viewers.js';

export const THINK_OPEN = '\uE000intergentum-think\uE001';
export const THINK_CLOSE = '\uE000/intergentum-think\uE001';
// спойлер служебного: захват — «код|имя» (right | deny | call); заголовок по нему — chunk-types.js
export const FOLD_OPEN = '\uE000intergentum-fold:*\uE001';
export const FOLD_CLOSE = '\uE000/intergentum-fold\uE001';
const foldOpen = (code, name) => FOLD_OPEN.replace('*', `${code}|${String(name || '').replace(/[\uE000\uE001|]/g, '')}`);
const FOLD_OPEN_RE = /intergentum-fold:[^]*/g;
export const stripFolds = (text) => text.replace(FOLD_OPEN_RE, '').split(FOLD_CLOSE).join('');

// Копируется представление сообщения, которое уже есть в ленте:
// текст с разметкой и имена вложений в исходном порядке.
export function messageClipboardText(message) {
  return (message.chunks || []).map(chunk => chunk.type === 'text'
    ? stripFolds(chunk.text || '').replaceAll(THINK_OPEN, '').replaceAll(THINK_CLOSE, '')
    : chunk.name || chunk.id || '').filter(Boolean).join('\n');
}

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
// группа ленты по мете сообщения → [код, имя] | null: пачка навыка (skill_name) или роли (role модуля ролей)
function messageGroup(m) {
  if (metaValue(m, 'compress.old_chunks', 'compress') === true) {
    const info = metaValue(m, 'compress.old_chunks.info', 'compress');
    return ['originals', info?.batch || messageKey(m)];
  }
  const skill = metaValue(m, 'skill_name');
  if (typeof skill === 'string' && skill) return ['skill', skill];
  const role = metaValue(m, 'role', 'roles');
  if (typeof role === 'string' && role) return ['role', role];
  return null;
}
// запрет — право со строкой формата «deny: true» на верхнем уровне строгого YAML (rights.deny_text модуля ролей)
const DENY_LINE = /^deny:[ \t]*true[ \t]*$/m;
// спойлер всего сообщения по его мете → [код, ''] | null: право — «право на инструмент», запрет — «запрет на
// инструмент». Проза роли и навыка своего спойлера не имеет: она внутри группы.
function messageFold(m) {
  if (metaValue(m, 'type') !== 'tool') return null;
  const deny = m.chunks.some((c) => c.kind === 'text' && DENY_LINE.test(c.text || ''));
  return [deny ? 'deny' : 'right', ''];
}

// Тип чанка либы по подсказке типа: картинки — свой тип с ленивым телом (chunk-types.js — imageComplex, тело — bodies.js), остальное — плашка «Скачать»
// (незарегистрированный тип у либы).
export const IMAGE_TYPE = 'body-image';
// вложение с просмотрщиком модуля, которое модуль не показывает прямо в ленте: карточка «Открыть» / «Скачать»
export const VIEWER_CARD = 'intergentum-viewer-card';
export const CONTENT_TYPE = 'intergentum-content';
const isImage = (hint) => typeof hint === 'string' && /^image\/(png|jpe?g|gif|webp|avif|bmp)$/i.test(hint);

export function messageKey(m) { return m.id || `${m.slot}:${m.sgen}`; }

// сообщение ещё пишется моделью (мета модуля инференса)
export const isReceiving = (m) => (m.meta || []).some((e) => e.name === 'inference.token_receiving' && e.value === true);


/* Чанк модели → чанк либы. msgKey — ключ сообщения (для id чанка без своего id: состояние складок в банке либы). */
// Те же границы имени и UTF-8, что в kernel.entities.chunks. В запросах тела сохраняется внутренний ID.
const referencePart = (s) => Array.from(s, ch => /[\p{L}\p{N}._-]/u.test(ch) ? ch :
  Array.from(new TextEncoder().encode(ch), b => '%' + b.toString(16).padStart(2, '0').toUpperCase()).join('')).join('');

export function attachmentReference(id, ext) {
  if (!id?.startsWith('chunk_') || !ext) return null;
  const [head, encoded] = id.slice(6).split('__');
  let tail = '';
  if (encoded) {
    try {
      const bytes = Uint8Array.from(atob(encoded.replaceAll('-', '+').replaceAll('_', '/')), c => c.charCodeAt(0));
      tail = '__' + referencePart(new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes));
    } catch { return null; }
  }
  return 'attach_' + head + tail + '.' + referencePart(ext);
}

export function toLibChunk(c, msg, index) {
  const refName = attachmentReference(c.id, c.ext);
  if (c.kind === 'text') return { type: 'text', id: refName || c.id || `${messageKey(msg)}#${index}`, text: c.text || '' };
  // имя файла — id чанка (по канону оканчивается расширением); нет расширения — добавить из ext
  const base = c.id || 'file';
  const name = refName || (c.ext && !base.toLowerCase().endsWith(`.${c.ext.toLowerCase()}`) ? `${base}.${c.ext}` : base);
  // id бинарного чанка у либы — имя файла: по нему либа подписывает плашку «Скачать» (своего id у чанка нет — имя
  // с ключом сообщения, чтобы не совпасть с чужим)
  const id = c.id ? name : `${messageKey(msg)}#${index}${c.ext ? '.' + c.ext : ''}`;
  // где взять тело (mirror.fetchBody); cid — id чанка ядра, если он есть: ключ кэша тел, который переживает I-кадр
  // (слоты сообщений в нём выдаются заново — ключ «слот:поколение» сменился бы, и тело грузилось бы второй раз)
  const ref = { slot: msg.slot, sgen: msg.sgen, index, cid: c.id || null,
    activity: msg.activity, message: msg.id, version: c.previewVersion };
  // Просмотрщик модуля (решение владельца 03.11; viewers/module-viewers.js): источник — id чанка ядра. Модуль сказал
  // «прямо в ленте» (inline) — песочница просмотрщика в строке; иначе — карточка «Открыть» (вкладка справа). Картинки
  // лента рисует сама (дёшево и сразу, без «щёлкни — загрузить»): их просмотрщик — по двойному щелчку, во вкладке.
  return { type: c.id ? CONTENT_TYPE : 'blob', id, source: c.id, mime: c.hint || null,
    size: c.size, name, ref };
}

export function resolveLibChunk(c, result) {
  const viewers = moduleViewers();
  const hint = result.ambiguous ? null : result.type || result.hint || c.mime;
  const entry = viewers && hint ? viewers.match(hint) : null;
  if (typeof c.source === 'string') viewers?.remember(c.source, { hint, name: c.name, size: c.size });
  if (isImage(hint)) return { ...c, type: IMAGE_TYPE, mime: hint };
  if (entry && entry.inline) return { ...viewers.libChunk({ key: c.id, entry, source: c.source,
    name: c.name, size: c.size }), mime: hint, ref: c.ref };
  return { ...c, type: VIEWER_CARD, mime: hint, cid: c.source };
}

/* Сообщение модели → сообщение либы. who(authorId) → { nature: 'agent'|'tool', name } — кто автор (из зеркала);
   calls — имена тулов слотов ответов сразу под сообщением (null — их нет; feed-model.js). */
export function toLibMessage(m, who, calls = null) {
  const chunks = [];
  const receiving = isReceiving(m);
  const answerTool = answerToolOf(m);
  // весь текст — под спойлер: право или запрет; текстовый вызов (под сообщением слоты, своего поля вызова нет)
  const whole = answerTool === null ? messageFold(m) : null;
  const nativeCall = m.chunks.some((c) => c.kind === 'text' && c.field === 'tool_calls');
  const textCall = !whole && !nativeCall && !!(calls && calls.length);
  const callChunks = [];
  // правка (message-edit.js): откуда наследовать мету текстам и какие чанки вызова вернуть на место
  const edit = { count: m.chunks.length, thinkingFrom: null, textFrom: null, calls: [] };
  for (let i = 0; i < m.chunks.length; i++) {
    const c = m.chunks[i];
    if (!(c.kind === 'text' && c.thinking)) {
      const lc = toLibChunk(c, m, i);
      if (lc.type === 'text' && lc.text && !whole && (c.field === 'tool_calls' || textCall)) {
        callChunks.push({ ...lc, raw: true });     // вызов — буквально: разметкой его не читаем
        edit.calls.push({ index: i, id: c.id || null });
        continue;
      }
      if (c.kind === 'text' && edit.textFrom === null) edit.textFrom = i;
      if (lc.type === 'text' && lc.text) {
        const fold = whole;
        // складка закрыта всегда: служебное не «пишется» (вызов модели допишется — сообщение заменится целиком)
        if (fold) lc.text = foldOpen(fold[0], fold[1]) + lc.text + FOLD_CLOSE;
      }
      chunks.push(lc);
      continue;
    }
    if (edit.thinkingFrom === null) edit.thinkingFrom = i;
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
    // правка — у сообщения с id ядра, которое уже дописано (пишущееся заменяется целиком — правка потерялась бы)
    // удаление — у любого сообщения с id ядра (защиту решает бекенд — решение владельца 12.11)
    id: messageKey(m), author, nature, name, chunks, chars, editable: !!m.id && !receiving, deletable: !!m.id,
    meta: { slot: m.slot, sgen: m.sgen, authorKind: m.authorKind, timeUs: m.timeUs, answerTool, calls, edit,
      group: answerTool === null ? messageGroup(m) : null, callChunks: callChunks.length ? callChunks : null },
  };
}

export const isServiceMessage = (lm) => !!lm && lm.meta && lm.meta.authorKind === AUTHOR.SERVICE;
