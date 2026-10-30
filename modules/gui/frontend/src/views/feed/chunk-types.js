// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ТИПЫ ЧАНКОВ ЛЕНТЫ — что регистрирует приложение в реестре либы (CONTROLS_GUIDE 11.3). Либа рисует только то, что
   зарегистрировано; остальное — плашка «Скачать» (onDownload ленты).

   - 'text' — текстовый комплекс либы (markdown, стрим-путь, складки).
   - IMAGE_TYPE — картинка с ленивым телом (bodies.js): просмотрщик картинок либы (ImageChunk), которому чанк
     подставляется с адресом тела, когда тело пришло. Тело запрашивается при монтировании — то есть только для
     чанков в окне ленты; на силуэте (LOD 0) — не запрашивается вовсе.

   Складка размышлений (TextChunk.setFolds): по нашим маркерам, которыми chunks.js обёртывает чанки-размышления
   (Р-10). Теги моделей (<think>) фронтенд не разбирает — это делает модуль инференса (решение владельца 30.10).
   Спойлеры служебного (право, запрет, вызов тула; владелец, 29.10 и 30.10) — складка нашими маркерами с захватом «код|имя»
   (chunks.js), заголовок — foldTitle на языке окна. */

import { ChunkRegistry } from '../../../vendor/controls/l4/chunk_host.js';
import { TextChunk } from '../../../vendor/controls/l4/chunk_text.js';
import { ImageChunk } from '../../../vendor/controls/l4/chunk_image.js';
import { IMAGE_TYPE, THINK_OPEN, THINK_CLOSE, FOLD_OPEN, FOLD_CLOSE } from './chunks.js';
import { t } from '../../core/lang/index.js';
import { feedTexts } from './texts.js';

let installed = false;

export function installChunkTypes(bodies) {
  if (installed) return;
  installed = true;
  ChunkRegistry.register(TextChunk.type, TextChunk);
  ChunkRegistry.register(IMAGE_TYPE, imageComplex(bodies));
  const title = () => t(feedTexts.thinking);
  TextChunk.setFolds([{ open: THINK_OPEN, close: THINK_CLOSE, title },
    { open: FOLD_OPEN, close: FOLD_CLOSE, title: foldTitle }]);
}

// заголовок спойлера служебного по захвату «код|имя» (chunks.js); зовётся при отрисовке и сменой языка
function foldTitle(cap) {
  const at = String(cap || '').indexOf('|');
  const code = at < 0 ? cap : cap.slice(0, at), name = at < 0 ? '' : cap.slice(at + 1);
  if (code === 'right') return t(feedTexts.foldRight);
  if (code === 'deny') return t(feedTexts.foldDeny);
  if (code === 'call') return name ? t(feedTexts.foldCall, { name }) : t(feedTexts.foldCallAny);
  return name || code;
}

function imageComplex(bodies) {
  function make() {
    let inner = null, opts = null, want = null;
    const view = () => {
      const ch = opts.chunk, ready = ch && ch.ref ? bodies.imageNow(ch.ref) : null;
      return { ...opts, chunk: ready ? { ...ch, src: ready.url, w: ready.w, h: ready.h } : { ...ch, src: '' } };
    };
    const load = () => {
      const ch = opts && opts.chunk;
      if (!ch || !ch.ref || (opts.lod | 0) === 0 || bodies.imageNow(ch.ref)) return;
      const ref = ch.ref;
      want = ref;
      bodies.image(ref, ch.mime).then(() => {
        if (inner && want === ref) inner.update(view());   // всё ещё тот же чанк в этом просмотрщике
      }, (e) => console.warn('[лента] тело картинки не пришло:', e && e.message));
    };
    return {
      mount(host, o) {
        opts = o;
        inner = ImageChunk.lease();
        // Проявление (кроссфейд либы) — для тела, которое только что пришло. Тело уже в кэше (строка вернулась в окно,
        // лента пересобрана) — показать сразу: иначе картинка мигает на каждом перемонтировании строки.
        const ch = o && o.chunk;
        if (ch && ch.ref && bodies.imageNow(ch.ref)) inner.node.style.setProperty('--chunk-img-fade', '0s');
        else inner.node.style.removeProperty('--chunk-img-fade');
        inner.mount(host, view());
        load();
      },
      update(o) {
        opts = o;
        if (inner) inner.update(view());
        load();
      },
      // клик по картинке — смена вида у просмотрщика либы (банк состояний по id чанка)
      toggleView() { return inner && inner.toggleView ? inner.toggleView() : false; },
      unmount() { want = null; if (inner) { ImageChunk.release(inner); inner = null; } opts = null; },
      reset() { this.unmount(); },
    };
  }
  const free = [];
  return {
    type: IMAGE_TYPE,
    render: 'img',
    lease: () => free.pop() || make(),
    release: (c) => { c.unmount(); free.push(c); },
  };
}
