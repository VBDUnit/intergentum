# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Контекст действия — стек кадров `ActionFrame` в `contextvars` (арх 040 §2.1; навык `kernel-lock` §5).

«Стек смысла»: кто сейчас действует и кто его запустил. Кадры тощие и неизменяемые; пушит и попит ТОЛЬКО
ядро в точках входа в чужой код, всегда через `frame_scope` (`try/finally`). В asyncio-задачи стек
копируется штатно (`contextvars`), в потоки — только обёртками слоя `sync/` (`copy_context`); голый поток
стартует с пустым стеком — и это правильно: гейты видят «чистые» флаги.

Стек хранится кортежем (неизменяемым): пуш — новый кортеж в переменную, поп — `reset(token)`; ни один
кадр не мутируется, снимок — сам кортеж.
"""
import contextvars
import dataclasses

#: Виды кадров (арх 040 §2.1): функция модуля / тело тула / синхронный обработчик / акт / публичная функция
#: / эффектор / атомарная операция ядра / асинхронный обработчик события (кадр задачи обработчика: по нему
#: анти-эхо менеджера событий закрывает асинхронный случай — арх 041 §7; в списке 040 §2.1 его нет,
#: CANON-QUESTION в отчёте 1.4).
FRAME_KINDS = frozenset(('module_function', 'tool_body', 'sync_handler', 'act', 'public_function', 'effector',
                         'atomic_operation', 'async_handler'))

_stack = contextvars.ContextVar('fmaos_action_context', default=())


@dataclasses.dataclass(frozen=True, slots=True)
class ActionFrame:
    """Кадр контекста действия: вид + идентичность (имена и id, никаких снимков лент)."""

    kind: str
    module: str | None = None
    activity: str | None = None
    room: str | None = None
    entity: str | None = None

    def __post_init__(self):
        if self.kind not in FRAME_KINDS:
            raise ValueError(f'вид кадра {self.kind!r} не существует; допустимые: {sorted(FRAME_KINDS)}')


class _FrameScope:
    """`with frame_scope(frame):` — пуш на входе, поп в `finally` (парность гарантирована)."""

    __slots__ = ('_frame', '_token')

    def __init__(self, frame):
        if not isinstance(frame, ActionFrame):
            raise TypeError(f'кадр контекста — ActionFrame, получено {type(frame).__name__}')
        self._frame = frame
        self._token = None

    def __enter__(self):
        self._token = _stack.set(_stack.get() + (self._frame,))
        return self._frame

    def __exit__(self, *exc):
        _stack.reset(self._token)
        return False


def frame_scope(frame):
    return _FrameScope(frame)


def action_context_snapshot():
    """Снимок-кортеж кадров текущего контекста (внутреннее чтение; модулям — `kernel_get_action_context_atomic`)."""
    return _stack.get()


def current_frame():
    stack = _stack.get()
    return stack[-1] if stack else None


def current_module():
    """Каноническое имя модуля с вершины стека или `None` (источник оповещений, авторство)."""
    for frame in reversed(_stack.get()):
        if frame.module is not None:
            return frame.module
    return None
