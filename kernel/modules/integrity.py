# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Целостность модуля при старте (арх 060 «Целостность критических модулей»; ТЗ 1.13 §1 п.4): перечень файлов по
правилу включения актами, хеш каждого файла актом `fs.binary.hash` (потоково внутри акта — тело файла в ОЗУ не
поднимается), сверка с табелем пофайлово. Алгоритм выбора и сравнения — `kernel/lib/module_hash.py`, общий с
dev-инструментом `tools/module_hash.py`.
"""
import os

from kernel.acts import names as act_names
from kernel.lib import module_hash


def _walk(acts, folder):
    """Все файлы папки рекурсивно как относительные пути с `/`; каталоги-исключения не обходятся."""
    lister = acts.kernel_get_act_atomic(act_names.FS_DIR_LIST_ACT_NAME)
    out = []
    stack = ['']
    while stack:
        rel_dir = stack.pop()
        current = os.path.join(folder, rel_dir) if rel_dir else folder
        for entry in sorted(lister.run(current).value, key=lambda item: item.name):
            rel = f'{rel_dir}/{entry.name}' if rel_dir else entry.name
            if entry.is_dir:
                if entry.name not in module_hash.ALWAYS_EXCLUDE_DIRS:
                    stack.append(rel)
            elif entry.is_file:
                out.append(rel)
    return out


def listing(acts, folder, include, exclude):
    """Перечень «путь → md5» папки модуля по правилу включения, со строкой правила под `RULE_KEY`."""
    hasher = acts.kernel_get_act_atomic(act_names.FS_BINARY_HASH_ACT_NAME)
    out = {module_hash.RULE_KEY: module_hash.rule_digest(include, exclude)}
    for rel in module_hash.select(_walk(acts, folder), include, exclude):
        out[rel] = hasher.run(os.path.join(folder, *rel.split('/')), module_hash.ALGORITHM).value
    return out


def check(acts, folder, include, exclude, expected):
    """Сверить папку с перечнем табеля; вернуть `IntegrityReport`."""
    return module_hash.compare(expected, listing(acts, folder, include, exclude))
