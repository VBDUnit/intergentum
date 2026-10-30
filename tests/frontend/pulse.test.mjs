// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Пустые кадры и номер кадра (письмо сессии рекордера 30.10): ядро сдвигает номер кадра контекста и на вырожденном P —
// база следующего настоящего P равна номеру последнего пустого. Окно обязано знать этот номер: иначе после каждого
// тихого такта — разрыв цепочки и полный снимок, а пустые кадры записи — разрыв и I заново по кругу.
// Запуск: node tests/frontend/pulse.test.mjs
import { encodeBlock } from '../../modules/gui/frontend/src/stream/codec078/writer.js';
import * as B from '../../modules/gui/frontend/src/stream/frame/build.js';
import { applyFrameBytes } from '../../modules/gui/frontend/src/world/apply.js';
import { createWorld } from '../../modules/gui/frontend/src/world/world.js';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };

const frame = (kind, number, base = null) => encodeBlock([B.header({ kind, number, base, timeUs: 1 })]);
const EMPTY = encodeBlock([]);

// 1. Пустые кадры без номера (голый пульс, пустой кадр записи): каждый — ровно следующий номер.
{
  const w = createWorld();
  check((await applyFrameBytes(w, frame('I', 1))).ok, 'I №1');
  for (let i = 0; i < 4; i++) await applyFrameBytes(w, EMPTY.slice());
  const r = await applyFrameBytes(w, frame('P', 6, 5));
  check(r.ok, 'I, четыре пустых, P на базе 5 — применён без снимка', JSON.stringify(r));
}

// 2. Пульс с номером: номер ставится как есть (пульсы, пропущенные, пока окно брало снимок, не ломают цепочку).
{
  const w = createWorld();
  await applyFrameBytes(w, frame('I', 10));
  const p = await applyFrameBytes(w, EMPTY.slice(), 14);
  check(p.ok && p.degenerate && p.number === 14, 'пульс №14 — номер кадра 14', JSON.stringify(p));
  const old = await applyFrameBytes(w, EMPTY.slice(), 12);
  check(old.number === 14, 'пульс старее нашего номера — мимо', JSON.stringify(old));
  const r = await applyFrameBytes(w, frame('P', 15, 14));
  check(r.ok, 'P на базе номера пульса — применён', JSON.stringify(r));
}

// 3. Пустой кадр до первого I — номера нет, цепочки нет.
{
  const w = createWorld();
  const r = await applyFrameBytes(w, EMPTY.slice());
  check(r.ok && r.number === null, 'пустой до I — без номера');
}

console.log(failed ? `\nПРОВАЛЕНО: ${failed}` : '\nвсё прошло');
process.exit(failed ? 1 : 0);
