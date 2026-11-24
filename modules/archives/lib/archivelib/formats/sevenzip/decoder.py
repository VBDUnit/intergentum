# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.sevenzip.decoder — распаковка папки 7z (граф кодеров) в поток.

Кодеры:
  * copy (00)        — байты как есть;
  * LZMA (03 01 01)  — lzma из stdlib, сырой поток;
  * LZMA2 (21)       — lzma из stdlib, сырой поток;
  * BCJ x86/ARM/ARMT/PPC/SPARC/IA64 — фильтры lzma из stdlib;
  * BCJ2 (03 03 01 1B) — четыре входа, свой декодер (bcj2.py);
  * PPMd (03 04 01)  — модель PPMd var.H (codec/ppmd.py);
  * AES-256 (06 F1 07 01) — расшифровка с выводом ключа SHA-256.

Папка распаковывается одним проходом; член N — срез распакованного потока.
Заряд за выданные байты — в читателе, не здесь.
"""

import lzma

from ...exceptions import CorruptArchive, UnsupportedFeature, PasswordRequired
from .bcj2 import bcj2_decode
from ...codec.ppmd import ppmd7z_decompress
from ...crypto.schemes import SevenZipAesScheme
from ...veg import own_creature


def _charge_dict(creature, dict_size, op):
    """Зарядить кортизол по заявленному словарю до создания декодера.
    Заявленный размер только повышает страх. Потолок пробит → CortisolCeiling
    вместо MemoryError."""
    if dict_size:
        creature.charge(dict_size, op)
        # пик зафиксирован, «резервацию» тут же освобождаем — сам stdlib
        # держит словарь внутри, но кортизоловый пик мы уже отразили.
        creature.release(dict_size)


# method_id (bytes) → как декодировать
_M7Z_COPY = b"\x00"
_M7Z_LZMA = b"\x03\x01\x01"
_M7Z_LZMA2 = b"\x21"
_M7Z_BCJ_X86 = b"\x03\x03\x01\x03"
_M7Z_BCJ2 = b"\x03\x03\x01\x1b"
_M7Z_PPMD = b"\x03\x04\x01"
_M7Z_AES = b"\x06\xf1\x07\x01"     # 7z AES-256-CBC
_M7Z_DELTA = b"\x03"

# BCJ-фильтры (branch conversion) — по method_id к lzma FILTER_*
_BCJ_FILTERS = {
    b"\x04": lzma.FILTER_X86,            # новый короткий id x86
    b"\x03\x03\x01\x03": lzma.FILTER_X86,
    b"\x03\x03\x02\x05": lzma.FILTER_POWERPC,
    b"\x03\x03\x03\x01": lzma.FILTER_IA64,
    b"\x03\x03\x05\x01": lzma.FILTER_ARM,
    b"\x03\x03\x07\x01": lzma.FILTER_ARMTHUMB,
    b"\x03\x03\x08\x05": lzma.FILTER_SPARC,
    b"\x05": lzma.FILTER_ARM,
    b"\x06": lzma.FILTER_ARMTHUMB,
    b"\x0b": lzma.FILTER_POWERPC,
}


# имена кодеров для сведений о члене; шифрование (AES) — не метод сжатия
_CODER_NAMES = {
    _M7Z_COPY: "store", _M7Z_LZMA: "lzma", _M7Z_LZMA2: "lzma2", _M7Z_PPMD: "ppmd",
    _M7Z_BCJ2: "bcj2", _M7Z_DELTA: "delta",
    b"\x04": "bcj", b"\x03\x03\x01\x03": "bcj",
    b"\x03\x03\x02\x05": "bcj-ppc", b"\x0b": "bcj-ppc",
    b"\x03\x03\x03\x01": "bcj-ia64",
    b"\x03\x03\x05\x01": "bcj-arm", b"\x05": "bcj-arm",
    b"\x03\x03\x07\x01": "bcj-armt", b"\x06": "bcj-armt",
    b"\x03\x03\x08\x05": "bcj-sparc",
}


def folder_method(folder):
    """Метод folder строкой и признак шифрования: цепочка кодеров через «+» в
    порядке записи в заголовке, AES в цепочку не входит."""
    names = []
    encrypted = False
    for c in folder.coders:
        mid = c.method_id
        if mid == _M7Z_AES:
            encrypted = True
            continue
        name = _CODER_NAMES.get(mid)
        if name is None and mid[:3] == _M7Z_PPMD:
            name = "ppmd"
        names.append(name or "coder-" + mid.hex())
    return "+".join(names) or "store", encrypted


def folder_encrypted(folder):
    """Есть ли в цепочке кодеров folder шифрование."""
    return any(c.method_id == _M7Z_AES for c in folder.coders)


def decode_folder(folder, packed_streams, creature=None, password=None):
    """Распаковать folder целиком, вычислив граф кодеров (DAG). packed_streams —
    список bytes (входные сжатые потоки в порядке packed_indices).

    creature — организм процесса (заявленный размер словаря LZMA заряжает
    кортизол до выделения: словарь 4 ГБ → CortisolCeiling, а не MemoryError).

    Граф вычисляется топологически: вход каждого кодера — либо packed-поток, либо
    выход другого кодера (bindpair). Итог = out-поток, не связанный ни одним
    bindpair. Одновходовые кодеры — copy, LZMA, LZMA2, BCJ, PPMd, AES; BCJ2 — 4 входа.
    """
    creature = own_creature(creature)
    coders = folder.coders

    # разметка глобальных индексов in/out-потоков по кодерам
    coder_in_ranges = []          # (in_start, num_in) на кодер
    out_to_coder = {}             # глобальный out-индекс → индекс кодера
    in_c = out_c = 0
    for ci, c in enumerate(coders):
        coder_in_ranges.append((in_c, c.num_in))
        for k in range(c.num_out):
            out_to_coder[out_c + k] = ci
        in_c += c.num_in
        out_c += c.num_out

    packed_map = {}               # глобальный in-индекс → packed bytes
    for i, in_idx in enumerate(folder.packed_indices):
        if i < len(packed_streams):
            packed_map[in_idx] = packed_streams[i]
    bind_in_to_out = {i: o for (i, o) in folder.bindpairs}

    memo = {}                     # индекс кодера → его выход (bytes первого out)
    held = [0]                    # кортизол под выходами кодеров, живущими в memo

    def in_stream(in_idx):
        if in_idx in packed_map:
            return packed_map[in_idx]
        if in_idx in bind_in_to_out:
            return decode_coder(out_to_coder[bind_in_to_out[in_idx]])
        raise CorruptArchive("7z: unbound coder input {0}".format(in_idx))

    def decode_coder(ci):
        if ci in memo:
            return memo[ci]
        # граф кодеров раскрывается РЕКУРСИВНО. Цикл в bindpairs (a→b→a) не
        # ловится memo (он пишется после возврата) и дал бы RecursionError вместо
        # вегетативной паники. Заряд экспонентой глубины ДО раскрытия —
        # кольцо и бездонный граф гибнут эмерджентно, без явной ловли цикла.
        creature.descend("7z-decode-coder")
        try:
            return _decode_coder_inner(ci)
        finally:
            creature.ascend()

    def _decode_coder_inner(ci):
        c = coders[ci]
        in_start, num_in = coder_in_ranges[ci]
        inputs = [in_stream(in_start + k) for k in range(num_in)]
        # размер выхода этого кодера — из unpack_sizes по его первому out-индексу
        out_idx = _first_out_index(ci, coders)
        out_size = (folder.unpack_sizes[out_idx]
                    if out_idx < len(folder.unpack_sizes) else None)
        # выход кодера живёт в memo до конца folder: кортизол до выделения, по
        # худшему заявленному (или по входу, если размер не заявлен)
        est = out_size if out_size is not None else sum(len(x) for x in inputs)
        creature.stress(1, "7z-coder-run")
        creature.charge(est, "7z-coder-out")
        held[0] += est
        reserve = getattr(creature, "reserve_block_output", None)
        if reserve is not None:
            # Распакованный выход LZMA/PPMd/BCJ2 ограничен размером кодера.
            # Copy, AES и BCJ могут вернуть размер входного буфера.
            if c.method_id in (_M7Z_COPY, _M7Z_AES) or c.method_id in _BCJ_FILTERS:
                est = max(est, len(inputs[0]))
            elif out_size is None:
                raise CorruptArchive("7z: coder without bounded output size")
            reserve(est)
        result = _run_coder(c, inputs, out_size, creature, password)
        if reserve is not None:
            creature.correct_block_output(est, len(result))
        memo[ci] = result
        return result

    # финальный выход — out-поток, не участвующий ни в одном bindpair
    bound_outs = {o for (_i, o) in folder.bindpairs}
    try:
        for out_idx in range(out_c - 1, -1, -1):
            if out_idx not in bound_outs:
                return decode_coder(out_to_coder[out_idx])
        # вырожденно (один кодер без bindpair)
        return decode_coder(0)
    finally:
        creature.release(held[0])


def _first_out_index(ci, coders):
    idx = 0
    for i in range(ci):
        idx += coders[i].num_out
    return idx


def _run_coder(coder, inputs, out_size, creature, password=None):
    """Выполнить один кодер над списком входных bytes."""
    mid = coder.method_id
    if mid == _M7Z_COPY:
        return inputs[0]
    if mid == _M7Z_LZMA:
        return _lzma1(inputs[0], coder.props, out_size, creature)
    if mid == _M7Z_LZMA2:
        return _lzma2(inputs[0], coder.props, out_size, creature)
    if mid == _M7Z_AES:
        return _aes7z(inputs[0], coder.props, out_size, creature, password)
    if mid in _BCJ_FILTERS:
        return _bcj_filter(mid, inputs[0], out_size)
    if mid == _M7Z_BCJ2:
        if len(inputs) != 4:
            raise CorruptArchive("BCJ2: 4 inputs expected, got {0}".format(len(inputs)))
        return bcj2_decode(inputs[0], inputs[1], inputs[2], inputs[3], out_size, creature)
    if mid == _M7Z_PPMD or mid[:3] == _M7Z_PPMD:
        return ppmd7z_decompress(inputs[0], coder.props, out_size, creature)
    raise UnsupportedFeature("7z: coder {0} is not supported".format(mid.hex()))


def _aes7z(data, props, out_size, creature, password):
    """7z-AES кодер (06f10701): расшифровать AES-256-CBC. props: numCyclesPower +
    salt + IV. Возвращает расшифрованный поток (дальше по графу — LZMA2 и т.д.)."""
    if password is None:
        raise PasswordRequired("7z: member is encrypted (AES), password required")
    if len(props) < 1:
        raise CorruptArchive("7z-AES: empty coder properties")
    b0 = props[0]
    num_cycles_power = b0 & 0x3F
    salt_size = iv_size = 0
    pos = 1
    if (b0 & 0xC0) != 0:
        if len(props) < 2:
            raise CorruptArchive("7z-AES: coder properties too short")
        b1 = props[1]
        salt_size = (b1 >> 4) + (b0 >> 7)
        iv_size = (b1 & 0x0F) + ((b0 >> 6) & 1)
        pos = 2
    salt = props[pos:pos + salt_size]
    iv = props[pos + salt_size:pos + salt_size + iv_size]

    scheme = SevenZipAesScheme()
    keys = scheme.derive_key(password, {"salt": salt,
                                        "num_cycles_power": num_cycles_power},
                             creature=creature)
    plain = scheme.decrypt(keys, data, iv=iv, creature=creature)
    return plain[:out_size] if out_size is not None else plain


def _bcj_filter(mid, data, out_size):
    """Одиночный BCJ-фильтр (x86/arm/...) как lzma raw FILTER_*."""
    try:
        dec = lzma.LZMADecompressor(
            format=lzma.FORMAT_RAW, filters=[{"id": _BCJ_FILTERS[mid]}])
        out = dec.decompress(data)
        return out[:out_size] if out_size is not None else out
    except (lzma.LZMAError, ValueError, EOFError) as e:
        raise CorruptArchive("7z: BCJ filter error: {0}".format(e))


def _lzma1_filter(props):
    """LZMA1-свойства 7z: 1 байт lc/lp/pb + 4 байта dict_size."""
    if len(props) < 5:
        raise CorruptArchive("7z: LZMA properties too short")
    d = props[0]
    lc = d % 9
    rem = d // 9
    lp = rem % 5
    pb = rem // 5
    dict_size = int.from_bytes(props[1:5], "little")
    return {"id": lzma.FILTER_LZMA1, "dict_size": max(dict_size, 4096),
            "lc": lc, "lp": lp, "pb": pb}


def _need_size(out_size, what):
    # выход LZMA ограничивается заявленным (и оплаченным) размером; без него
    # поток развернулся бы в памяти целиком раньше всякой проверки
    if out_size is None:
        raise CorruptArchive("7z: {0} coder without unpack size".format(what))
    return out_size


def _lzma1(data, props, out_size, creature=None):
    creature = own_creature(creature)
    limit = _need_size(out_size, "LZMA")
    filt = [_lzma1_filter(props)]
    _charge_dict(creature, filt[0]["dict_size"], "7z-lzma-dict")
    try:
        dec = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=filt)
        return dec.decompress(data, max_length=limit)
    except (lzma.LZMAError, ValueError, EOFError) as e:
        raise CorruptArchive("7z: LZMA error: {0}".format(e))


def _lzma2_dict(props):
    if not props:
        return 1 << 20
    d = props[0]
    if d >= 40:
        return 0xFFFFFFFF
    return (2 | (d & 1)) << (d // 2 + 11)


def _lzma2(data, props, out_size, creature=None):
    creature = own_creature(creature)
    limit = _need_size(out_size, "LZMA2")
    ds = _lzma2_dict(props)
    _charge_dict(creature, ds, "7z-lzma2-dict")
    filt = [{"id": lzma.FILTER_LZMA2, "dict_size": ds}]
    try:
        dec = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=filt)
        return dec.decompress(data, max_length=limit)
    except (lzma.LZMAError, ValueError, EOFError) as e:
        raise CorruptArchive("7z: LZMA2 error: {0}".format(e))
