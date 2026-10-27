// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Разбор golden-кадров ядра: вид кадра совпадает с cases.toml, все записи (и вложенные) знакомы и по раскладке,
// тела разобраны. Запуск: node tests/frontend/frame.test.mjs
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { decodeBlock } from '../../modules/gui/frontend/src/stream/codec078/reader.js';
import { T } from '../../modules/gui/frontend/src/stream/codec078/format.js';
import { parseFrame, checkKnown, isRecord } from '../../modules/gui/frontend/src/stream/frame/frame.js';
import { BY_LABEL } from '../../modules/gui/frontend/src/stream/frame/schema.js';

import { GOLDEN as dir } from './paths.mjs';
const toml = readFileSync(join(dir, 'cases.toml'), 'utf8');
const cases = [...toml.matchAll(/name = "([^"]+)"\s*\nkind = "([IP])"/g)].map((m) => ({ name: m[1], kind: m[2] }));

function walk(v, seen) {
  if (Array.isArray(v)) { v.forEach((x) => walk(x, seen)); return; }
  if (v === null || typeof v !== 'object' || v instanceof Uint8Array) return;
  if (isRecord(v)) {
    const known = checkKnown(v, 'вложенная');
    seen.set(v.label, (seen.get(v.label) || 0) + (known ? 1 : 0));
    if (!known) seen.set(-v.label, 1);
    v.fields.forEach((x) => walk(x, seen));
  } else if (v.t === T.SET) v.items.forEach((x) => walk(x, seen));
  else if (v.t === T.DICT) { v.keys.forEach((x) => walk(x, seen)); v.values.forEach((x) => walk(x, seen)); }
}

let failed = 0;
for (const c of cases) {
  try {
    const { values } = await decodeBlock(new Uint8Array(readFileSync(join(dir, `case_${c.name}.bin`))));
    const fr = parseFrame(values);
    if (fr.kind !== c.kind) throw new Error(`вид ${fr.kind}, ожидался ${c.kind}`);
    const seen = new Map();
    walk(fr.records, seen);
    const unknownNested = [...seen.keys()].filter((k) => k < 0).map((k) => '0x' + (-k).toString(16));
    const names = [...seen.keys()].filter((k) => k > 0).map((k) => `${BY_LABEL.get(k).name}×${seen.get(k)}`);
    const bodies = fr.bodies.slice(1).map((b) => `${b.form}:${b.size}` + (b.head ? `+head${b.head.length}` : ''));
    console.log(`ok   ${c.name} [${fr.kind}${fr.degenerate ? ' вырожденный' : ` №${fr.header.number} база ${fr.header.base}`}]`
      + `\n     тела: ${bodies.join(', ') || '—'}\n     записи: ${names.join(', ') || '—'}`
      + (fr.unknown || unknownNested.length ? `\n     незнакомые: ${fr.unknown} верхних, вложенные ${unknownNested}` : ''));
  } catch (e) {
    failed++;
    console.log(`FAIL ${c.name}: ${e.message}`);
  }
}
console.log(`\n${cases.length - failed} ok, ${failed} fail`);
process.exitCode = failed ? 1 : 0;
