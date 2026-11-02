# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Остановить идущую генерацию агента — одна ручка на все двери: публичная `inference_abort_generation` (стык
модуля зацикливаний) и пункт меню агента «Остановить генерацию» (решение владельца 02.11). Поток закрывается `abort`,
полученное остаётся с меткой «прервано» (М-5), повторов нет — остановка воля звонящего."""
import asyncio

from modules.inference import state


def generating(agent_id):
    """Идёт ли у агента генерация: открыт поток и жива её задача."""
    return state.STREAMS.contains(agent_id) and state.TASKS.contains(agent_id)


async def abort(agent_id):
    """Остановить генерацию агента и дождаться конца её задачи → `True`; генерации нет — `False`."""
    if not state.STREAMS.contains(agent_id):
        return False                              # поток не открыт: прерывать нечего
    found, entry = state.TASKS.try_get(agent_id)
    if not found:
        return False
    ctx = state.CTX
    _token, handle = entry
    handle.cancel()
    try:
        await handle.result_async(lambda: state.CTX is ctx)
    except asyncio.CancelledError:
        pass                                      # отменили мы: так задача и кончается
    return True
