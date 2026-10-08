# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда процессной комнаты: родитель — ядро теста с конфигурацией запуска; ребёнок — настоящий процесс
`python -m launch.main` с набором модулей `tests/_dummies/process_rooms/child_set/` (фикстура `stand_rooms`).

Настройки ребёнка — файл `global_settings.toml` во временной папке теста; маленькие кластеры глобальных — общие для
обеих сторон (разметку сегмента задаёт корень, ребёнок подключается к ней по имени)."""
import asyncio
import os
import shutil
import tempfile

from kernel.launch_config import LaunchConfiguration
from kernel.tools.model import OUTCOME_ERROR
from tests.contract.kernel.process_rooms._support import (DEADLINE, ChannelsAsyncContractCase, as_module, set_dir,
                                                          text, wait_until_async)

__all__ = ('ProcessRoomStandCase', 'as_module', 'text', 'wait_until_async', 'CHILD_DEADLINE', 'OUTCOME_ERROR')

#: Потолок ожиданий настоящих процессов: старт системы-ребёнка — сборка ядра и загрузка модулей.
CHILD_DEADLINE = DEADLINE * 3
#: Кластер глобальных в стенде — 64 КиБ: толстая переменная (≈210 КиБ) заведомо в него не влезает.
CLUSTER = 64 * 1024


class ProcessRoomStandCase(ChannelsAsyncContractCase):
    def _settings_file(self, folder, **values):
        lines = [f'{key} = {value!r}' if not isinstance(value, bool) else f'{key} = {str(value).lower()}'
                 for key, value in values.items()]
        path = os.path.join(folder, 'global_settings.toml')
        with open(path, 'w', encoding='utf-8') as stream:
            stream.write('\n'.join(lines).replace("'", '"') + '\n')
        return path

    def make_parent(self, modules_set='child_set', **overrides):
        """Родитель: ядро с конфигурацией запуска (папка модулей и файл настроек ребёнка), модули набора загружены."""
        folder = tempfile.mkdtemp(prefix='fmaos-rooms-')
        self.addCleanup(lambda: shutil.rmtree(folder, ignore_errors=True))
        swap = os.path.join(folder, 'child_swap')
        os.makedirs(swap)
        child_values = dict(block_swap_dir=swap, kernel_language='en', globals_cluster_bytes=CLUSTER)
        settings_path = self._settings_file(folder, **child_values)
        modules_dir = set_dir(modules_set)
        launch = LaunchConfiguration.parse([f'--modules={modules_dir}', f'--settings={settings_path}'])
        overrides.setdefault('globals_cluster_bytes', CLUSTER)
        kernel, _ = self.make_channels_kernel(launch=launch, **overrides)
        kernel.modules.kernel_load_modules_non_atomic(modules_dir, {})
        self.addAsyncCleanup(self._stop, kernel)
        return kernel

    @staticmethod
    async def _stop(kernel):
        if kernel.is_alive() and not kernel.is_shutting_down():
            await asyncio.wait_for(kernel.kernel_shutdown_async(), CHILD_DEADLINE)

    def mirror_log(self, kernel):
        """Тексты всего, что перекачка положила в ленты-зеркала, по комнатам и по порядку (подписка — до создания
        комнаты: ребёнок может ответить раньше, чем тест получит её идентификатор)."""
        import collections
        from kernel.events import FORM_SYNC
        texts = collections.defaultdict(list)

        def keep(payload):
            if payload.message is not None:
                texts[payload.activity_id].append(' '.join(chunk.text for chunk in payload.message.chunks_non_atomic()
                                                           if hasattr(chunk, 'text')))
            return None
        with as_module('observer'):
            kernel.events.kernel_subscribe_atomic('after_kernel_add_message_if_absent_atomic', keep, FORM_SYNC)
        return texts

    def finished(self, kernel):
        """Исходы завершения инструментальных активностей: активность → (исход, текст ошибки)."""
        from kernel.events import FORM_SYNC
        outcomes = {}
        with as_module('observer'):
            kernel.events.kernel_subscribe_atomic(
                'tool_activity_finished_atomic',
                lambda payload: outcomes.setdefault(payload.activity_id, (payload.outcome, payload.error_text)) and None,
                FORM_SYNC)
        return outcomes

    async def gone(self, kernel, activity_id):
        await asyncio.wait_for(kernel.activities.kernel_wait_activity_gone_async(activity_id), CHILD_DEADLINE)
