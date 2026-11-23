// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ВКЛАДКА «ПРОСМОТР ВЛОЖЕНИЯ» — бинарный чанк из ленты во вкладке справа просмотрщиком своего модуля (решение
   владельца 03.11): «Открыть» на карточке вложения, двойной щелчок по картинке, viewer.open() изнутри просмотрщика.
   Id вкладки — эпоха источника и ссылка на чанк. Ссылка уходит в команды без эпохи окна. */

import { bindText, t, T } from '../core/lang/index.js';
import { filesTexts as FT } from '../views/files/texts.js';
import { moduleViewers } from './module-viewers.js';
import { mountTextPreview, readTextPreview, textKind } from './text-preview.js';

export const CHUNK_TAB = 'chunk';
const sourceOf = key => key.slice(key.indexOf('/') + 1);

export function defineViewerKind(panel) {
  panel.defineKind(CHUNK_TAB, {
    title: key => moduleViewers()?.known(sourceOf(key))?.name || sourceOf(key).split(':').at(-1),
    create(key) {
      const el = document.createElement('div');
      el.className = 'panel-file';
      const body = document.createElement('div');
      body.className = 'panel-file__body';
      const box = document.createElement('div');
      box.className = 'panel-file__viewer';
      body.append(box); el.append(body);
      const origin = moduleViewers();
      const id = sourceOf(key);
      const epoch = Number(key.slice(0, key.indexOf('/')));
      let active = null, offSource = null;
      function note(text) {
        const p = document.createElement('div');
        p.className = 'panel-file__note';
        bindText(p, text);
        box.replaceChildren(p);
      }
      const fail = reason => note(T(FT.viewerFailed, { reason }));
      const current = () => origin === moduleViewers() && origin.sourceEpoch === epoch && origin.isCurrentSource(id);
      async function show() {
        if (active || !origin) return;
        if (!current()) { note(FT.attachmentChanged); return; }
        const session = { controller: new AbortController(), request: origin.detect(id), scope: null, view: null };
        active = session;
        offSource = origin.watchSource(() => { hide(); note(FT.attachmentChanged); });
        const ongoing = () => active === session && current();
        note(FT.loading);
        try {
          const result = await session.request.promise;
          if (!ongoing()) return;
          const info = origin.known(id) || { name: id.split(':').at(-1) };
          const hint = result.ambiguous ? null : result.type || result.hint || info?.hint;
          const entry = origin.match(hint);
          if (entry) {
            session.view = origin.mount(box, { entry, source: id, key: `chunk:${id}`, name: info?.name || id,
              size: result.size, onReady: () => box.querySelector(':scope > .panel-file__note')?.remove(),
              onError: err => fail(String(err?.message || err)) });
            return;
          }
          const kind = textKind(result, info);
          if (!kind) { note(FT.noAttachmentPreview); return; }
          session.scope = origin.previewScope(id);
          const text = await readTextPreview(origin, id, session.scope, result.size, session.controller.signal);
          if (!ongoing()) return;
          box.replaceChildren();
          session.view = mountTextPreview(box, id, text, kind);
        } catch (error) {
          session.scope?.close();
          if (!ongoing()) return;
          if (error.code === 'text-encoding') note(FT.attachmentEncoding);
          else if (error.code === 'too-large') note(FT.attachmentTooLarge);
          else if (error.code === 'changed') note(FT.attachmentChanged);
          else fail(error.code || t(FT.noAttachmentPreview));
        } finally { session.request.release(); }
      }
      function hide() {
        offSource?.();
        offSource = null;
        const session = active;
        active = null;
        session?.controller.abort();
        session?.request.release();
        session?.scope?.close();
        session?.view?.destroy();
        box.replaceChildren();
      }
      return { el, onShow: show, onHide: hide, destroy() { hide(); el.remove(); } };
    },
  });
  const viewers = moduleViewers();
  if (viewers) viewers.setOpener(source => panel.open(CHUNK_TAB, `${viewers.sourceEpoch}/${source}`));
}
