// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Текстовое вложение живёт в аренде представления, без файлового источника и разрешения относительных ссылок.

import { TextDoc } from '../../vendor/controls/l1/text_doc.js';
import { RichMd } from '../../vendor/controls/l4/rich_md.js';
import { EDIT_MAX, extOf } from '../files/editors.js';
import { createTextControl } from '../files/views/text-view.js';
import { previewError } from './preview-transfer.js';

const UTF8 = new TextDecoder('utf-8', { fatal: true });
const binaryControls = /[\x00-\x08\x0b\x0e-\x1f\x7f]/;

export function textKind(result, info) {
  if (result.ambiguous) return null;
  const ext = String(result.extension || extOf(info?.name)).toLowerCase();
  const markdown = ext === 'md' || ext === 'markdown';
  const hint = (result.type || result.hint || info?.hint || '').toLowerCase();
  if (hint.startsWith('text/')) return hint === 'text/markdown' || markdown ? 'markdown' : 'text';
  if (result.type || (hint && hint !== 'application/octet-stream')) return null;
  return markdown ? 'markdown' : ext === 'txt' ? 'text' : null;
}

export async function readTextPreview(viewers, source, scope, size, signal) {
  if (!Number.isSafeInteger(size) || size < 0) throw previewError('failed');
  if (size > EDIT_MAX) throw previewError('too-large');
  await scope.waitForMemory(size * 4, signal);
  const bytes = await viewers.body(source, scope, signal);
  if (bytes.byteLength !== size) throw previewError('changed');
  let text;
  try { text = UTF8.decode(bytes); }
  catch (error) {
    if (error instanceof TypeError) throw previewError('text-encoding');
    throw error;
  }
  if (binaryControls.test(text)) throw previewError('text-encoding');
  let lines = 1;
  for (let i = 0; i < text.length; i++) {
    if (text[i] === '\n' || (text[i] === '\r' && text[i + 1] !== '\n')) lines++;
  }
  // Учитываем массив строк и индексы виртуального текстового вида до создания модели.
  await scope.waitForMemory(size * 4 + lines * 64, signal);
  scope.complete();
  return text;
}

export function mountTextPreview(host, source, text, kind) {
  const doc = new TextDoc(text);
  const view = kind === 'markdown' ? new RichMd({ host, doc, readOnly: true, wrap: true })
    : createTextControl({ host, doc, readOnly: true });
  view.onShow('chunk:' + source, { lod: 2 });
  return view;
}
