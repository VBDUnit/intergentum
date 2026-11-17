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

Отмена — сигнал задаче, причина — состояние её `Control`. Явная остановка необратима и сильнее таймаута.
Открытие и закрытие потока защищены от отмены: попросивший остановку ждёт, пока задача получит и освободит ресурс.
Сторож может отменить только текущий читаемый поток; отметка прошлой попытки в следующую не переносится."""
import asyncio

from sync.base import holders_alive_sanity
from sync.locks import Lock
from modules.inference import state
from modules.inference.pipeline import phase


class GenerationStopped(Exception):
    """Явная остановка задачи: выйти без повтора и переоценки ленты (`generation.run`)."""


def generating(agent_id):
    """Идёт ли у агента генерация: жива её задача и есть фаза (любая)."""
    return state.TASKS.contains(agent_id) and phase.current(state.CTX, agent_id) is not None


class Control:
    """Управление одной задачей генерации (тот же объект служит её токеном в `state.TASKS`).

    Замок держит только переходы и отправку отмены; ожиданий задачи и актов внутри нет.
    Причина отмены привязана к задаче и к текущей попытке, а не к переиспользуемому id агента.
    """

    def __init__(self):
        self._lock = Lock('inference.generation.control', floor_check=False)
        self._stopped = False
        self._protected = False
        self._stream = None
        self._watchdog = False

    def _held(self):
        return self._lock.held(holders_alive_sanity(self._lock))

    def check(self):
        with self._held():
            if self._stopped:
                raise GenerationStopped('генерация остановлена по явному запросу')

    def protect(self):
        """Вход в приобретение ресурса: стоп до входа — акта уже не будет."""
        with self._held():
            if self._stopped:
                raise GenerationStopped('генерация остановлена до открытия потока')
            self._protected = True

    def unprotect(self):
        with self._held():
            self._protected = False
            return self._stopped

    def reading(self, stream):
        with self._held():
            self._stream = stream
            self._watchdog = False

    def closing(self):
        """Завершающий акт должен доработать и при повторном нажатии «Стоп»."""
        with self._held():
            self._protected = True
            self._stream = None
            self._watchdog = False

    def request_stop(self, handle):
        with self._held():
            if self._stopped:
                return
            self._stopped = True
            if not self._protected:
                handle.cancel()

    def request_watchdog(self, stream, handle):
        with self._held():
            if self._stopped or self._protected or self._stream is not stream or self._watchdog:
                return False
            self._watchdog = True
            handle.cancel()
            return True

    def take_watchdog(self, stream):
        with self._held():
            hit = self._stream is stream and self._watchdog and not self._stopped
            self._stream = None
            self._watchdog = False
            return hit


async def abort(agent_id):
    """Остановить генерацию агента и дождаться конца её задачи → `True`; генерации нет — `False`."""
    found, entry = state.TASKS.try_get(agent_id)
    if not found or phase.current(state.CTX, agent_id) is None:
        return False
    ctx = state.CTX
    control, handle = entry
    control.request_stop(handle)
    try:
        await handle.result_async(lambda: state.CTX is ctx)
    except asyncio.CancelledError:
        pass                                      # отменили мы: так задача и кончается
    return True
