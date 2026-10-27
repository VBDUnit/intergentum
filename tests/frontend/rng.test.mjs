// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Генератор «чистой комнаты» (src/core/rng.js): копия бит в бит — эталонные векторы приёмки и та же копия, что у
// библиотеки контролов (vendor/controls/l1/rng.js). Полная приёмка (10 тестов, ~1 мин) —
// node tests/frontend/rng_acceptance.mjs.
import { readFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

import { FRONTEND as root, HERE } from './paths.mjs';
let fails = 0;
const check = (ok, name) => { console.log((ok ? 'ok   ' : 'FAIL ') + name); if (!ok) fails++; };

const ours = readFileSync(join(root, 'src/core/rng.js'));
const lib = readFileSync(join(root, 'vendor/controls/l1/rng.js'));
check(ours.equals(lib), 'src/core/rng.js — та же копия, что в либе');

// эталон — объект EXPECTED из пакета приёмки; векторы — тем же пакетом (--vectors)
const src = readFileSync(join(HERE, 'rng_acceptance.mjs'), 'utf8');
const m = src.match(/const EXPECTED = (\{[\s\S]*?\n\});/);
check(!!m, 'эталон EXPECTED найден в rng_acceptance.mjs');
const expected = m ? Function('return ' + m[1])() : {};
const got = JSON.parse(execFileSync(process.execPath, [join(HERE, 'rng_acceptance.mjs'), '--vectors'], { encoding: 'utf8' }));
for (const k of Object.keys(expected)) check(JSON.stringify(expected[k]) === JSON.stringify(got[k]), 'векторы: ' + k);

if (fails) { console.log(fails + ' провалов'); process.exit(1); }
