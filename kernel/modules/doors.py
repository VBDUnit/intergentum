# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Двери контекста модуля — семейство декораторов для методов `ModuleContext` (вердикт архитектора к отчёту 1.13,
вопрос 1): контекст — самый ходовой узел системы, и его двери проверяются отдельно от операций ядра.

Четыре двери по классам постфиксов: `@atomic_door`, `@long_atomic_door`, `@non_atomic_door`, `@async_door`. Дверь:
(1) при объявлении — постфикс имени метода совпадает с классом двери (иначе класс контекста не создаётся);
(2) при вызове — контекст жив, кадр `module_function` с именем модуля (подстановка идентичности), класс двери
записан в контекст на время вызова; (3) всё, что метод зовёт через `self._invoke(...)`, обязано носить тот же
класс: `_atomic`-дверь зовёт только `_atomic`-функции ядра, `_async` — только `_async`, и так далее; вызов мимо
двери (`_invoke` без открытой двери) — тоже ошибка. Проверка класса контекста целиком — `check_context_doors`:
каждый публичный `kernel_*`-метод несёт дверь своего класса. Линтер держит то же статически
(`context_door_match`). Реальный замок берёт операция ядра, в которую дверь ведёт, — дверь замка не берёт.
"""
import contextvars
import functools
import inspect

from kernel.action_context import ActionFrame, FRAME_MODULE_FUNCTION, frame_scope
from kernel.atomic import ATOMIC_MARKER, LONG_ATOMIC_MARKER
from kernel.lib.names import KERNEL_PREFIX

DOOR_ATOMIC = ATOMIC_MARKER
DOOR_LONG_ATOMIC = LONG_ATOMIC_MARKER
DOOR_NON_ATOMIC = 'non_atomic'
DOOR_ASYNC = 'async'
DOOR_CLASSES = (DOOR_ATOMIC, DOOR_LONG_ATOMIC, DOOR_NON_ATOMIC, DOOR_ASYNC)
#: Порядок разбора постфиксов: `_non_atomic` и `_long_atomic` раньше `_atomic` (они им оканчиваются).
_POSTFIXES = (('_non_atomic', DOOR_NON_ATOMIC), ('_long_atomic', DOOR_LONG_ATOMIC), ('_atomic', DOOR_ATOMIC),
              ('_async', DOOR_ASYNC))
DOOR_MARKER = '__context_door__'

_current_door = contextvars.ContextVar('modules_context_door', default=None)


class ContextDoorError(TypeError):
    """Дверь контекста не по классу: постфикс метода, класс вызываемой функции или вызов мимо двери."""


def door_class_of(name):
    """Класс двери по постфиксу имени (`None` — постфикса нет)."""
    for postfix, door in _POSTFIXES:
        if name.endswith(postfix):
            return door
    return None


def current_door():
    return _current_door.get()


def _enter(context, door):
    """Открыть дверь: контекст жив → кадр → класс двери в контексте. Вернуть (кадр, жетон)."""
    context._check_alive()
    frame = frame_scope(ActionFrame(kind=FRAME_MODULE_FUNCTION, module=context.module_name))
    frame.__enter__()
    return frame, _current_door.set(door)


def _exit(frame, token, exc):
    _current_door.reset(token)
    frame.__exit__(*exc)


def _door(door):
    def decorator(method):
        name = method.__name__
        if door_class_of(name) != door:
            raise ContextDoorError(f'{method.__qualname__}: дверь класса «{door}», а постфикс имени — '
                                   f'«{door_class_of(name)}»')
        is_coroutine = inspect.iscoroutinefunction(method)
        if is_coroutine != (door == DOOR_ASYNC):
            raise ContextDoorError(f'{method.__qualname__}: {"async def" if is_coroutine else "def"} у двери класса «{door}»')
        if is_coroutine:
            @functools.wraps(method)
            async def wrapper(self, *args, **kwargs):
                frame, token = _enter(self, door)
                try:
                    return await method(self, *args, **kwargs)
                finally:
                    _exit(frame, token, (None, None, None))
        else:
            @functools.wraps(method)
            def wrapper(self, *args, **kwargs):
                frame, token = _enter(self, door)
                try:
                    return method(self, *args, **kwargs)
                finally:
                    _exit(frame, token, (None, None, None))
        setattr(wrapper, DOOR_MARKER, door)
        return wrapper
    return decorator


atomic_door = _door(DOOR_ATOMIC)
long_atomic_door = _door(DOOR_LONG_ATOMIC)
non_atomic_door = _door(DOOR_NON_ATOMIC)
async_door = _door(DOOR_ASYNC)


def check_target(fn):
    """Проверка цели вызова из-за двери: класс функции ядра равен классу открытой двери; двери нет — ошибка."""
    door = _current_door.get()
    name = getattr(fn, '__name__', None) or type(fn).__name__
    if door is None:
        raise ContextDoorError(f'вызов «{name}» мимо двери контекста: метод контекста без декоратора двери')
    target = door_class_of(name)
    if target != door:
        raise ContextDoorError(f'дверь класса «{door}» зовёт «{name}» класса «{target}»: класс двери и класс '
                               f'вызываемой функции ядра обязаны совпадать')
    return fn


def check_context_doors(cls):
    """Второй рубеж после линтера: каждый публичный `kernel_*`-метод класса контекста несёт дверь своего класса."""
    for name, member in vars(cls).items():
        if not name.startswith(KERNEL_PREFIX) or not callable(member):
            continue
        door = getattr(member, DOOR_MARKER, None)
        if door is None:
            raise ContextDoorError(f'{cls.__name__}.{name}: метод контекста без двери (@{door_class_of(name) or "?"}_door)')
        if door != door_class_of(name):
            raise ContextDoorError(f'{cls.__name__}.{name}: дверь «{door}» не по постфиксу имени')
    return cls
