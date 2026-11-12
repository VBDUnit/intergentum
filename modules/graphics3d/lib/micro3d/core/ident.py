# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""core.ident — стабильные идентификаторы по именам (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §10.2, §14.1).

`stable_id(имя)` — 64-битное знаковое целое, детерминированно из строки (blake2b из stdlib,
digest_size=8). 64 бита, а не 32 — из-за столкновений хешей (парадокс дней рождения: при 100 000
имён 32-битные совпадут с вероятностью ≈ 69 %, 64-битные ≈ 3·10⁻¹⁰). Столкновения всё равно
обязан замечать тот, кто собирает манифест: склеивать два имени в один id молча нельзя.
"""
import hashlib as _hashlib

from .errors import MalformedError


def stable_id(name):
    """Стабильный int64 по строке-имени. Одинаковое имя → одинаковый id в любом процессе."""
    if not isinstance(name, str):
        raise MalformedError("stable_id: the name is a string")
    d = _hashlib.blake2b(name.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(d, "little", signed=True)


def frame_face_id(node_name, local_id):
    """Идентичность грани в КАДРЕ и в событиях дельты: локальный id, солёный уникальным именем узла
    («имя узла#локальный id», АРХ_РЕНДЕР §23.2). Одно определение для рендера и реестра имён
    (закон когерентности, АРХ_ДИАГНОСТИКА §1)."""
    return stable_id("%s#%d" % (node_name, local_id))


class UniqueNames:
    """Раздатчик уникальных имён: первое вхождение — как есть, повторы — «имя#k» по порядку.
    Одно правило для имён граней CAD (§14.1) и источников света (`light.<имя>`, §10.3)."""
    __slots__ = ("_seen",)

    def __init__(self):
        self._seen = {}

    def take(self, base):
        """→ (уникальное имя, номер повтора: 0 — первое вхождение)."""
        n = self._seen.get(base, 0)
        self._seen[base] = n + 1
        return (base if n == 0 else "%s#%d" % (base, n)), n
