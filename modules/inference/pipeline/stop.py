# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Остановить идущую генерацию агента — одна ручка на все двери: публичная `inference_abort_generation` (стык
модуля зацикливаний, кнопка «Стоп» окна) и пункт меню агента «Остановить генерацию» (решения владельца 02.11 и
12.11). Повторов нет, следа провала нет — остановка воля звонящего; новое сообщение ленты — новая генерация.

Генерация — жива её задача и у агента есть фаза (`pipeline/phase.py`), в любой фазе: подготовка запроса, очередь к
провайдеру, подключение, поток, пауза перед повтором (письмо сессии GUI 12.11). Одной задачи мало: задача заводится на
каждое сообщение ленты и сперва решает, нужна ли генерация вообще; фаза ставится, когда решила, что нужна. Остановка —
отмена задачи: отмена приходит в точку ожидания, где задача стоит, а места, которые она держит (место у провайдера,
сеанс эффектора, открытый поток), отпускаются в `finally`.

Одна точка, где отменять нельзя, — ожидание акта открытия потока: поток, открытый актом, но не дошедший до генерации,
закрыть было бы некому. Пока поток открывается, у агента запись в `state.CONNECTING`; остановка тогда задачу не
отменяет, а помечает запись «остановить» — генерация, получив поток, закрывает его сама и выходит (`GenerationStopped`).
Решение «отменить или пометить» и вход и выход генерации из открытия — одной операцией над записью словаря:
наложиться им не на что."""
import asyncio

from modules.inference import state
from modules.inference.pipeline import phase

#: Поток открывается: отменять задачу нельзя.
CONNECTING = 'connecting'
#: Остановку попросили, пока поток открывался: генерация закроет его сама.
STOP = 'stop'


class GenerationStopped(Exception):
    """Генерацию остановили, пока открывался поток: поток закрыт, задача выходит без повтора (`generation.run`)."""


def generating(agent_id):
    """Идёт ли у агента генерация: жива её задача и есть фаза (любая)."""
    return state.TASKS.contains(agent_id) and phase.current(state.CTX, agent_id) is not None


def connecting(agent_id):
    """Генерация входит в открытие потока (вызывается прямо перед актом открытия, без ожиданий между ними)."""
    state.CONNECTING.set(agent_id, CONNECTING)


def connected(agent_id):
    """Генерация вышла из открытия потока (удачно или нет) → остановку просили, пока он открывался."""
    _found, previous = state.CONNECTING.try_remove(agent_id)
    return previous == STOP


async def abort(agent_id):
    """Остановить генерацию агента и дождаться конца её задачи → `True`; генерации нет — `False`."""
    found, entry = state.TASKS.try_get(agent_id)
    if not found or phase.current(state.CTX, agent_id) is None:
        return False
    ctx = state.CTX
    _token, handle = entry
    opening, _previous = state.CONNECTING.update_or_remove(
        agent_id, lambda present, value: (True, STOP) if present else (False, None))
    if not opening:
        handle.cancel()                           # поток не открывается: отмена приходит в ожидание задачи
    try:
        await handle.result_async(lambda: state.CTX is ctx)
    except asyncio.CancelledError:
        pass                                      # отменили мы: так задача и кончается
    return True
