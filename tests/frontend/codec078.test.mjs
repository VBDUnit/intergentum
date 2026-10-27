// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Сверка JS-читателя 078 с читателем ядра: каждый golden-кадр ядра (tests/golden/snapshots) и каждый вектор
// (tests/frontend/vectors) имеет эталон .ref.json, снятый kernel_deserialize_non_atomic (tools/frontend_ref078/dump.py). Хороший блок — значения совпадают до бита;
// битый — JS тоже отказывает. Запуск: node tests/frontend/codec078.test.mjs
import { readFileSync, readdirSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { decodeBlock } from '../../modules/gui/frontend/src/stream/codec078/reader.js';
import { norm } from './norm.mjs';
import { GOLDEN, REFS, VECTORS } from './paths.mjs';

// Эталонные float едут как {f: repr}; сравниваем числом (и знак нуля).
function equal(js, ref, path, out) {
  if (ref && typeof ref === 'object' && !Array.isArray(ref) && 'f' in ref) {
    const want = Number(ref.f);
    if (!(typeof js === 'number' && Object.is(js, want))) out.push(`${path}: float ${js} ≠ ${ref.f}`);
    return;
  }
  if (Array.isArray(ref)) {
    if (!Array.isArray(js) || js.length !== ref.length) { out.push(`${path}: длина/тип ${JSON.stringify(js)?.slice(0, 80)}`); return; }
    ref.forEach((r, i) => equal(js[i], r, `${path}[${i}]`, out));
    return;
  }
  if (ref && typeof ref === 'object') {
    if (!js || typeof js !== 'object' || Array.isArray(js)) { out.push(`${path}: ожидался объект`); return; }
    const keys = new Set([...Object.keys(ref), ...Object.keys(js)]);
    for (const k of keys) equal(js[k], ref[k], `${path}.${k}`, out);
    return;
  }
  if (js !== ref) out.push(`${path}: ${JSON.stringify(js)} ≠ ${JSON.stringify(ref)}`);
}

// Битые векторы: какой отказ ожидается (класс ошибки ядра в эталоне + наш код).
const EXPECT = {
  'x_bad_string_ref.bin': 'string-ref', 'x_bad_utf8.bin': 'utf8', 'x_body_overrun.bin': 'truncated',
  'x_checksum.bin': 'checksum', 'x_end_magic.bin': 'checksum', 'x_list_key.bin': 'key', 'x_long_vint.bin': 'vint',
  'x_reserved_flag.bin': 'flags', 'x_too_deep.bin': 'depth', 'x_truncated.bin': 'truncated',
  'x_unknown_type.bin': 'unknown-type', 'x_version.bin': 'version',
};

let failed = 0, passed = 0;
for (const [dir, refs] of [[GOLDEN, REFS], [VECTORS, VECTORS]]) {
  for (const name of readdirSync(dir).filter((n) => n.endsWith('.bin')).sort()) {
    const bytes = new Uint8Array(readFileSync(join(dir, name)));
    const ref = JSON.parse(readFileSync(join(refs, name + '.ref.json'), 'utf8'));
    let res, err;
    try { res = await decodeBlock(bytes); } catch (e) { err = e; }
    const problems = [];
    if (ref.error) {
      if (!err) problems.push(`ядро отказало (${ref.error}), JS прочитал`);
      else if (EXPECT[name] && err.code !== EXPECT[name]) problems.push(`отказ ${err.code}, ожидался ${EXPECT[name]}`);
    } else if (err) {
      problems.push(`JS отказал: ${err.message}`);
    } else {
      if (res.end !== ref.end) problems.push(`конец блока ${res.end} ≠ ${ref.end}`);
      equal(res.values.map(norm), ref.values, '$', problems);
    }
    if (problems.length) { failed++; console.log(`FAIL ${dir}/${name}\n  ` + problems.slice(0, 8).join('\n  ')); }
    else { passed++; console.log(`ok   ${dir}/${name}` + (err ? `  (отказ: ${err.code})` : '')); }
  }
}
console.log(`\n${passed} ok, ${failed} fail`);
process.exitCode = failed ? 1 : 0;
