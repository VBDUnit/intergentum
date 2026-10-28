# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.sevenzip.bcj2 — обратный фильтр BCJ2 для x86-кода в 7z.

BCJ2 раскладывает машинный код на четыре потока:
  main — байты кода, из которых вынуты 4-байтовые адреса переходов;
  call — абсолютные адреса для CALL (0xE8), big-endian;
  jump — абсолютные адреса для JMP (0xE9) и условных Jcc (0x0F 0x80..0x8F);
  rc   — двоичный арифметический поток: для каждого кандидата бит «адрес был
         вынут (1) или остался в main (0)».
Вероятности бита адаптивные, 11-битные, сдвиг 5. Контекст: для E8 — предыдущий
байт (256 моделей), для E9 — одна модель, для Jcc — ещё одна.
Абсолютный адрес превращается обратно в относительный: dest - (позиция + 4),
где позиция — смещение байта сразу за опкодом в выходе.
"""

from ...exceptions import CorruptArchive
from ...veg import own_creature

_BCJ2_TOP = 1 << 24
_BCJ2_PROB_BITS = 11
_BCJ2_PROB_INIT = 1 << (_BCJ2_PROB_BITS - 1)
_BCJ2_MOVE = 5


def _bcj2_is_jump(prev, b):
    """Кандидат на преобразование: E8/E9 или пара 0F 8x (условный переход)."""
    return (b & 0xFE) == 0xE8 or (prev == 0x0F and (b & 0xF0) == 0x80)


def bcj2_decode(main, call, jump, rc, out_size, creature=None):
    """Собрать исходный код из четырёх потоков BCJ2. Вернуть bytes длины out_size."""
    creature = own_creature(creature)
    creature.stress(1, "bcj2")
    creature.stress(len(main) >> 8, "bcj2-main")
    creature.charge(out_size, "bcj2-out")
    try:
        return _bcj2_decode(bytes(main), bytes(call), bytes(jump), bytes(rc), out_size)
    finally:
        creature.release(out_size)


def _bcj2_decode(main, call, jump, rc, out_size):
    if len(rc) < 5:
        raise CorruptArchive("BCJ2: range coder stream too short")
    code = int.from_bytes(rc[0:5], "big") & 0xFFFFFFFF
    rng = 0xFFFFFFFF
    rpos = 5
    rlen = len(rc)
    probs = [_BCJ2_PROB_INIT] * 258
    out = bytearray()
    if out_size == 0:
        return bytes(out)
    mpos = 0
    mlen = len(main)
    cpos = 0
    jpos = 0
    prev = 0
    while True:
        # копируем байты main до ближайшего кандидата (или до конца)
        while mpos < mlen and len(out) < out_size:
            b = main[mpos]
            out.append(b)
            if _bcj2_is_jump(prev, b):
                break
            mpos += 1
            prev = b
        else:
            break
        if len(out) >= out_size:
            break
        b = main[mpos]
        mpos += 1
        if b == 0xE8:
            pi = prev
        elif b == 0xE9:
            pi = 256
        else:
            pi = 257
        p = probs[pi]
        bound = (rng >> _BCJ2_PROB_BITS) * p
        if code < bound:
            rng = bound
            probs[pi] = p + (((1 << _BCJ2_PROB_BITS) - p) >> _BCJ2_MOVE)
            bit = 0
        else:
            rng -= bound
            code -= bound
            probs[pi] = p - (p >> _BCJ2_MOVE)
            bit = 1
        if rng < _BCJ2_TOP:
            if rpos >= rlen:
                raise CorruptArchive("BCJ2: range coder stream exhausted")
            rng = (rng << 8) & 0xFFFFFFFF
            code = ((code << 8) | rc[rpos]) & 0xFFFFFFFF
            rpos += 1
        if bit == 0:
            prev = b
            continue
        if b == 0xE8:
            if cpos + 4 > len(call):
                raise CorruptArchive("BCJ2: call stream exhausted")
            addr = int.from_bytes(call[cpos:cpos + 4], "big")
            cpos += 4
        else:
            if jpos + 4 > len(jump):
                raise CorruptArchive("BCJ2: jump stream exhausted")
            addr = int.from_bytes(jump[jpos:jpos + 4], "big")
            jpos += 4
        dest = (addr - (len(out) + 4)) & 0xFFFFFFFF
        rel = dest.to_bytes(4, "little")
        room = out_size - len(out)
        if room <= 4:
            out += rel[:room]
            break
        out += rel
        prev = rel[3]
    if len(out) != out_size:
        raise CorruptArchive("BCJ2: output size mismatch")
    return bytes(out)
