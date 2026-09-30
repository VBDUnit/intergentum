# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов менеджера тулов (ТЗ 1.10 §3; приложение `TZ_phase1_10_appendix_verdicts.md`).

Ядро «в одиночестве» (менеджер тулов стартует последним). Идентичность модуля — кадр `module_function`
(`as_module`), как это сделает `ModuleContext` (1.13). Тела тулов исполняются задачами цикла, поэтому тесты
исполнения — асинхронные (`ToolsAsyncContractCase`); тесты реестра — синхронные.
"""
import asyncio
import time

from kernel.entities.activity import ToolLaunchParams
from kernel.tools import (SECRET_PLACEHOLDER, RoomAgentRootCreateParameters, RoomToolRootCreateParameters,
                          ToolArgument)
from tests.contract.kernel.data_units._support import (UnitsAsyncContractCase, UnitsContractCase, as_activity,
                                                       as_module)
from tests.contract.sync._support import DEADLINE

__all__ = ('ToolsContractCase', 'ToolsAsyncContractCase', 'as_module', 'as_activity', 'A', 'DESCRIPTION', 'TOOL_FINISHED',
           'TOOL_BODY_FINISHED_AFTER_DELETE', 'SECRET_PLACEHOLDER', 'keep')

DESCRIPTION = {'ru': 'тестовый тул', 'en': 'test tool'}
TOOL_FINISHED = 'tool_activity_finished_atomic'
TOOL_BODY_FINISHED_AFTER_DELETE = 'tool_body_finished_after_delete_atomic'
#: Период тикера таймаутов в тестах: 20 мс — секунда таймаута проходит за секунду, но тест видит каждый такт.
TICK = 0.02


def A(name, kind='text', *, optional=False, secret=False):
    """Короткая запись аргумента тула с описаниями на двух языках."""
    return ToolArgument(name, kind, {'ru': f'аргумент {name}', 'en': f'argument {name}'}, optional=optional,
                        secret=secret)


async def noop_body(**kwargs):
    return None


def keep(store, key, value):
    """Запомнить значение в словаре из синхронного обработчика: обработчик обязан вернуть None."""
    store.setdefault(key, value)


class _ToolsMixin:
    def make_tools_kernel(self, **overrides):
        overrides.setdefault('tools_timeout_tick', TICK)
        overrides.setdefault('kernel_language', 'en')
        return self.make_units_kernel(**overrides)

    @staticmethod
    def register(kernel, name, body=noop_body, arguments=(), *, module='tester', description=DESCRIPTION,
                 default_timeout=0, **extra):
        """Зарегистрировать тул от имени модуля; описания и таймаут — по умолчанию."""
        with as_module(module):
            return kernel.tools.kernel_register_tool_atomic(name, body, description, arguments,
                                                            default_timeout=default_timeout, **extra)

    @staticmethod
    def register_tool_room(kernel, name, arguments=(), *, isolation_argument=None, module='tester',
                           description=DESCRIPTION, default_timeout=0, **extra):
        """Комнатный тул с корнем-тулом от имени модуля (приложение §4а)."""
        with as_module(module):
            return kernel.tools.kernel_register_tool_room_tool_atomic(
                name, description, arguments, RoomToolRootCreateParameters(isolation_argument),
                default_timeout=default_timeout, **extra)

    @staticmethod
    def register_agent_room(kernel, name, configure, arguments=(), *, isolation_argument=None, root=None,
                            module='tester', description=DESCRIPTION, default_timeout=0, **extra):
        """Комнатный тул с корнем-агентом от имени модуля: `configure` — функция настройки корневой под замком."""
        if root is None:
            root = RoomAgentRootCreateParameters(configure, isolation_argument)
        with as_module(module):
            return kernel.tools.kernel_register_agent_room_tool_atomic(name, description, arguments, root,
                                                                       default_timeout=default_timeout, **extra)

    @staticmethod
    def launch(kernel, emitter_id, name, arguments=(), *, module='tester', **params):
        """Создать инструментальную активность тула (как это делает распознаватель) → идентификатор."""
        with as_module(module):
            return kernel.activities.kernel_create_tool_activity_atomic(
                emitter_id, ToolLaunchParams(name, arguments, **params))

    def collect(self, kernel, event, module='watcher'):
        """Список нагрузок события — синхронная подписка."""
        seen = []
        self.subscribe(kernel, event, lambda payload: seen.append(payload), module=module)
        return seen

    @staticmethod
    async def wait_for(predicate, seconds=DEADLINE):
        """Дождаться предиката в тесте (короткие уступки циклу); `False` — вышел дедлайн."""
        stop_at = time.monotonic() + seconds
        while not predicate():
            if time.monotonic() >= stop_at:
                return False
            await asyncio.sleep(0.002)
        return True

    async def wait_gone(self, kernel, activity_id, seconds=DEADLINE):
        ok = await self.wait_for(lambda: not kernel.activities.kernel_activity_exists_atomic(activity_id), seconds)
        self.assertTrue(ok, f'активность {activity_id.value} не завершилась за {seconds} с')

    async def run_tool(self, kernel, emitter_id, name, arguments=(), **params):
        """Запустить тул и дождаться его смерти; вернуть нагрузку события «завершила исполнение»."""
        finished = self.collect(kernel, TOOL_FINISHED, module=f'watcher-{name}')
        activity_id = self.launch(kernel, emitter_id, name, arguments, **params)
        await self.wait_gone(kernel, activity_id)
        mine = [p for p in finished if p.activity_id == activity_id]
        self.assertEqual(len(mine), 1, f'событие «завершила исполнение» ожидалось ровно один раз: {mine!r}')
        return mine[0]

    @staticmethod
    def texts(kernel, activity_id):
        """Тексты всех сообщений ленты активности (текстовые чанки склеены)."""
        out = []
        for message in kernel.activities.kernel_get_feed_snapshot_non_atomic(activity_id).messages:
            out.append(''.join(chunk.text for chunk in message.chunks if hasattr(chunk, 'text')))
        return out


class ToolsContractCase(_ToolsMixin, UnitsContractCase):
    pass


class ToolsAsyncContractCase(_ToolsMixin, UnitsAsyncContractCase):
    pass
