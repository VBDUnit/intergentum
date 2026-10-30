// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ОКНО ЗАКРЫВАЕТ СТРАНИЦУ — «пока» бекенду сразу (решение владельца 30.10; бекенд — server/windows.py): модулям, чья
   вкладка в этом окне открывалась, — gui.window_gone без ожидания срока. Команда bye — fetch с keepalive из главного
   потока (воркер к этому моменту уже гаснет), байты команды — тем же кодеком. */

import { INTENT } from '../stream/command/schema.js';
import { encodeCommand } from '../stream/command/codec.js';

export function sayByeOnClose(mirror) {
  let session = null;
  mirror.listen('notice', ({ kind, value }) => { if (kind === 'hello' && value) session = value.session || session; });
  window.addEventListener('pagehide', () => {
    const b = mirror.backendSource;
    if (!b || !session) return;
    try {
      fetch(`${b.origin}/api/command`, { method: 'POST', keepalive: true, cache: 'no-store',
        headers: { 'X-Token': b.token, 'X-Session': session, 'Content-Type': 'application/octet-stream' },
        body: encodeCommand({ requestId: 0, intent: INTENT.BYE, args: {} }) });
    } catch (e) { /* страница уже гаснет — сказать некому; бекенд узнает по сроку */ }
  });
}
