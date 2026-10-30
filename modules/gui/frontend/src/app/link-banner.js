// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* НЕТ СВЯЗИ С БЕКЕНДОМ — плашка в полосе над графом, слева (владелец, 30.10).

   Связь ведёт источник «бекенд» (stream/backend/backend-source.js): поток рвётся — сразу «нет»; поток молчит дольше
   срока сторожа — тоже «нет»; переподключение само, с нарастающей паузой до 5 с. Окну воркер шлёт только переходы
   (сообщение link { online }), плашка их рисует. Короткий обрыв (переподключились быстрее GRACE_MS) не показываем —
   иначе плашка мигала бы на каждой мелочи. Макет связи не теряет — плашки у него не бывает. */

import { Registry } from '../core/registry.js';
import { Lang, t } from '../core/lang/index.js';
import { linkTexts as LT } from './texts.js';

const GRACE_MS = 1500;

export function contributeLinkBanner(barKey, mirror) {
  Registry.contribute('bar:' + barKey + ':start', { id: 'link.banner', order: 0, render(host) {
    const box = document.createElement('span');
    box.className = 'link-banner';
    box.setAttribute('role', 'status');
    box.hidden = true;
    host.appendChild(box);
    let timer = 0;
    const paint = () => { box.textContent = t(LT.offline); box.title = t(LT.offlineHint); };
    mirror.listen('link', ({ online }) => {
      clearTimeout(timer);
      if (online) { box.hidden = true; document.documentElement.removeAttribute('data-offline'); return; }
      timer = setTimeout(() => { paint(); box.hidden = false; document.documentElement.setAttribute('data-offline', ''); }, GRACE_MS);
    });
    Lang.watch(paint);
  } });
}
