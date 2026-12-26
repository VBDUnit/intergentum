# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модель менеджера событий (арх 050 §2): `EventKind`, `Subscription`, `EventPayload`, `HandlerResult`, `EmitResult`.

Скоуп типа — под замком / вне; постфикс имени несёт скоуп так же, как имя функции ядра несёт класс.
Форма — свойство ПОДПИСКИ, не события. Возврат синхронного обработчика — единый `HandlerResult`: пусто /
стоп / вето(причина) / подмена(поля); три семантики не смешиваются, но могут сочетаться в одном объекте.
"""
import dataclasses
import datetime
from kernel.notifications import SEVERITY_WARNING

#: Скоуп эмита (арх 050 §2): под `KernelLock` — из атомарной операции; вне — из неатомарного источника.
SCOPE_UNDER_LOCK = 'under_lock'
SCOPE_OUTSIDE_LOCK = 'outside_lock'
SCOPES = (SCOPE_UNDER_LOCK, SCOPE_OUTSIDE_LOCK)
#: Постфиксы имён по скоупу — те же, что у функций ядра (линтер `event_scope_match`).
UNDER_LOCK_POSTFIXES = ('_atomic', '_long_atomic')
OUTSIDE_LOCK_POSTFIXES = ('_non_atomic', '_async')

#: Формы подписки (`SubscriptionForm`, арх 050 §2).
FORM_SYNC = 'sync'
FORM_ASYNC_TASK = 'async_task'
FORMS = (FORM_SYNC, FORM_ASYNC_TASK)


def scope_of_name(name):
    """Скоуп по постфиксу имени или `None`, если постфикса нет.

    Сначала «вне замка»: `_non_atomic` оканчивается на `_atomic`, и обратный порядок проверок отдал бы ему
    скоуп «под замком» (та же ловушка, что у `postfix_of` линтера)."""
    if name.endswith(OUTSIDE_LOCK_POSTFIXES):
        return SCOPE_OUTSIDE_LOCK
    if name.endswith(UNDER_LOCK_POSTFIXES):
        return SCOPE_UNDER_LOCK
    return None


@dataclasses.dataclass(frozen=True, slots=True)
class EventKind:
    """Дескриптор типа события: casefold-имя, описание, владелец (подсистема ядра или модуль), скоуп."""

    name: str
    description: str
    owner: str
    scope: str


@dataclasses.dataclass(frozen=True, slots=True)
class Subscription:
    """Подписка: идентификатор, событие, форма, приоритет, обработчик, владелец, критичность владельца, `emits`."""

    id: str
    event: str
    form: str
    priority: int
    handler: object
    owner: str
    critical: bool
    emits: tuple
    order: int          # порядковый номер выдачи — детерминированный тай-брейк внутри одного владельца


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class EventPayload:
    """Базовая нагрузка: имя события, идентичность инициатора (из контекста), время — ставит менеджер.

    Наследники объявляют подменяемые поля классовым атрибутом `SUBSTITUTABLE` (множество имён); остальные
    поля для обработчиков неизменяемы. `substituted_by` — цепочка владельцев, подменявших поля.
    """

    event: str | None = None
    initiator: str | None = None
    time: datetime.datetime | None = None      # с поясом, из `system_acts.local_datetime()`
    substituted_by: tuple = ()

    SUBSTITUTABLE = frozenset()

    def for_handler(self):
        """Нагрузки с изменяемыми значениями переопределяют выдачу обработчику."""
        return self


class HandlerResult:
    """Возврат синхронного обработчика: стоп / вето(причина) / подмена(поля) — по отдельности или вместе."""

    __slots__ = ('stopped', 'veto_reason', 'substitutions')

    def __init__(self, *, stopped=False, veto_reason=None, substitutions=None):
        if veto_reason is not None and (not isinstance(veto_reason, str) or not veto_reason):
            raise ValueError('причина вето — непустая строка: вызвавший обязан узнать, почему отказано')
        if substitutions is not None and not substitutions:
            raise ValueError('подмена без полей бессмысленна: назови хотя бы одно подменяемое поле')
        self.stopped = bool(stopped)
        self.veto_reason = veto_reason
        self.substitutions = dict(substitutions) if substitutions else None

    @classmethod
    def stop(cls):
        """Остановить распространение (критический владелец — всем, некритический — только некритическим)."""
        return cls(stopped=True)

    @classmethod
    def veto(cls, reason):
        """Вето с причиной (только события «перед …»); перебор продолжается, операция обязана отказать."""
        if not isinstance(reason, str) or not reason:
            raise ValueError('причина вето — непустая строка: вызвавший обязан узнать, почему отказано')
        return cls(veto_reason=reason)

    @classmethod
    def substitute(cls, **fields):
        """Подмена объявленных подменяемых полей нагрузки; следующий обработчик видит подменённое."""
        return cls(substitutions=fields)

    def with_stop(self):
        return HandlerResult(stopped=True, veto_reason=self.veto_reason, substitutions=self.substitutions)

    def with_veto(self, reason):
        return HandlerResult(stopped=self.stopped, veto_reason=reason, substitutions=self.substitutions)

    def with_substitution(self, **fields):
        merged = dict(self.substitutions or {})
        merged.update(fields)
        return HandlerResult(stopped=self.stopped, veto_reason=self.veto_reason, substitutions=merged)

    def __repr__(self):
        return f'HandlerResult(stopped={self.stopped}, veto_reason={self.veto_reason!r}, substitutions={self.substitutions!r})'


@dataclasses.dataclass(frozen=True, slots=True)
class EmitResult:
    """Итог эмита для эмитирующей операции: нагрузка после подмен, вето, стоп, доставка, задачи."""

    payload: object
    delivered: tuple = ()        # владельцы синхронных обработчиков, которым событие доставлено, по порядку
    vetoes: tuple = ()           # ((владелец, причина), …) — перебор не останавливается
    stopped_by: str | None = None
    substitutions: tuple = ()    # ((владелец, (поля, …)), …)
    echoes: tuple = ()           # владельцы, которым событие не доставлено по анти-эхо
    tasks: tuple = ()            # ручки задач асинхронных обработчиков (`sync.tasks.TaskHandle`)

    @property
    def vetoed(self):
        return bool(self.vetoes)

    @property
    def event(self):
        return self.payload.event if self.payload is not None else '?'

    def raise_if_vetoed(self, error_class=None, what=None):
        """Контракт отказа для событий «перед» (арх 050 §4): вето → диагностируемая ошибка вызвавшему с причинами.
        `error_class` — ошибка операции (регистрации, удаления…) с текстом «`what` отвергнута вето: кто: почему»;
        без него — `EventVetoedError` события."""
        if not self.vetoes:
            return
        from kernel.events.errors import EventVetoedError, vetoes_text
        if error_class is None:
            raise EventVetoedError(self.event, self.vetoes)
        raise error_class(f'{what or self.event} отвергнута вето: {vetoes_text(self.vetoes)}')

    def warn_if_vetoed(self, notify, code, why=None):
        """Вето там, где ему нечего отменять (события «после» и несущие механики): одно предупреждение `code`
        через `notify(уровень, код, текст)`, без исключения (второе ревью, R-03)."""
        if self.vetoes:
            from kernel.events.errors import vetoes_text
            reason = why or 'событие «после», откатывать нечего'
            notify(SEVERITY_WARNING, code, f'вето на событие «{self.event}» не предусмотрено ({reason}): '
                                    f'{vetoes_text(self.vetoes)}')


#: Результат эмита без подписчиков — один на процесс: ноль аллокаций на самом горячем пути (арх 050 §4).
EMPTY_RESULT = EmitResult(payload=None)
