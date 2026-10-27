// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Команды к макету бекенда из тестов — так же, как их видит фронтенд (link/commands.js): итог команды-тула приходит
// уведомлением command_result после кадра, пока его нет — крутим такты макета.
//   const mc = mockCommands(src, { manual: true, onNotice: (n) => … });
//   await src.start(onFrame, mc.onNotice);
//   const r = await mc.cmd(INTENT.CREATE_AGENT, { task });   // → { requestId, status: done | refused | error, … }
import { encodeCommand, decodeReply, decodeNotice } from '../../modules/gui/frontend/src/stream/command/codec.js';
import { NOTICE, STATUS } from '../../modules/gui/frontend/src/stream/command/schema.js';

export function mockCommands(src, { manual = true, onNotice = null } = {}) {
  const results = new Map();
  let rq = 0;
  return {
    async onNotice(u8) {
      const n = await decodeNotice(u8);
      if (n.kind === NOTICE.COMMAND_RESULT) results.set(n.value.request, n.value);
      else if (onNotice) onNotice(n);
    },
    // raw: true — ответ как есть (accepted у команды-тула), без ожидания итога
    async cmd(intent, args, { requestId = ++rq, raw = false } = {}) {
      const r = await decodeReply(await src.command(encodeCommand({ requestId, intent, args })));
      if (raw || r.status !== STATUS.ACCEPTED) return r;
      for (let i = 0; i < 400 && !results.has(requestId); i++) {
        if (manual) src.pump();
        await new Promise((ok) => setTimeout(ok, manual ? 0 : 10));
      }
      const v = results.get(requestId);
      results.delete(requestId);
      return v ? { requestId, status: v.status, reason: v.reason, text: v.text, value: v.value } : { requestId, status: STATUS.ERROR, reason: 'timeout' };
    },
  };
}
