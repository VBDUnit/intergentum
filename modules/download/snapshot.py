# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пер-туловая тройка снимков (арх §7): I/P пер-исполнения — `None` у всех тулов (всё нужное — в ленте и на диске).
Восстановление — тело того же тула с аргументами из записи активности (у модуля секретных аргументов нет), а смысл
контракта живёт в самом теле, одном и для нового вызова, и для воскрешённого:
- `download` — ПРОДОЛЖЕНИЕ: тело находит своё сообщение состояния (`tool_state`, строка `target:`) и докачивает с
  размера `.download` на диске;
- `download_inline` — РЕСТАРТ с очисткой: тело удаляет свой недокачанный результат и качает заново;
- `download_async` — РЕСТАРТ по отметке: напечатанный вызов уже в ленте — повтора нет, только ожидание ответа;
- шестёрка `get_*` — РЕСТАРТ: чистый повторный запрос.
Имена протокола носит только `main.py`."""
from modules.download import state


def _bodies():
    from modules.download import tools
    return {descriptor['name']: body for descriptor, body in tools.all_tools(state.SETTINGS)}


def tool_i_state(ctx, capture, tool_activity):
    return None


def tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def tool_restore_body(ctx, tool_activity, i_state, p_states, load_params):
    body = _bodies()[tool_activity.tool_name]
    arguments = {name: value for name, value in tool_activity.arguments}

    async def resumed():
        return await body(**arguments)
    return resumed
