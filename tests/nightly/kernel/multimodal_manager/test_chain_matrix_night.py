# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ночной прогон комбинаторного стенда цепочек (вердикт архитектора к отчёту 1.15ж, вопрос 14): то, что в медленном
слое облегчено под общий потолок теста, — здесь в полный и сверхполный объём. Сбой звена посреди цепочки — 1500 цепочек
вместо 40 (soak) и 150 (стенд в текущем процессе); случайные цепочки через настоящие процессы — тысячи вместо десятков;
обе оси тяжёлых сред: пул из настоящих процессов и тела чанков ссылкой на файл. По замеру на 3.11 — меньше часа целиком.

Классы наследуют стенд ради его опор, а прогоняются только свои ночные тесты (`load_tests`): унаследованные прогоны уже
идут в быстром и медленном слоях.
"""
import unittest

from tests.contract.kernel.multimodal_manager import test_chain_matrix as stand

#: Цепочек со сбоем звена: в 10 раз больше стенда; 150 на процессах — около 160 с, 1500 — около получаса.
NIGHT_FAULTS = 1500
#: Случайных цепочек через настоящие процессы: один воркер и два (на стенде — 40 и 20).
NIGHT_RANDOM_ONE_WORKER = 2000
NIGHT_RANDOM_TWO_WORKERS = 1000
#: Параллельных цепочек на двух воркерах в процессах (на стенде — 16).
NIGHT_PARALLEL = 320


class _NightChains:
    async def test_night_faults_leave_no_residue(self):
        await self.faults(NIGHT_FAULTS, multimodal_pool_max_workers=1)

    async def test_night_random_chains_one_worker(self):
        await self.real_processes(1, NIGHT_RANDOM_ONE_WORKER)

    async def test_night_random_chains_two_workers(self):
        await self.real_processes(2, NIGHT_RANDOM_TWO_WORKERS)

    async def test_night_parallel_chains(self):
        await self.parallel(2, NIGHT_PARALLEL, multimodal_pool_mode='process')


class ChainMatrixNightProcessTest(_NightChains, stand.ChainMatrixTest):
    """Пул — настоящие процессы."""
    OVERRIDES = {'multimodal_pool_mode': 'process'}


class ChainMatrixNightFileBodyTest(_NightChains, stand.ChainMatrixTest):
    """Тела чанков уходят в воркер ссылкой на файл (порог — один байт)."""
    OVERRIDES = {'multimodal_pool_mode': 'in_process', 'structural_file_ref_threshold': 1}


NIGHT_TESTS = tuple(name for name in dir(_NightChains) if name.startswith('test_'))


def load_tests(loader, _tests, _pattern):
    """Только ночные тесты классов: унаследованные прогоны стенда здесь не повторяются."""
    suite = unittest.TestSuite()
    for case in (ChainMatrixNightProcessTest, ChainMatrixNightFileBodyTest):
        suite.addTests(case(name) for name in NIGHT_TESTS)
    return suite
