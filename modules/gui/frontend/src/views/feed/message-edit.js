// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПРАВКА СООБЩЕНИЯ — чанки редактора ленты → части команды edit_message (решение владельца 12.11; бекенд —
   server/edits.py).

   Редактор либы отдаёт чанки поля: текст склеен в один чанк на участок между вложениями (свойства текстовых чанков
   — от первого загруженного, поэтому на них не опираемся), вложения — те же записи, что ушли в редактор
   (у тела из ленты — ref: номер чанка в сообщении ядра), новый файл — запись с file.

   Текст режется по нашим маркерам: размышление (THINK_OPEN … THINK_CLOSE; незакрытое — до конца текста) — часть
   с from = первый чанк размышления сообщения (бекенд копирует его с новым текстом — мета инференса «это размышление»
   переезжает как есть); остальное — from = первый текстовый чанк сообщения. Перевод строки, которым редактор
   разделил соседние текстовые чанки (размышление и текст за ним), снимается. Маркеры складки служебного (право,
   запрет) — оформление окна, не текст: снимаются.

   Чанки вызова тула в редактор не попадают (они в строке вызова под сообщением) — возвращаются на место ссылками
   в конце: так их пишет модуль инференса (вызов — последним).

   edit — lm.meta.edit (chunks.js): { count, thinkingFrom, textFrom, calls: [{ index, id }] }.
   → { parts, files }: parts — части команды; у нового файла часть { kind: 'file', file, name, hint } — владелец
   заменит её на { kind: 'upload', upload } после загрузки. Вложение, которое не узнать, — исключение (молча не
   теряем). */

import { THINK_OPEN, THINK_CLOSE, FOLD_CLOSE } from './chunks.js';

const FOLD_OPEN_RE = /intergentum-fold:[^]*/g;
const stripFolds = (text) => text.replace(FOLD_OPEN_RE, '').split(FOLD_CLOSE).join('');

/* Текст редактора → участки [{ thinking, text }] по маркерам размышления. */
export function splitThinking(text) {
  const out = [];
  let rest = text, inside = false;
  while (rest.length) {
    const mark = inside ? THINK_CLOSE : THINK_OPEN;
    const at = rest.indexOf(mark);
    const piece = at < 0 ? rest : rest.slice(0, at);
    out.push({ thinking: inside, text: piece });
    if (at < 0) break;
    rest = rest.slice(at + mark.length);
    inside = !inside;
  }
  // разделитель редактора между соседними текстовыми чанками — один перевод строки на стыке с размышлением
  for (let i = 0; i < out.length; i++) {
    const seg = out[i];
    if (seg.thinking) continue;
    if (i > 0 && seg.text.startsWith('\n')) seg.text = seg.text.slice(1);
    if (i + 1 < out.length && seg.text.endsWith('\n')) seg.text = seg.text.slice(0, -1);
  }
  return out.filter((seg) => seg.text.length > 0);
}

export function editParts(chunks, edit) {
  const parts = [];
  for (const c of chunks || []) {
    if (c.type === 'text') {
      for (const seg of splitThinking(stripFolds(c.text || ''))) {
        const from = seg.thinking ? edit.thinkingFrom : edit.textFrom;
        parts.push(from === null || from === undefined ? { kind: 'text', text: seg.text } : { kind: 'text', text: seg.text, from });
      }
      continue;
    }
    if (c.file) { parts.push({ kind: 'file', file: c.file, name: c.id || c.file.name, hint: c.mime || c.file.type || null }); continue; }
    if (c.ref && Number.isInteger(c.ref.index)) { parts.push({ kind: 'chunk', index: c.ref.index, id: c.ref.cid || null }); continue; }
    throw new Error(`вложение «${c.id || '?'}» не узнано: правка не отправлена`);
  }
  for (const call of edit.calls || []) parts.push({ kind: 'chunk', index: call.index, id: call.id });
  return parts;
}
