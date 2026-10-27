// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* МЕШОК ЗАГРУЗОК — вложения из поля ввода.

   Человек прикрепил файл → upload_start (имя, тип, размер) → бекенд сразу отдаёт id загрузки; байты уходят фоном
   частями (upload_part: id, смещение, байты 078); сообщение ссылается на id (send_message, чанк {kind: 'upload'}) —
   бекенд сам дождётся конца загрузки. Убрали вложение из поля / отменили — upload_discard. Всё — канал команд.

   start(file, name, onProgress) → загрузка:
     ready   — Promise<id загрузки> (ответ на upload_start);
     done    — Promise (все байты ушли);
     state() — { loading, progress, failed, reason } для поля ввода;
     cancel() — оборвать и выбросить у бекенда (id ещё не пришёл — выбросить, как придёт).
   Отказ (upload_start / upload_part) — ready или done отклоняется с {reason, text}. */

import { INTENT } from '../../link/commands.js';

const PART_BYTES = 256 * 1024;

export function createUploads(commands) {
  function start(file, name, onProgress = () => {}) {
    let id = null, cancelled = false;
    const st = { loading: true, progress: 0, failed: false, reason: null };
    const fail = (r) => { st.loading = false; st.failed = true; st.reason = r; return Promise.reject(r); };

    const ready = commands.send(INTENT.UPLOAD_START, { name, hint: file.type || null, size: file.size }).then((r) => {
      if (r.status !== 'done' || !r.value || !r.value.upload) return fail({ reason: r.reason || 'upload_refused', text: r.text });
      id = r.value.upload;
      if (cancelled) discard();
      return id;
    });

    const done = ready.then(async () => {
      for (let off = 0; off < file.size || (off === 0 && file.size === 0); off += PART_BYTES) {
        if (cancelled) return;
        const bytes = new Uint8Array(await file.slice(off, off + PART_BYTES).arrayBuffer());
        const r = await commands.send(INTENT.UPLOAD_PART, { upload: id, offset: off, bytes });
        if (cancelled) return;
        if (r.status !== 'done') return fail({ reason: r.reason || 'upload_refused', text: r.text });
        st.progress = file.size ? Math.min(1, (off + bytes.length) / file.size) : 1;
        onProgress(st.progress);
        if (file.size === 0) break;
      }
      st.loading = false;
    });
    ready.catch(() => {}); done.catch(() => {});   // отказ читают через state() / свои обработчики у владельца

    function discard() { commands.send(INTENT.UPLOAD_DISCARD, { upload: id }); }

    return {
      ready, done,
      state: () => ({ ...st }),
      cancel() {
        if (cancelled) return;
        cancelled = true;
        if (id) discard();
      },
    };
  }
  return { start };
}
