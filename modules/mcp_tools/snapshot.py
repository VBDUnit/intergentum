# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пер-туловая тройка снимков аватаров (арх §7 «Снапшот-контракт класса аватаров»): одна функция каждого вида на
модуль. Пер-исполненческого состояния нет (сессия сервера в снимок непереносима) — `None`. Восстановление — каскад
судьбы вызова; этап М1 — его последняя ступень, умолчание «обрыв»: честный текст в ленту и финал исходом «ошибка»
(внешний сервер мог успеть выполнить действие — автоповтор небезопасен). Ступени выше (выход уже в ленте, точечная
настройка, аннотации `readOnlyHint` / `idempotentHint` → рестарт) — этап М4. Имена протокола носят только функции
`main.py`."""
from kernel.tools import RestoredBodyError
from modules.mcp_tools import state, texts


def tool_i_state(ctx, capture, tool_activity):
    return None


def tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


async def _abort(text):
    raise RestoredBodyError(text)


def tool_restore_body(ctx, tool_activity, i_state, p_states, load_params):
    avatar = state.MANAGER.avatar(tool_activity.tool_name) if state.MANAGER is not None else None
    server = avatar.plan.server if avatar is not None else '?'
    mcp_name = avatar.plan.mcp_name if avatar is not None else tool_activity.tool_name
    text = texts.text('aborted_by_restore', tool=mcp_name, server=server)

    async def aborted():
        return await _abort(text)
    return aborted
