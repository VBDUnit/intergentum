// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ВИД «MARKDOWN» — MdEditor либы: разметка с подсветкой / оформление (режим помнится в браузере, editors.js), картинки и
   ссылки md (md-assets.js): относительная ссылка — открыть файл во вкладке, #якорь — к заголовку, внешняя — с
   подтверждением. */

import { pointerKey } from '../../../vendor/controls/l1/input.js';
import { MdEditor } from '../../../vendor/controls/l4/md_editor.js';
import { Button } from '../../../vendor/controls/l4/button.js';
import { t, Lang } from '../../core/lang/index.js';
import { filesTexts as FT } from '../../views/files/texts.js';
import { mdMode, rememberMdMode } from '../editors.js';
import { createMdAssets, slugOf, isExternal } from '../md-assets.js';

export const mdView = {
  id: 'md',
  title: FT.viewMd,
  match: { ext: ['md', 'markdown'], text: true },
  needs: 'text',
  covers: ['text'],            // своя «Разметка» — это и есть текст: второй кнопки про то же не нужно
  create({ host, tools, fdoc, file, files, commands, panel }) {
    const doc = fdoc.doc;
    const assets = createMdAssets({ id: file.id, files, commands });
    const view = new MdEditor({ host, doc, mode: mdMode(), readOnly: fdoc.readOnly, wrap: true, lineNumbers: false,
      resolveAsset: (ref, { signal }) => assets.image(ref, signal),
      onLink: (href) => openLink(href),
      onModeChange: (m) => { rememberMdMode(m); sync(); } });
    const modeBtn = Button.lease();
    modeBtn.mount(tools, { variant: 'ghost', onClick: e => { view.toggleMode(); view.focus(pointerKey(e)); } });
    const sync = () => modeBtn.update({ label: t(view.mode === 'code' ? FT.modeRich : FT.modeCode), title: t(FT.modeHint) });
    sync();
    const offLang = Lang.watch(sync);
    const offRo = fdoc.onReadOnly((ro) => view.update({ readOnly: ro }));

    async function openLink(href) {
      if (!href) return;
      if (isExternal(href)) {
        if (window.confirm(t(FT.externalLink, { href }))) window.open(href, '_blank', 'noopener,noreferrer');
        return;
      }
      if (href.startsWith('#')) { goAnchor(href.slice(1)); return; }
      const e = await assets.resolve(href);
      if (e && e.kind === 'f') panel.open('file', e.id);
    }
    function goAnchor(anchor) {
      let want;
      try { want = decodeURIComponent(anchor).toLowerCase(); } catch (e) { want = anchor.toLowerCase(); }
      for (let i = 0, n = doc.lineCount; i < n; i++) {
        const m = /^#{1,6}\s+(.*?)\s*#*\s*$/.exec(doc.line(i));
        if (m && slugOf(m[1]) === want) { view.scrollToLine(i, 'start'); view.setSelection(doc.lineStart(i), doc.lineStart(i)); return; }
      }
    }

    let state = null;
    return {
      onShow() { view.onShow('file:' + file.id, { lod: 2, state }); },
      onHide() { state = view.onHide(); },
      focus(key) { view.focus(key); },
      get editor() { return view; },
      destroy() {
        offLang(); offRo();
        modeBtn.unmount(); modeBtn.node.remove(); Button.release(modeBtn);
        view.destroy(); assets.destroy();
      },
    };
  },
};
