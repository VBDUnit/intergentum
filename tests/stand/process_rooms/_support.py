# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда процессной комнаты: родитель — ядро теста с конфигурацией запуска; ребёнок — настоящий процесс
`python -m launch.main` с общим набором модулей стендов (настоящий bootstrap + фикстуры `boot_tools`, `stand_rooms`).

Настройки ребёнка — текущий файл ядра в папке настроек набора (`--settings_dir`); маленькие кластеры глобальных — общие для обеих сторон (разметку
сегмента задаёт корень, ребёнок подключается к ней по имени).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio

from kernel.launch_config import LaunchConfiguration
from kernel.tools.model import OUTCOME_ERROR
from tests._support.module_packages import load_modules
from tests._support.waiting import CHILD_DEADLINE
from tests.contract.kernel.process_rooms._support import (ChannelsAsyncContractCase, as_module, text,
                                                          wait_until_async)

__all__ = ('ProcessRoomStandCase', 'as_module', 'text', 'wait_until_async', 'CHILD_DEADLINE', 'OUTCOME_ERROR')

#: Кластер глобальных в стенде — 64 КиБ: толстая переменная (≈210 КиБ) заведомо в него не влезает.
CLUSTER = 64 * 1024


class ProcessRoomStandCase(ChannelsAsyncContractCase):
    def parent_modules(self):
        from tests.stand.bootstrap._support import shared_parent_set
        return shared_parent_set(self)

    async def parent_kernel(self, **overrides):
        """Родитель процессной (контейнерной) комнаты: конфигурация запуска на общий набор (настоящий bootstrap +
        фикстуры стендов, `tests/stand/bootstrap/_support.py`), модули загружены, главный корень поднят. Ждать корень
        обязательно: bootstrap поднимает его задачей по «все модули загружены», и комната теста без эмиттера,
        созданная раньше, стала бы главной — её смерть закончила бы Run родителя посреди теста."""
        modules, settings_dir = self.parent_modules()
        launch = LaunchConfiguration.parse([f'--modules={modules}', f'--settings_dir={settings_dir}'])
        overrides.setdefault('globals_cluster_bytes', CLUSTER)
        kernel, _ = self.make_channels_kernel(launch=launch, **overrides)
        load_modules(kernel, modules, {})
        self.addAsyncCleanup(self._stop, kernel)
        self.assertTrue(await wait_until_async(
            lambda: kernel.modules.kernel_call_module_function_atomic('bootstrap', 'get_root_room') is not None,
            CHILD_DEADLINE), 'корень родителя поднят')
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
