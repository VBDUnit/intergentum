// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* СКАЧАТЬ ФАЙЛ ЦЕЛИКОМ — байты кусками по fs_read → файл у человека.
   Общий для вкладки двоичного файла («Скачать») и редактора (файл больше потолка правки — «Скачать целиком»).

   readAll(commands, id) → Promise<{ parts: [Uint8Array], hint }> (отказ — { reason });
   downloadFile(commands, id, name) → Promise (отказ — { reason }). */

import { INTENT } from '../link/commands.js';

const READ_PART = 256 * 1024;

export async function readAll(commands, id) {
  const parts = [];
  let off = 0, size = Infinity, hint = null;
  while (off < size) {
    const r = await commands.send(INTENT.FS_READ, { id, offset: off, limit: READ_PART });
    if (r.status !== 'done' || !r.value) throw { reason: r.reason || r.status };
    size = r.value.size; hint = r.value.hint;
    if (!r.value.bytes || !r.value.bytes.length) break;
    parts.push(r.value.bytes); off += r.value.bytes.length;
  }
  return { parts, hint };
}

export async function downloadFile(commands, id, name) {
  const { parts, hint } = await readAll(commands, id);
  const u = URL.createObjectURL(new Blob(parts, { type: hint || 'application/octet-stream' }));
  const a = document.createElement('a');
  a.href = u; a.download = name || 'file';
  a.click();
  setTimeout(() => URL.revokeObjectURL(u), 5000);
}
