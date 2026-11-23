// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ВИД «ТЕКСТ» — SyntaxView либы над моделью документа: номера строк, перенос, подсветка по расширению, если для него
   зарегистрирован синтаксис (editors.js, registerSyntax; TOML — свой). Подходит любому текстовому файлу. */

import { filesTexts as FT } from '../../views/files/texts.js';
import { SyntaxView } from '../../../vendor/controls/l4/syntax_view.js';
import { syntaxFor } from '../editors.js';

export function createTextControl({ host, doc, ext, readOnly }) {
  const syntax = syntaxFor(ext);
  return new SyntaxView({ host, doc, syntax: syntax ? syntax.make() : null, readOnly, wrap: true, lineNumbers: true });
}

export const textView = {
  id: 'text',
  title: FT.viewText,
  match: { text: true },
  needs: 'text',
  // подпись в «Открыть как…»: «Текст (TOML)», если есть подсветка
  label(d) { const s = syntaxFor(d.ext); return s ? s.title : null; },
  create({ host, fdoc, file }) {
    const view = createTextControl({ host, doc: fdoc.doc, ext: file.ext, readOnly: fdoc.readOnly });
    const offRo = fdoc.onReadOnly((ro) => view.update({ readOnly: ro }));
    let state = null;
    return {
      onShow() { view.onShow('file:' + file.id, { lod: 2, state }); },
      onHide() { state = view.onHide(); },
      focus() { view.focus && view.focus(); },
      // к строке (с 1): ошибка разбора при сохранении
      goTo(line) {
        const i = Math.max(0, Math.min(fdoc.doc.lineCount - 1, line - 1));
        view.scrollToLine(i, 'center');
        view.setSelection(fdoc.doc.lineStart(i), fdoc.doc.lineStart(i) + fdoc.doc.line(i).length);
        view.focus && view.focus();
      },
      destroy() { offRo(); view.destroy(); },
    };
  },
};
