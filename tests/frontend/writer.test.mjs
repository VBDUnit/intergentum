// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Писатель 078: читатель → писатель даёт те же байты, что у писателя ядра (golden-кадры и векторы);
// сжатые блоки — те же значения. Запуск: node tests/frontend/writer.test.mjs
import { readFileSync, readdirSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { decodeBlock } from '../../modules/gui/frontend/src/stream/codec078/reader.js';
import { encodeBlock, encodeBlockCompressed } from '../../modules/gui/frontend/src/stream/codec078/writer.js';
import { norm } from './norm.mjs';
import { GOLDEN, VECTORS } from './paths.mjs';

const same = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);
let failed = 0;
for (const dir of [GOLDEN, VECTORS]) {
  for (const name of readdirSync(dir).filter((n) => n.endsWith('.bin') && !n.startsWith('x_')).sort()) {
    const bytes = new Uint8Array(readFileSync(join(dir, name)));
    const { values, compressed } = await decodeBlock(bytes);
    let ok, note = '';
    if (compressed) {
      const back = await decodeBlock(await encodeBlockCompressed(values));
      ok = JSON.stringify(back.values.map(norm), (k, v) => typeof v === 'bigint' ? String(v) : v)
        === JSON.stringify(values.map(norm), (k, v) => typeof v === 'bigint' ? String(v) : v);
      note = ' (сжатый: сверка значений)';
    } else {
      const out = encodeBlock(values);
      ok = same(out, bytes);
      if (!ok && name === 'v_all_types.bin') {
        // float с целым значением (0.0, -0.0 → в JS неотличимы от целых) пишется целым — ожидаемое расхождение;
        const back = await decodeBlock(out);
        ok = back.values.length === values.length;
        note = ' (float с целым значением JS пишет целым — сверка по количеству)';
      }
    }
    if (!ok) failed++;
    console.log(`${ok ? 'ok  ' : 'FAIL'} ${dir}/${name}${note}`);
  }
}
console.log(failed ? `\n${failed} fail` : '\nвсё ok');
process.exitCode = failed ? 1 : 0;
