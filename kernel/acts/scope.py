# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Скоуп разрешённых актов и антискоуп — механика менеджера актов (приложение к ТЗ 1.10 §5; арх 044 §3).

Одна `contextvars`-переменная «действующее ограничение»: `None` — ограничения нет; кортеж шаблонов — внутри
разрешены только акты с подходящим именем. `allowed_acts_scope(шаблоны)` ставит ограничение (вложенный скоуп
**заменяет** предыдущий — последний побеждает, пересечение перечней намеренно не считается);
`unrestricted_acts_scope()` — антискоуп: временно снимает ограничение (ядро открывает его там, где действует
само: системные акты, тело удалённой комнаты, синхронные обработчики событий). Выход из любого скоупа возвращает
то, что было. Проверка — на входе конвейера акта до события «перед» (`kernel/acts/act.py`). Переменная едет в
задачи копией контекста и в потоки обёртками слоя `sync/`; `detached_context()` ядра сбрасывает её, как флаги замка.

Операция ядра (`@atomic_operation`, `@long_atomic_operation`) открывает не антискоуп, а `operation_acts_scope()`
(ТЗ 2.6, приложение 06b §2.1): к ограничению вызвавшего добавляются акты жизнедеятельности `KERNEL_VITAL_ACTS` —
то, без чего операция над лентой, метой или блоком не работает физически; всё прочее ядро внутри операции зовёт по
поручению вызвавшего, и его ограничение действует. Ограничение вызвавшего операция запоминает отдельно (`_caller`):
дверь, которая передаёт работу долгоживущему потоку с актами (рассылка, запросы), проверяет по нему —
`caller_allows` / `check_door_acts` (§2.2) — до того, как хоть один байт лёг в очередь.
"""
#: MECHANISM: Идентичность и контекст
import contextvars

from kernel.lib import wildcards

#: Акты жизнедеятельности ядра (приложение 06b §2.1): разрешены внутри любой операции ядра при любом ограничении
#: вызвавшего — метки времени и id сущностей, случайность номеров волн, pid мира, локаль, диск под блоками чанков,
#: хранилище глобальных переменных (`global.var.*` — вердикт архитектора 19.10 к отчёту К-4: глобальные переменные —
#: сущность системы, которая содержит в себе внешний мир (в общую память пишет кто угодно), и флаг внешнего
#: взаимодействия тула к ним не относится). Расширение перечня — решение архитектора по каждой находке.
KERNEL_VITAL_ACTS = ('sys.time.*', 'sys.random.*', 'sys.pid', 'sys.locale', 'block.*', 'watch.*', 'global.var.*')

_restriction = contextvars.ContextVar('fmaos_allowed_acts', default=None)
#: Ограничение вызвавшего, запомненное внешней операцией ядра: `_NO_CALLER` — операции нет (ограничение — в
#: `_restriction`); иначе — кортеж шаблонов или `None` на момент входа в самую внешнюю операцию.
_NO_CALLER = object()
_caller = contextvars.ContextVar('fmaos_acts_caller', default=_NO_CALLER)


class _Scope:
    __slots__ = ('_value', '_token', '_caller_token')

    def __init__(self, value):
        self._value = value
        self._token = None
        self._caller_token = None

    def __enter__(self):
        self._token = _restriction.set(self._value)
        self._caller_token = _caller.set(_NO_CALLER)     # явный скоуп — новый вызывающий, прежняя операция не при чём
        return self

    def __exit__(self, *exc):
        _caller.reset(self._caller_token)
        _restriction.reset(self._token)
        return False


class _OperationActsScope:
    """Скоуп операции ядра: запомнить ограничение вызвавшего и дописать к нему акты жизнедеятельности; вложенная
    операция ничего не меняет — вызвавший у неё тот же, что у внешней."""

    __slots__ = ('_tokens',)

    def __init__(self):
        self._tokens = None

    def __enter__(self):
        if _caller.get() is _NO_CALLER:
            outer = _restriction.get()
            inside = None if outer is None else tuple(outer) + KERNEL_VITAL_ACTS
            self._tokens = (_caller.set(outer), _restriction.set(inside))
        return self

    def __exit__(self, *exc):
        if self._tokens is not None:
            caller_token, restriction_token = self._tokens
            _restriction.reset(restriction_token)
            _caller.reset(caller_token)
        return False


def allowed_acts_scope(patterns):
    """`with allowed_acts_scope(("fs.*", "sys.time"))`: внутри разрешены только такие акты; `()` — никаких."""
    return _Scope(wildcards.check_patterns(patterns))


def unrestricted_acts_scope():
    """`with unrestricted_acts_scope()`: ограничение снято на время блока."""
    return _Scope(None)


def operation_acts_scope():
    """`with operation_acts_scope()`: скоуп операции ядра — ограничение вызвавшего плюс `KERNEL_VITAL_ACTS`
    (открывает декоратор операции; руками в ядре не открывается)."""
    return _OperationActsScope()


def current_restriction():
    """Действующий кортеж шаблонов или `None`."""
    return _restriction.get()


def reset_restriction():
    """Сбросить ограничение в текущем контексте (для `detached_context()` ядра)."""
    _restriction.set(None)
    _caller.set(_NO_CALLER)


def is_allowed(act_name):
    restriction = _restriction.get()
    return restriction is None or wildcards.matches_any(restriction, act_name)


def caller_restriction():
    """Ограничение вызвавшего: внутри операции ядра — запомненное на входе в неё, иначе — действующее."""
    caller = _caller.get()
    return _restriction.get() if caller is _NO_CALLER else caller


def caller_allows(act_name):
    """Разрешён ли акт ограничением вызвавшего (без актов жизнедеятельности операции) — проверка на двери."""
    restriction = caller_restriction()
    return restriction is None or wildcards.matches_any(restriction, act_name)


def check_door_acts(act_names, what):
    """Дверь, ведущая в чужой поток с актами `act_names` (приложение 06b §2.2): каждый акт должен быть разрешён
    ограничением вызвавшего, иначе — тот же отказ, что у акта, до того как работа легла в очередь."""
    restriction = caller_restriction()
    if restriction is None:
        return
    for name in act_names:
        if not wildcards.matches_any(restriction, name):
            # Ленивые импорты: модуль импортируется из `system_acts` в самом низу ядра — ошибки актов тянут события,
            # контекст действия тянет идентификаторы, те — `system_acts`.
            from kernel.action_context import current_identity
            from kernel.acts.errors import ActNotAllowedError
            raise ActNotAllowedError(
                f'{what}: акт «{name}» запрещён в текущем контексте (вызывающий «{current_identity()}»): разрешены '
                f'только {list(restriction)!r} — тул без флага внешнего взаимодействия не пишет в каналы миров')
