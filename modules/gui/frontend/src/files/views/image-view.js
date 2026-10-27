// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ВИД «КАРТИНКА» — байты целиком (fs_read кусками) → Blob-URL. Картинка по типу содержимого или SVG по расширению
   (SVG — текст, но по умолчанию его смотрят; «Открыть как… → Текст» — править). */

import { filesTexts as FT } from '../../views/files/texts.js';
import { readAll } from '../download.js';

const IMG = /^image\/(png|jpe?g|gif|webp|avif|bmp|svg\+xml)$/i;

export const imageView = {
  id: 'image',
  title: FT.viewImage,
  match: [{ mime: 'image/*' }, { ext: ['svg'] }],
  needs: 'bytes',
  create({ host, file, commands, bytes }) {
    let url = null, alive = true;
    const img = document.createElement('img');
    img.className = 'panel-file__img';
    img.alt = file.name;
    host.append(img);
    (async () => {
      const { size, hint } = bytes;
      const all = size > bytes.bytes.length ? (await readAll(commands, file.id).catch(() => ({ parts: [bytes.bytes] }))).parts : [bytes.bytes];
      if (!alive) return;
      const type = IMG.test(hint || '') ? hint : file.ext === 'svg' ? 'image/svg+xml' : hint;
      url = URL.createObjectURL(new Blob(all, { type }));
      img.src = url;
    })();
    return {
      onShow() {}, onHide() {},
      destroy() { alive = false; img.remove(); if (url) URL.revokeObjectURL(url); },
    };
  },
};
