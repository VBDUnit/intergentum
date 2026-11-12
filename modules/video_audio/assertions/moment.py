# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждение над аргументом-временем тулов модуля: `video_audio.time_in_range(min, max)` — строка — время
(секунды числом или `чч:мм:сс.доли`) от `min` до `max` секунд включительно.

Разбор — `modules/video_audio/moment.py`, тот же, что у тела тула: право пускает ровно то, что примет тело. Пустая
строка — не время (у необязательного аргумента пустоту разрешает своя ветка дерева права). Синхронное: разбор строки —
микросекунды при любом входе (длина аргумента и так ограничена ядром)."""
from kernel.rules import AssertionParameter
from kernel.rules.kit import fail
from modules.video_audio import moment
from modules.video_audio.assertions.common import prose

P = AssertionParameter


def _shown(value):
    return f'{value:g}' if isinstance(value, float) else str(value)


def time_in_range(argument, ctx=None, *, min, max):
    if not isinstance(argument, str):
        return fail(ctx, f'аргумент не строка: {type(argument).__name__}',
                    f'the argument is not a string: {type(argument).__name__}')
    try:
        found = moment.parse_seconds(argument)
    except moment.MomentError as error:
        return fail(ctx, f'не время (секунды или чч:мм:сс.доли): {argument!r}', str(error))
    if found is None:
        return fail(ctx, 'пустая строка — не время', 'an empty string is not a time')
    if not min <= found <= max:
        return fail(ctx, f'время {_shown(found)} с вне пределов {_shown(min)}…{_shown(max)} с',
                    f'the time {_shown(found)} s is outside {_shown(min)}…{_shown(max)} s')
    return True


def assertions():
    return [dict(name='video_audio.time_in_range', body=time_in_range,
                 schema=(P('min', 'number'), P('max', 'number')), sync_allowed=True,
                 description='строка — время (секунды числом или чч:мм:сс.доли) от min до max секунд включительно; '
                             'разбор — тот же, что у тел тулов модуля',
                 prose=prose('время (секунды или чч:мм:сс) от {min} до {max} с',
                             'a time (seconds or hh:mm:ss) from {min} to {max} s'))]
