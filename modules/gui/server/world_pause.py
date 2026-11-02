# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пауза мира из окна (арх gui §8б и «Перемотка»: `world_pause` / `world_resume` — прямые ядерные; модуль —
операторский слой, команды-функции работают и на паузе — пауза/резюме и есть инструменты паузы).

Окно узнаёт о паузе из кадров: флаг паузы — глобальная переменная ядра `kernel_pause` (едет в кадре, как все
глобальные). Пока окно показывает живой мир и модуль не дал своей надписи в полосу, окно само показывает «Мир
приостановлен» и кнопку «Возобновить работу» (`frontend/src/app/world-pause.js`, решение владельца 02.11).

    world_pause  {} → {paused: true}
    world_resume {} → {paused: false}

Обе идемпотентны: повтор — то же состояние, без отказа."""
from modules.gui.server.commands import FUNCTION


class WorldPauseIntents:
    def __init__(self, ctx):
        self._ctx = ctx

    def register(self, commands):
        commands.add('world_pause', FUNCTION, self.pause)
        commands.add('world_resume', FUNCTION, self.resume)

    async def pause(self, args, command):
        self._ctx.kernel_pause_world_atomic()
        return {'paused': self._ctx.kernel_is_world_paused_atomic()}

    async def resume(self, args, command):
        self._ctx.kernel_resume_world_atomic()
        return {'paused': self._ctx.kernel_is_world_paused_atomic()}
