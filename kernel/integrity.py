# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Универсальный проверяльщик целостности кода (ТЗ 1.15 §1 п.31; арх 060 «Целостность критических модулей»;
записка `design_snapshots_and_world_lock.md` §4): «папка + правило включения + ожидаемый перечень → отчёт».

Один класс для двух клиентов: менеджер модулей сверяет папки модулей с табелем, `Kernel` при сборке — папки `kernel/`
и `sync/` с таблицей `kernel_table.toml`. Перечень файлов — актами `fs.dir.list`, хеш бинарного файла — актом
`fs.binary.hash` (потоково внутри акта, тело файла в ОЗУ не поднимается), текстового — окнами сессии чтения с переводом
строк, приведённым к `\n` (канон v26.125: выписанное git на Windows с `\r\n` сходится с перечнем по `\n`); алгоритм выбора путей и сравнения — чистая либа
`kernel/lib/module_hash.py`, общая с dev-инструментами `tools/module_hash.py` и `tools/kernel_table.py`.

Хеш ядра — `digest(перечень)`: md5 канонического текста «путь=хеш» по строкам в порядке путей. Перечень ядра считается
**один раз на процесс** (`listing_of_kernel`): хеш описывает код, который процесс исполняет, а код импортируется в
процесс один раз — второе ядро в том же процессе (только тесты) исполняет те же байты.
"""
import hashlib
import os

from kernel.acts import names as act_names
from kernel.lib import module_hash
from sync.atomic import Atomic

#: Папки кода ядра, входящие в хеш ядра (от корня системы); `launch/` — до-ядерный код, в хеш не входит.
KERNEL_FOLDERS = ('kernel', 'sync')
#: Ключ перечня в таблице `kernel_table.toml`.
TABLE_FILES_KEY = 'files'

#: Кеш перечня ядра на процесс: `(корень, перечень)` либо `None`.
_kernel_cache = Atomic(None)


class KernelIntegrityError(RuntimeError):
    """Код ядра не сошёлся с таблицей хешей (или таблица не по форме): сборка ядра отказана."""


class IntegrityChecker:
    """Перечень папки по правилу включения и сверка с ожидаемым — через менеджер актов данного ядра."""

    __slots__ = ('_lister', '_hasher', '_open', '_read', '_close')

    def __init__(self, acts):
        self._lister = acts.kernel_get_act_atomic(act_names.FS_DIR_LIST_ACT_NAME)
        self._hasher = acts.kernel_get_act_atomic(act_names.FS_BINARY_HASH_ACT_NAME)
        self._open = acts.kernel_get_act_atomic(act_names.FS_FILE_SESSION_OPEN_ACT_NAME)
        self._read = acts.kernel_get_act_atomic(act_names.FS_FILE_SESSION_READ_ACT_NAME)
        self._close = acts.kernel_get_act_atomic(act_names.FS_FILE_SESSION_CLOSE_ACT_NAME)

    def file_digest(self, path):
        """md5 файла по правилу либы (арх 060 «Детерминизм», канон v26.125): бинарь по имени — актом хеша, потоково
        внутри акта, байт в байт; текст и неизвестное — окнами сессии чтения в `FileDigest` (перевод строк текста
        приводится к `\\n`, неизвестное решает содержимое)."""
        if module_hash.kind_by_name(path) == module_hash.KIND_BINARY:
            return self._hasher.run(path, module_hash.ALGORITHM).value
        digest = module_hash.FileDigest(path)
        talon = self._open.run(path, 'read').value
        try:
            while True:
                chunk = self._read.run(talon, module_hash.READ_WINDOW).value
                if not chunk:
                    return digest.hexdigest()
                digest.update(chunk)
        finally:
            self._close.run(talon)

    def walk(self, folder):
        """Все файлы папки рекурсивно как относительные пути с `/`; каталоги-исключения не обходятся."""
        out = []
        stack = ['']
        while stack:
            rel_dir = stack.pop()
            current = os.path.join(folder, rel_dir) if rel_dir else folder
            for entry in sorted(self._lister.run(current).value, key=lambda item: item.name):
                rel = f'{rel_dir}/{entry.name}' if rel_dir else entry.name
                if entry.is_dir:
                    if entry.name not in module_hash.ALWAYS_EXCLUDE_DIRS:
                        stack.append(rel)
                elif entry.is_file:
                    out.append(rel)
        return out

    def listing(self, folder, include=(), exclude=()):
        """Перечень «путь → md5» папки по правилу включения со строкой правила под `RULE_KEY`."""
        out = {module_hash.RULE_KEY: module_hash.rule_digest(include, exclude)}
        for rel in module_hash.select(self.walk(folder), include, exclude):
            out[rel] = self.file_digest(os.path.join(folder, *rel.split('/')))
        return out

    def check(self, folder, include, exclude, expected):
        """Сверить папку с ожидаемым перечнем; вернуть `IntegrityReport`."""
        return module_hash.compare(expected, self.listing(folder, include, exclude))


def digest(listing):
    """Хеш всего перечня: md5 канонического текста «путь=хеш» по строкам в порядке нормализованных путей."""
    text = '\n'.join(f'{key}={listing[key]}' for key in sorted(listing, key=module_hash.normalize))
    return hashlib.new(module_hash.ALGORITHM, text.encode('utf-8')).hexdigest()


def listing_of_kernel(checker, root):
    """Перечень кода ядра: папки `KERNEL_FOLDERS` корня системы, пути с префиксом папки; один раз на процесс."""
    cached = _kernel_cache.get()
    if cached is not None and cached[0] == root:
        return cached[1]
    listing = {module_hash.RULE_KEY: module_hash.rule_digest((), ())}
    for folder in KERNEL_FOLDERS:
        for rel, value in checker.listing(os.path.join(root, folder)).items():
            if rel != module_hash.RULE_KEY:
                listing[f'{folder}/{rel}'] = value
    _kernel_cache.set((root, listing))
    return listing


def check_table_shape(table):
    """Таблица хешей ядра после `tomllib`: словарь с `files` — «путь → md5»; иначе `KernelIntegrityError`."""
    if not isinstance(table, dict) or not isinstance(table.get(TABLE_FILES_KEY), dict):
        raise KernelIntegrityError(f'таблица хешей ядра — словарь с перечнем [{TABLE_FILES_KEY}] «путь → md5»')
    files = table[TABLE_FILES_KEY]
    for key, value in files.items():
        if not isinstance(key, str) or not isinstance(value, str) or len(value) != 32:
            raise KernelIntegrityError(f'таблица хешей ядра: запись {key!r} = {value!r} не по форме «путь → md5»')
    return files


__all__ = ['IntegrityChecker', 'KernelIntegrityError', 'KERNEL_FOLDERS', 'TABLE_FILES_KEY', 'digest',
           'listing_of_kernel', 'check_table_shape']
