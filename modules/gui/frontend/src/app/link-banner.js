// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* НЕТ СВЯЗИ С БЕКЕНДОМ — плашка в полосе над графом, слева (владелец, 30.10).

   Связь ведёт источник «бекенд» (stream/backend/backend-source.js): поток рвётся — сразу «нет»; поток молчит дольше
   срока сторожа — тоже «нет»; переподключение само, с нарастающей паузой до 5 с. Окну воркер шлёт только переходы
   (сообщение link { online, reason }), плашка их рисует; reason 'token' — пароль окна не принят (система
   перезапускалась): окно больше не переподключается, плашка просит открыть свежую ссылку. Короткий обрыв (переподключились быстрее GRACE_MS) не показываем —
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
    let reason = null;
    const paint = () => {
      box.textContent = t(reason === 'token' ? LT.badToken : LT.offline);
      box.title = t(reason === 'token' ? LT.badTokenHint : LT.offlineHint);
    };
    const show = () => { paint(); box.hidden = false; document.documentElement.setAttribute('data-offline', ''); };
    mirror.listen('link', ({ online, reason: why }) => {
      clearTimeout(timer);
      reason = why || null;
      if (online) { box.hidden = true; document.documentElement.removeAttribute('data-offline'); return; }
      // пароль не принят — окно больше не переподключается: показать сразу, без срока на короткий обрыв
      if (reason === 'token') show(); else timer = setTimeout(show, GRACE_MS);
    });
    Lang.watch(paint);
  } });
}
