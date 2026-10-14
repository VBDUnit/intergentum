# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Полный комбинаторный стенд цепочек (заход 1.11г) в тяжёлых средах: все прогоны стенда
`tests/contract/kernel/multimodal_manager/test_chain_matrix.py` повторяются с пулом из настоящих процессов и с телами
чанков, уезжающими в воркер ссылкой на файл (порог — один байт). Десятки тысяч цепочек через процессы — десятки минут,
поэтому слой медленный (`python -m tests --slow`); быстрый слой держит те же прогоны в текущем процессе и короткие
прогоны в настоящих процессах внутри самого стенда. Перебор сбоев в процессах здесь облегчён (`PROCESS_FAULTS`), полный
и сверх того — ночной слой (`tests/nightly/kernel/multimodal_manager/test_chain_matrix_night.py`).

Модуль стенда импортируется целиком, а не именами: класс быстрого слоя, попав в пространство имён этого модуля,
был бы найден загрузчиком и прогнан второй раз.
"""
from tests.contract.kernel.multimodal_manager import test_chain_matrix as stand


#: Цепочек со сбоем звена в настоящих процессах: 150 стенда — около 160 с на процессах, сверх потолка теста раннера
#: (120 с); 40 укладываются с запасом. Полный объём — ночной слой (`tests/nightly/`, вердикт к отчёту 1.15ж, вопрос 14).
PROCESS_FAULTS = 40


class ChainMatrixProcessTest(stand.ChainMatrixTest):
    """Те же прогоны, пул — настоящие процессы (ось «текущий процесс / отдельный процесс»)."""
    OVERRIDES = {'multimodal_pool_mode': 'process'}

    async def test_errors_and_early_stop_leave_no_residue(self):
        await self.faults(PROCESS_FAULTS, multimodal_pool_max_workers=1)


class ChainMatrixFileBodyTest(stand.ChainMatrixTest):
    """Те же прогоны, тела чанков уходят в воркер ссылкой на файл, а не байтами (порог — один байт)."""
    OVERRIDES = {'multimodal_pool_mode': 'in_process', 'structural_file_ref_threshold': 1}
