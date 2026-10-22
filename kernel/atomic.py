# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Классы функций как код: декораторы атомарных операций, флаги З-10, гейт белого списка, дедлайн.

(арх 040 §2; навык `kernel` §4; навык `kernel-lock` §3–§4.) Постфикс в имени — обещание, декоратор —
его исполнение: `@atomic_operation("имя")` — захват `KernelLock` по Правилу 3 → флаг `in_atomic_operation`
и имя операции → кадр `ActionFrame` → тело → в `finally` всё обратно. `@long_atomic_operation("имя",
deadline)` — то же плюс дедлайн с точками проверки `check_deadline()`. Декоратор при импорте проверяет
постфикс имени — второй рубеж после линтера. Никакая атомарная функция не берёт замок руками.

Флаги и имена живут в `contextvars`: в asyncio-задачи копируются штатно, в потоки — только обёртками
слоя `sync/`. Гейт `assert_allowed_here(kind)` стоит на входе запрещённых из-под замка функций и бросает
диагностируемую ошибку с именем операции и обработчика — это код, не конвенция.
"""
#: MECHANISM: Идентичность и контекст
import contextvars
import functools

from kernel import system_acts
from kernel.action_context import ActionFrame, FRAME_ATOMIC_OPERATION, frame_scope
from kernel.acts import scope as acts_scope
from sync import context as sync_context

ATOMIC_MARKER = 'atomic'
LONG_ATOMIC_MARKER = 'long_atomic'
#: Чистая операция (ТЗ `TZ_kernel_tool_call_text`, решение архитектора 20.10): функция своих аргументов — замка не
#: берёт, флагов не ставит, к подсистемам ядра не ходит; поэтому зовётся отовсюду, в том числе из-под замка.
PURE_MARKER = 'pure'

#: Категории, стоящие за гейтом (навык `kernel-lock` §4): акты кроме атомарных, ожидания примитивов, рендер,
#: итеративный поиск по лентам, `_long_atomic`/`_async` из-под замка, фоновые задачи с ожиданием результата.
#: `atomic_act` — единственная разрешённая: ничего не ждёт, только спрашивает ОС из памяти.
GATE_ACT = 'act'
GATE_ATOMIC_ACT = 'atomic_act'
GATE_WAIT = 'wait'
GATE_RENDER = 'render'
GATE_ITERATIVE_SEARCH = 'iterative_search'
GATE_LONG_ATOMIC = 'long_atomic'
GATE_ASYNC = 'async'
GATE_TASK_WAIT = 'task_wait'
GATED_KINDS = frozenset((GATE_ACT, GATE_ATOMIC_ACT, GATE_WAIT, GATE_RENDER, GATE_ITERATIVE_SEARCH, GATE_LONG_ATOMIC,
                         GATE_ASYNC, GATE_TASK_WAIT))
_KIND_TEXT = {
    GATE_ACT: 'акт внешнего взаимодействия (не атомарный)', GATE_WAIT: 'ожидание примитива',
    GATE_RENDER: 'рендер текста', GATE_ITERATIVE_SEARCH: 'итеративный поиск по лентам',
    GATE_LONG_ATOMIC: 'операция класса _long_atomic', GATE_ASYNC: 'функция класса _async',
    GATE_TASK_WAIT: 'фоновая задача с ожиданием результата',
}

_in_atomic = contextvars.ContextVar('fmaos_in_atomic_operation', default=False)
_in_sync_handler = contextvars.ContextVar('fmaos_in_sync_handler', default=False)
_handler_name = contextvars.ContextVar('fmaos_sync_handler_name', default=None)
_operation_name = contextvars.ContextVar('fmaos_atomic_operation_name', default=None)
_deadline = contextvars.ContextVar('fmaos_long_atomic_deadline', default=None)
#: Имя акта, чьё тело исполняется сейчас (арх 041 §7: событий изнутри тела не существует — гейт эмита).
_act_body = contextvars.ContextVar('fmaos_act_body', default=None)
#: Механика ядра внутри конвейера акта или доставки его событий (замер сторожей, метка времени нагрузки):
#: акт, позванный отсюда, событий не рождает — иначе бесконечность по построению (акт времени рождает событие,
#: событию нужна метка времени актом времени, …).
_silent_acts = contextvars.ContextVar('fmaos_silent_acts', default=False)


class AtomicPostfixError(TypeError):
    """Имя функции и декоратор расходятся: обещание без исполнения или исполнение без обещания."""


class KernelGateError(RuntimeError):
    """Гейт белого списка З-10: запрещённое из-под замка / из синхронного обработчика."""


class OperationDeadlineError(RuntimeError):
    """Дедлайн `_long_atomic` истёк в точке проверки `check_deadline()`."""


def in_atomic_operation():
    return _in_atomic.get()


def in_sync_handler():
    return _in_sync_handler.get()


def current_operation_name():
    return _operation_name.get()


def current_handler_name():
    return _handler_name.get()


def in_act_body():
    """Имя акта, чьё тело исполняется в текущем контексте, или `None` (ставит только конвейер актов)."""
    return _act_body.get()


class _ActBodyScope:
    """`with act_body_scope(имя):` — метка «исполняется тело акта» на время вызова тела (парность в `finally`)."""

    __slots__ = ('_name', '_token')

    def __init__(self, name):
        self._name = name
        self._token = None

    def __enter__(self):
        self._token = _act_body.set(self._name)
        return self

    def __exit__(self, *exc):
        _act_body.reset(self._token)
        return False


def act_body_scope(act_name):
    return _ActBodyScope(act_name)


def in_silent_acts():
    return _silent_acts.get()


class _SilentActsScope:
    """`with silent_acts_scope():` — акты внутри событий не рождают (механика ядра в конвейере акта)."""

    __slots__ = ('_token',)

    def __enter__(self):
        self._token = _silent_acts.set(True)
        return self

    def __exit__(self, *exc):
        _silent_acts.reset(self._token)
        return False


def silent_acts_scope():
    return _SilentActsScope()


def assert_allowed_here(kind):
    """Гейт З-10: под `in_atomic_operation`/`in_sync_handler` категория `kind` запрещена — диагностируемая ошибка."""
    if kind not in GATED_KINDS:
        raise ValueError(f'категория гейта {kind!r} не существует; допустимые: {sorted(GATED_KINDS)}')
    if kind == 'atomic_act':
        return
    if not (_in_atomic.get() or _in_sync_handler.get()):
        return
    where = []
    if _in_sync_handler.get():
        where.append(f'синхронного обработчика «{_handler_name.get()}»')
    if _operation_name.get() is not None:
        where.append(f'операции «{_operation_name.get()}» под замком ядра')
    raise KernelGateError(
        f'{_KIND_TEXT[kind]} ({kind}) вызван(а) внутри {" и ".join(where)}: под замком ядра это запрещено (З-10); '
        f'перенеси работу в асинхронную задачу после операции')


class _SyncHandlerScope:
    """`with sync_handler_scope(имя):` — флаг `in_sync_handler` на время обработчика (ставит только ядро)."""

    __slots__ = ('_name', '_tokens')

    def __init__(self, name):
        self._name = name
        self._tokens = None

    def __enter__(self):
        self._tokens = (_in_sync_handler.set(True), _handler_name.set(self._name))
        return self

    def __exit__(self, *exc):
        flag, name = self._tokens
        _handler_name.reset(name)
        _in_sync_handler.reset(flag)
        return False


def sync_handler_scope(handler_name):
    return _SyncHandlerScope(handler_name)


def check_deadline():
    """Точка проверки дедлайна внутри тела `_long_atomic`: истёк — `OperationDeadlineError`."""
    deadline = _deadline.get()
    if deadline is None:
        raise RuntimeError('check_deadline() вне операции класса _long_atomic: дедлайна нет')
    if system_acts.monotonic() > deadline:
        raise OperationDeadlineError(
            f'дедлайн операции «{_operation_name.get()}» истёк ({deadline!r} по монотонным часам)')


def tighten_deadline(seconds):
    """Подтянуть дедлайн текущей долгой операции до `seconds` от этого момента, если он дальше (дедлайн параметром
    операции — загрузка снимка, ТЗ 1.15 §2.5): ослабить нельзя, потолок декоратора остаётся страховкой. Вне долгой
    операции — `RuntimeError`: подтягивать нечего."""
    if not isinstance(seconds, (int, float)) or seconds <= 0:
        raise ValueError(f'дедлайн — положительные секунды, получено {seconds!r}')
    current = _deadline.get()
    if current is None:
        raise RuntimeError('tighten_deadline вне долгой атомарной операции: дедлайна нет')
    _deadline.set(min(current, system_acts.monotonic() + seconds))


def detached_context():
    """Копия текущего контекста без флагов замка и обработчика — для задач, которые ставятся из-под замка.

    `copy_context()` внутри атомарной операции уносит в задачу `in_atomic_operation=True`: гейты в задаче
    считали бы, что она под замком, и запрещали бы ей акты. Кадры `ActionContext` (кто поставил задачу)
    сохраняются — это происхождение задачи; флаги — состояние потока-постановщика, задаче они не принадлежат.
    """
    context = contextvars.copy_context()
    context.run(_reset_lock_flags)
    return context


def _reset_lock_flags():
    acts_scope.reset_restriction()
    _in_atomic.set(False)
    _operation_name.set(None)
    _in_sync_handler.set(False)
    _handler_name.set(None)
    _deadline.set(None)
    sync_context.current_operation.set(None)


def _lock_of(owner):
    kernel = getattr(owner, '_kernel', None)
    return (kernel if kernel is not None else owner).lock


class _OperationScope:
    """Всё, что декоратор делает вокруг тела: флаг, имя, кадр, дедлайн — и всё обратно в `finally`."""

    __slots__ = ('_name', '_deadline', '_tokens', '_frame', '_acts')

    def __init__(self, name, deadline):
        self._name = name
        self._deadline = deadline
        self._tokens = None
        self._frame = frame_scope(ActionFrame(kind=FRAME_ATOMIC_OPERATION, entity=name))
        # Скоуп операции (приложение 06b к ТЗ 2.6 §2.1): к ограничению вызвавшего — акты жизнедеятельности
        # `KERNEL_VITAL_ACTS` (метки времени в лентах, `block.*`); остальное ядро зовёт по поручению вызвавшего.
        self._acts = acts_scope.operation_acts_scope()

    def __enter__(self):
        self._acts.__enter__()
        self._tokens = (
            _in_atomic.set(True),
            _operation_name.set(self._name),
            sync_context.current_operation.set(self._name),
            _deadline.set(self._own_deadline()),
        )
        self._frame.__enter__()
        return self

    def _own_deadline(self):
        """Момент истечения: у `_atomic` его нет; `_long_atomic` внутри `_long_atomic` живёт по меньшему из своего
        срока и остатка внешней (вложение не переживает внешнюю операцию)."""
        if self._deadline is None:
            return None
        own = system_acts.monotonic() + self._deadline
        outer = _deadline.get()
        return own if outer is None else min(own, outer)

    def __exit__(self, *exc):
        self._frame.__exit__(*exc)
        flag, name, sync_name, deadline = self._tokens
        _deadline.reset(deadline)
        sync_context.current_operation.reset(sync_name)
        _operation_name.reset(name)
        _in_atomic.reset(flag)
        self._acts.__exit__(*exc)
        return False


def _nested_in_long_operation():
    """Единственное разрешённое вложение `_long_atomic` (решение архитектора к отчёту 1.15ж, вопрос 2): ближайшая
    охватывающая операция — `_long_atomic` (у неё есть дедлайн; у `_atomic` внутри неё его нет), и не из синхронного
    обработчика. Из `_atomic` и из обработчика — по-прежнему гейт З-10."""
    return _in_atomic.get() and not _in_sync_handler.get() and _deadline.get() is not None


def _wrap(fn, name, marker, deadline):
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        if marker == LONG_ATOMIC_MARKER and not _nested_in_long_operation():
            assert_allowed_here(GATE_LONG_ATOMIC)
        lock = _lock_of(self)
        with lock.held(name, lock.default_sanity, None) as held:
            with _OperationScope(name, deadline):
                held.measure_start()
                try:
                    return fn(self, *args, **kwargs)
                except OperationDeadlineError:
                    lock.report_deadline_exceeded(name, deadline)
                    raise
                finally:
                    held.measure_end()

    wrapper.__fmaos_operation__ = marker
    wrapper.__fmaos_operation_name__ = name
    return wrapper


def atomic_operation(name):
    """`@atomic_operation("имя")` для `*_atomic`: захват замка, флаг, имя, кадр; тело — микросекунды.

    Режимов у декоратора нет (арх 040 §2): каждая `*_atomic` берёт замок; функций, наследующих контекст
    вызывающего, в ядре не существует.
    """
    if not isinstance(name, str) or not name:
        raise ValueError('имя атомарной операции — непустая строка')

    def decorator(fn):
        if not fn.__name__.endswith('_atomic') or fn.__name__.endswith('_long_atomic'):
            raise AtomicPostfixError(f'{fn.__qualname__}: @atomic_operation требует имя на _atomic (не _long_atomic)')
        return _wrap(fn, name, ATOMIC_MARKER, None)
    return decorator


def pure_operation(name):
    """`@pure_operation("имя")` для чистых утилит ядра с постфиксом `_atomic`: замок не берётся — функция только от
    своих аргументов (линтер `pure_operation_body` держит тело чистым). Имя — для диагностики и реестров."""
    if not isinstance(name, str) or not name:
        raise ValueError('имя чистой операции — непустая строка')

    def decorator(fn):
        if not fn.__name__.endswith('_atomic') or fn.__name__.endswith('_long_atomic'):
            raise AtomicPostfixError(f'{fn.__qualname__}: @pure_operation требует имя на _atomic (не _long_atomic)')
        fn.__fmaos_operation__ = PURE_MARKER
        fn.__fmaos_operation_name__ = name
        return fn
    return decorator


def long_atomic_operation(name, deadline):
    """`@long_atomic_operation("имя", deadline)` для `*_long_atomic`: то же плюс дедлайн и `check_deadline()`."""
    if not isinstance(name, str) or not name:
        raise ValueError('имя операции — непустая строка')
    if not isinstance(deadline, (int, float)) or deadline <= 0:
        raise ValueError(f'дедлайн — положительные секунды, получено {deadline!r}')

    def decorator(fn):
        if not fn.__name__.endswith('_long_atomic'):
            raise AtomicPostfixError(f'{fn.__qualname__}: @long_atomic_operation требует имя на _long_atomic')
        return _wrap(fn, name, LONG_ATOMIC_MARKER, float(deadline))
    return decorator
