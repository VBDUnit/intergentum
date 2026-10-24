# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пульты — объекты обратного вызова между модулями (арх 060 «Пульты»; ТЗ `TZ_kernel_remote_controls`, решения
архитектора 23.10). Модуль создаёт пульт и отдаёт его аргументом публичной функции другого модуля; тот жмёт его методы
во время вызова — например, «напечатай вызов тула в мою ленту». Пульт живёт ровно один вызов: ядро гасит его само,
когда вызов вернулся, упал или отменён (`KernelModuleManager`); принять его можно только от создателя; один пульт —
один вызов; пульт — не данные (граница 078 его не знает).

Декоратор проверяет форму класса при объявлении (П6: публичный метод — с постфиксом класса, `_async` ⇔ `async def`;
П5: без сериализации) и оборачивает публичные методы проверкой «жив». Создатель — модуль, чей это класс."""
import functools
import inspect

from kernel.action_context import current_module
from kernel.modules.errors import RemoteControlDeadError, RemoteControlShapeError, RemoteControlTransferError

POSTFIXES = ('_atomic', '_non_atomic', '_async')
SERIALIZATION = ('__reduce__', '__reduce_ex__', '__getstate__', '__setstate__')
_CANON = 'арх 060 «Пульты»'
_STATE = '_remote_control_state'


class _State:
    __slots__ = ('creator', 'given_to', 'dead')

    def __init__(self, creator):
        self.creator = creator
        self.given_to = None                        # «модуль.функция», в чей вызов отдан
        self.dead = False


def _shape_error(cls, text):
    return RemoteControlShapeError(f'пульт {cls.__module__}.{cls.__qualname__}: {text} ({_CANON})')


def _check_method(cls, name, function):
    postfix = next((item for item in POSTFIXES if name.endswith(item)), None)
    if postfix is None:
        raise _shape_error(cls, f'публичный метод {name} без постфикса класса ({", ".join(POSTFIXES)}): по имени '
                                f'получатель знает, можно ли звать его из-под замка и надо ли ждать')
    if (postfix == '_async') != inspect.iscoroutinefunction(function):
        raise _shape_error(cls, f'метод {name}: постфикс _async — ровно у async def')


def _state(remote):
    try:
        return object.__getattribute__(remote, _STATE)
    except AttributeError:
        return None


def _alive(remote, name):
    state = _state(remote)
    if state is not None and state.dead:
        raise RemoteControlDeadError(f'пульт {type(remote).__qualname__} модуля «{state.creator}» погашен: вызов '
                                     f'{state.given_to}, в который его отдали, уже кончился — метод {name} не '
                                     f'нажать ({_CANON}, П2: пульт живёт один вызов, хранить его бессмысленно)')


def _wrap(name, function):
    if inspect.iscoroutinefunction(function):
        @functools.wraps(function)
        async def method(self, *args, **kwargs):
            _alive(self, name)
            return await function(self, *args, **kwargs)
    else:
        @functools.wraps(function)
        def method(self, *args, **kwargs):
            _alive(self, name)
            return function(self, *args, **kwargs)
    return method


def _owner_of(cls):
    """Модуль-создатель пульта — тот, чей это класс (`modules.<имя>.…`): пульт его кода, созданный посреди чужого
    вызова, — всё равно его. Класс вне модулей (оснастка) — `None`: создатель — модуль кадра в момент создания."""
    parts = cls.__module__.split('.')
    return parts[1] if len(parts) > 2 and parts[0] == 'modules' else None


def remote_control(cls):
    """Декоратор класса-пульта: проверить форму, обернуть публичные методы, помечать создателя при создании."""
    if not isinstance(cls, type):
        raise RemoteControlShapeError(f'@remote_control — декоратор класса ({_CANON})')
    for name in SERIALIZATION:
        if name in vars(cls):
            raise _shape_error(cls, f'{name}: пульт не сериализуется (П5) — он не данные')
    for name, member in list(vars(cls).items()):
        if name.startswith('_') or not inspect.isfunction(member):
            continue
        _check_method(cls, name, member)
        setattr(cls, name, _wrap(name, member))
    original_init = cls.__init__
    owner = _owner_of(cls)

    @functools.wraps(original_init)
    def __init__(self, *args, **kwargs):
        object.__setattr__(self, _STATE, _State(owner or current_module()))
        original_init(self, *args, **kwargs)
    cls.__init__ = __init__
    cls.__remote_control__ = True
    return cls


class RemoteControl:
    """Аннотация параметра, в который приходит пульт: `def f(action: RemoteControl)`. Класс самого пульта живёт у
    модуля-создателя (импорт чужого модуля запрещён), а получатель помечает параметр этим именем — линтер
    `remote_control_kept` следит, чтобы пульт не пережил вызов."""


def is_remote_control(value):
    return getattr(type(value), '__remote_control__', False) is True


def give(remote, caller, callee):
    """Отдать пульт в вызов `callee` («модуль.функция»): только создателем (П3) и только раз (П4)."""
    state = _state(remote)
    if state is None:
        raise RemoteControlTransferError(f'пульт {type(remote).__qualname__} создан мимо декоратора ({_CANON})')
    if state.creator != caller:
        raise RemoteControlTransferError(f'пульт {type(remote).__qualname__} модуля «{state.creator}» отдаёт модуль '
                                         f'«{caller}» в вызов {callee}: принять пульт можно только от его создателя '
                                         f'({_CANON}, П3)')
    if state.given_to is not None or state.dead:
        raise RemoteControlTransferError(f'пульт {type(remote).__qualname__} модуля «{state.creator}» уже отдан в '
                                         f'вызов {state.given_to}: один пульт — один вызов ({_CANON}, П4)')
    state.given_to = callee


def kill(remote):
    """Погасить отданный пульт: вызов кончился (П2)."""
    state = _state(remote)
    if state is not None:
        state.dead = True
