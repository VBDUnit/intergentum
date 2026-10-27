// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Арена байтов текста: тексты чанков лежат UTF-8 подряд, чанк хранит смещение и длину. Строка JS создаётся
// только для того, что показывается (text()). Удалённые тексты — мусор; при мусоре больше половины арена
// уплотняется, и владелец переписывает смещения (compact получает функцию обхода живых участков).

const UTF8 = new TextDecoder('utf-8');            // не fatal: при показе битое заменяется символом замены
const ENC = new TextEncoder();

export function createArena(cap = 1 << 16) {
  return { u8: new Uint8Array(cap), top: 0, garbage: 0 };
}

function ensure(a, extra) {
  if (a.top + extra <= a.u8.length) return;
  let cap = a.u8.length * 2;
  while (cap < a.top + extra) cap *= 2;
  const next = new Uint8Array(cap);
  next.set(a.u8.subarray(0, a.top));
  a.u8 = next;
}

// Дописать байты; → смещение.
export function put(a, src, from, len) {
  ensure(a, len);
  a.u8.set(src.subarray(from, from + len), a.top);
  const at = a.top;
  a.top += len;
  return at;
}

export function putString(a, s) {
  const b = ENC.encode(s);
  return put(a, b, 0, b.length);
}

export function drop(a, len) {
  a.garbage += len;
}

export function text(a, off, len) {
  return len === 0 ? '' : UTF8.decode(a.u8.subarray(off, off + len));
}

export function bytesOf(a, off, len) {
  return a.u8.subarray(off, off + len);
}

// Пора уплотнять?
export const wantsCompact = (a) => a.garbage > 1 << 20 && a.garbage * 2 > a.top;

// Уплотнение: forEachLive(visit) обходит живые участки, visit(off, len) → новое смещение.
export function compact(a, forEachLive) {
  const next = new Uint8Array(Math.max(1 << 16, (a.top - a.garbage) * 2));
  let top = 0;
  forEachLive((off, len) => {
    next.set(a.u8.subarray(off, off + len), top);
    const at = top;
    top += len;
    return at;
  });
  a.u8 = next;
  a.top = top;
  a.garbage = 0;
}
