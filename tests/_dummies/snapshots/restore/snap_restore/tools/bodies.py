# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тела тулов модуля-восстановителя и тела, которые он отдаёт при восстановлении (три паттерна канона 060:
продолжение, обрыв, рестарт)."""
import asyncio

from kernel.tools import ToolArgument

HOLD_DESCRIPTION = {'ru': 'держать активность живой', 'en': 'keep the activity alive'}
SECRET_DESCRIPTION = {'ru': 'тул с секретным аргументом', 'en': 'tool with a secret argument'}
SECRET_ARGUMENTS = (ToolArgument('user', description={'ru': 'имя', 'en': 'user'}),
                    ToolArgument('password', description={'ru': 'пароль', 'en': 'password'}, secret=True))
CHECKED_DESCRIPTION = {'ru': 'тул, запускаемый с функцией-проверкой', 'en': 'tool launched with a pre-launch check'}
ABORTED_TEXT = 'исполнение прервано восстановлением из снимка: продолжение небезопасно'


def _mark(kind):
    from kernel.action_context import current_identity
    from kernel.system_acts import monotonic
    from modules.snap_restore import state
    frames = [frame for frame in state.CTX.kernel_get_action_context_atomic() if frame.kind == 'tool_body']
    frame = frames[-1]
    state.BODY_RUNS.append((frame.activity, frame.entity, kind, state.CTX.kernel_is_snapshot_loading_atomic(),
                            monotonic(), current_identity()))


async def hold(**kwargs):
    """Тело-долгожитель (первый запуск)."""
    _mark('start')
    while True:
        await asyncio.sleep(0.02)


async def secret(user, password):
    _mark('start')
    while True:
        await asyncio.sleep(0.02)


async def checked(**kwargs):
    _mark('start')
    while True:
        await asyncio.sleep(0.02)


async def continue_hold():
    """Паттерн «продолжение»: восстановленное тело живёт дальше."""
    _mark('continue')
    while True:
        await asyncio.sleep(0.02)


async def abort():
    """Паттерн «обрыв»: замечание в ленту и штатное завершение (у тула с секретным аргументом рестарт невозможен)."""
    _mark('abort')
    return ABORTED_TEXT


async def restart_checked():
    _mark('restart')
    while True:
        await asyncio.sleep(0.02)


async def allow_launch():
    from modules.snap_restore import state
    state.CHECK_CALLS.append(True)
    return True
