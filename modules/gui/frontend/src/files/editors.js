// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* РЕДАКТОР ТЕКСТА: потолок правки, подсветки по расширению, режим md.

   Какой ВИД открыть для файла — реестр видов. Здесь — подсветка: это не
   вид, а параметр вида «текст» — registerSyntax(['toml'], () => new TomlSyntax(), 'TOML').

   Режим md по умолчанию — разметка; человек переключил — запоминаем в браузере и следующий md открываем так же. */

const SYNTAX = new Map();            // расширение → { make: () => Syntax, title }
const MD_MODE_KEY = 'intergentum.editor.md_mode';

export const EDIT_MAX = 10 * 1024 * 1024;   // правка — до 10 МБ; больше — только начало, только чтение

export { extOf } from './views/registry.js';

export function registerSyntax(exts, make, title = null) {
  for (const e of exts) SYNTAX.set(e.toLowerCase(), { make, title: title || e.toUpperCase() });
}
// → { make, title } | null
export const syntaxFor = (ext) => SYNTAX.get(String(ext || '').toLowerCase()) || null;

// режим md: 'code' (разметка) | 'rich' (оформление)
export function mdMode() {
  try { return localStorage.getItem(MD_MODE_KEY) === 'rich' ? 'rich' : 'code'; } catch (e) { return 'code'; }
}
export function rememberMdMode(mode) {
  try { localStorage.setItem(MD_MODE_KEY, mode === 'rich' ? 'rich' : 'code'); } catch (e) { /* без запоминания */ }
}
