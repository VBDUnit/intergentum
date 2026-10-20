# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обработчик «снимок загружен» (асинхронный): снимок мог приехать с другой машины, где другой набор оболочек —
пересобрать сведения о среде (арх §4 «Как модуль узнаёт, что машина сменилась»).

Канон велит подписаться на событие смены среды (`snapshot_environment_changed_non_atomic`) — его в ядре нет (вопрос
В4 в отчёте захода). Берётся штатное `snapshot_loaded_atomic` в асинхронной форме: событие под замком, но асинхронный
обработчик исполняется задачей уже вне замка, поэтому дисковые акты определения среды в нём законны (в
`restore_state`, который под замком, они были бы запрещены). Пересборка идёт всегда — событие редкое; если на новой
машине оболочек не нашлось, прежние сведения оставляем (тул уже зарегистрирован, горячего снятия в системе нет)."""
from modules.shell_commands import environment, state


async def on_snapshot_loaded(payload):
    found = environment.discover(state.CTX, state.SETTINGS)
    if found is not None:
        state.ENVIRONMENT = found
