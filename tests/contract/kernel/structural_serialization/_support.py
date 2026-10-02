# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов структурного слоя сериализации (ТЗ 1.11а §3; `design_structural_serialization.md`).

Ядро — то же, что у тестов единиц информации (шапка 64 байта, порог вечной холодности 4 КиБ, своп во временном
каталоге): холодный чанк и чанк-ссылка помещаются в тест. Режимы укладки собираются помощником `modes()` с
безопасными умолчаниями теста; тела по ссылке — только там, где тест просит. Файлы тесты трогают напрямую:
это оснастка, ей внешний мир разрешён.
"""
import asyncio
import os

from kernel.blocks.model import COLD
from kernel.serialization.structural import (BODY_BYTES, META_ALL, RECIPIENT_PROCESS_WITH_KERNEL, PackModes)
from tests.contract.kernel.data_units._support import (HEADER, THRESHOLD, UnitsAsyncContractCase, UnitsContractCase,
                                                       as_module, text_message)
from tests.contract.kernel.block_manager._support import payload

__all__ = ['HEADER', 'THRESHOLD', 'as_module', 'text_message', 'payload', 'modes', 'StructuralContractCase',
           'StructuralAsyncContractCase']

#: Размер холодного чанка в тестах: больше шапки, меньше порога вечной холодности.
COLD_SIZE = 1000
#: Размер чанка-ссылки в тестах: больше порога вечной холодности.
LINK_SIZE = THRESHOLD + 1000


def modes(**overrides):
    """Режимы укладки с умолчаниями теста: получатель с ядром, все тела байтами, порог ссылки — ноль байт
    (любое тело, которому режим разрешил ссылку, едет ссылкой)."""
    values = dict(recipient=RECIPIENT_PROCESS_WITH_KERNEL, own_file_body=BODY_BYTES, foreign_file_body=BODY_BYTES,
                  dedup_bodies=True, meta_areas=META_ALL, keep_ids=True, file_ref_threshold=0)
    values.update(overrides)
    return PackModes(**values)


class _StructuralMixin:
    def make_kernel_for_structures(self, **overrides):
        return self.make_units_kernel(**overrides)

    @staticmethod
    def hot_chunk(kernel, data=b'hot', **kwargs):
        with as_module('tester'):
            return kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(data, **kwargs)

    @staticmethod
    async def cold_chunk(kernel, seed=1, size=COLD_SIZE, **kwargs):
        """Холодный чанк: тело в собственном файле системы (своп), в ОЗУ — шапка."""
        with as_module('tester'):
            chunk = kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(payload(size, seed), **kwargs)
        outcome = await chunk.request_cool_async()
        assert outcome.changed, outcome
        return chunk

    def link_file(self, name='link.bin', seed=2, size=LINK_SIZE):
        path = os.path.join(self._tmp_dir(), name)
        with open(path, 'wb') as f:
            f.write(payload(size, seed))
        return path

    @staticmethod
    async def link_chunk(kernel, path, **kwargs):
        """Вечно холодный чанк из чужого файла (файл больше порога — блок-ссылка без копирования)."""
        with as_module('tester'):
            return await kernel.activities.kernel_create_binary_chunk_from_file_async(path, **kwargs)

    @staticmethod
    def swap_state(kernel):
        return kernel.blocks.kernel_get_swap_state_atomic()

    @staticmethod
    async def cycle(kernel):
        return await kernel.blocks.kernel_run_swap_cycle_async()

    @staticmethod
    def tamper(path, extra=b'!'):
        """Изменить файл снаружи так, чтобы отпечаток (размер и время) точно разошёлся."""
        with open(path, 'ab') as f:
            f.write(extra)
        stat = os.stat(path)
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000))

    @staticmethod
    def run(coro):
        return asyncio.run(coro)


class StructuralContractCase(_StructuralMixin, UnitsContractCase):
    pass


class StructuralAsyncContractCase(_StructuralMixin, UnitsAsyncContractCase):
    pass


COLD_TEMPERATURE = COLD
