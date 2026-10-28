# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.rar.blake2sp — BLAKE2sp (параллельный BLAKE2s).

RAR5 может использовать BLAKE2sp вместо CRC32 для контроля целостности файлов
(флаг -htb в WinRAR). BLAKE2sp — параллельный вариант: 8 листовых узлов BLAKE2s,
данные раздаются по узлам блоками, корневой узел хеширует конкатенацию выходов.

Реализация поверх hashlib.blake2s с параметрами дерева (fanout=8, depth=2) —
по спецификации BLAKE2 (RFC 7693 и описание древовидного режима BLAKE2sp).
"""

import hashlib

from ...veg import own_creature


_PARALLELISM = 8       # число листовых узлов
_B2_BLOCK = 64            # размер блока BLAKE2s
_OUT = 32             # размер выхода BLAKE2s


def blake2sp(data, creature=None):
    """Вычислить BLAKE2sp-хеш (32 байта) от data.

    Слой платит сам: единица за вызов и вес входа наперёд — хешируется весь
    член, это работа, а не бесплатная проверка."""
    creature = own_creature(creature)
    creature.stress(1, "blake2sp")
    creature.stress(1 + (len(data) >> 8), "blake2sp-bytes")
    # 8 листовых узлов
    leaves = []
    for i in range(_PARALLELISM):
        h = hashlib.blake2s(
            digest_size=_OUT,
            fanout=_PARALLELISM,
            depth=2,
            leaf_size=0,
            node_offset=i,
            node_depth=0,
            inner_size=_OUT,
            last_node=(i == _PARALLELISM - 1),
        )
        leaves.append(h)

    # раздать данные по узлам: блоками по 64 байта round-robin
    # узел i получает блоки [i, i+8, i+16, ...] (каждый блок 64 байта)
    n = len(data)
    pos = 0
    # обрабатываем «полосами» по PARALLELISM*BLOCK байт
    stripe = _PARALLELISM * _B2_BLOCK
    while pos < n:
        end = min(pos + stripe, n)
        chunk = data[pos:end]
        # раздать блоки chunk по узлам
        for j in range(0, len(chunk), _B2_BLOCK):
            block = chunk[j:j + _B2_BLOCK]
            node = (j // _B2_BLOCK) % _PARALLELISM
            leaves[node].update(block)
        pos = end

    # корневой узел: fanout=8, depth=2, node_depth=1, last_node=True
    root = hashlib.blake2s(
        digest_size=_OUT,
        fanout=_PARALLELISM,
        depth=2,
        leaf_size=0,
        node_offset=0,
        node_depth=1,
        inner_size=_OUT,
        last_node=True,
    )
    for h in leaves:
        root.update(h.digest())
    return root.digest()
