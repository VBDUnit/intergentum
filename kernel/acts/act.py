# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`ExternalAct` / `WrappedExternalAct` — паспорт, тело и конвейер исполнения (арх 041 §2, §2.1; навык §4).

Девять шагов `run`/`run_async`, строго по порядку, каждый — отдельная функция: 1 жив ли акт → 2 идентичность
и кадр «акт» → 3 гейт З-10 → 4 граница входа → 5 событие «перед» (вето, подмена) → 6 обёртка/тело с
карантином и `external_touched` → 7 граница выхода → 8 событие «после» (вето, подмена) → 9 возврат со
сведениями. Голый акт — обёрнутый с тождественной обёрткой; атомарный — тот же конвейер плюс сторож
честности.

Затенение (концепт 041 «Затенение актов»: как override виртуального метода) ставит поверх акта ядра слой модуля и
меняет владельца; паспорт — от оригинала. Оригинал — акт ядра ЦЕЛИКОМ: его обёртка (если есть) и тело, как при
незатенённом вызове тем же вызывающим (как `base.Method()` — с тем же `this`). Звать его можно из обёртки и из тела
затеняющего — 0 или 1 раз на вызов в сумме. Вызов оригинала — внутренность акта: вторых событий, проверок скоупа и
блокировки нет; флаг «внешний мир затронут» оригинала переходит наружу; исключение, вылетевшее из оригинала, судится
по владельцу оригинала, а не затенителя.
"""
import asyncio
import inspect

from kernel.action_context import (ActionFrame, FRAME_ACT, FRAME_TOOL_BODY, KERNEL_IDENTITY,
                                   action_context_snapshot, current_identity, frame_scope)
from kernel.acts import scope as acts_scope
from kernel.acts.errors import (ActBlockedError, ActNotAllowedError, ActNotRegisteredError, ActProtocolError,
                                ActRefusedError)
from kernel.acts.model import (ASYNC, KIND_ATOMIC, KIND_WRAPPED, PRIVATE, PUBLIC, SECRET_MASK, SYNC, ActOutcome)
from kernel.errors.boundary import report_boundary
from kernel.errors.kinds import ErrorKind
from kernel.atomic import GATE_ACT, KernelGateError, act_body_scope, assert_allowed_here, in_atomic_operation
from kernel.notifications import SEVERITY_WARNING
from sync.collections_rw import ReadWriteDict

#: Типы результата, для которых граница выхода — одна проверка типа: числа и `None` не клонируются (граница §4).
_TRIVIAL_RESULTS = frozenset((int, float, bool, type(None)))

#: Имена параметров, которые конвейер подставляет телу по объявлению в сигнатуре (не глобальной переменной).
QUARANTINE_PARAMETER = 'quarantine'
ORIGINAL_PARAMETER = 'original'
#: Метка на исключении, вылетевшем из оригинала затенённого акта: оно уже рассужено по владельцу оригинала (честный
#: отказ ядра или доклад поломки ядра), и граница затеняющего его повторно не судит.
_JUDGED_BY_ORIGINAL = '_fmaos_judged_by_original'


def wants_parameter(fn, name):
    """Есть ли у функции параметр `name` (позиционный или только-ключевой) — по объекту кода, без `inspect`."""
    code = fn.__code__
    return name in code.co_varnames[:code.co_argcount + code.co_kwonlyargcount]


def accepts_keyword(fn, name):
    """Принимает ли вызываемое ключевой параметр `name` — для обёрток (бывают `functools.partial`, у них нет
    `__code__`); зовётся один раз при затенении, не на горячем пути."""
    try:
        parameters = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    parameter = parameters.get(name)
    return parameter is not None and parameter.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD,
                                                        inspect.Parameter.KEYWORD_ONLY)



def _kernel_defined(error):
    """Класс исключения объявлен в ядре или слое примитивов — это их диагностируемый отказ (хранилище глобальных
    полно, талон неизвестен…), а не поломка: так их пишут нарочно."""
    return type(error).__module__.split('.', 1)[0] in ('kernel', 'sync')

class _Shadow:
    """Слой затенения: чьи обёртка и тело стоят поверх оригинала и что им подставлять."""

    __slots__ = ('owner', 'body', 'wrapper', 'kind', 'wants_original', 'wrapper_wants_original', 'wants_quarantine')

    def __init__(self, owner, body, wrapper, kind):
        self.owner = owner
        self.body = body
        self.wrapper = wrapper
        self.kind = kind
        self.wants_original = wants_parameter(body, ORIGINAL_PARAMETER)
        self.wrapper_wants_original = wrapper is not None and accepts_keyword(wrapper, ORIGINAL_PARAMETER)
        self.wants_quarantine = wants_parameter(body, QUARANTINE_PARAMETER)


class ExternalAct:
    """Акт внешнего взаимодействия: неизменяемый паспорт + тело (наружу не отдаётся) + методы исполнения."""

    __slots__ = ('name', 'categories', 'arguments', 'sync', 'description', 'visibility', '_kind', '_owner',
                 '_manager', '_alive', '_body', '_wrapper', '_body_wants_quarantine', '_secret_positions',
                 '_shadow', '_measured', '_frames', '_simple', '_blocks', '_block_count')

    def __init__(self, manager, name, body, categories, arguments, sync, description, kind, visibility, owner,
                 wrapper=None):
        self.name = name
        self.categories = categories
        self.arguments = arguments
        self.sync = sync
        self.description = description
        self.visibility = visibility
        self._kind = kind
        self._owner = owner
        self._manager = manager
        self._alive = True
        self._body = body
        self._wrapper = wrapper
        self._body_wants_quarantine = wants_parameter(body, QUARANTINE_PARAMETER)
        self._secret_positions = tuple(i for i, argument in enumerate(arguments) if argument.secret)
        self._shadow = None
        self._measured = True
        #: Кадры «акт» по вызывающему — кадр неизменяем, создаётся раз на пару (акт, вызывающий).
        self._frames = {}
        #: Быстрый путь тела: без обёртки, без затенения, без карантина — тело зовётся как есть.
        self._simple = wrapper is None and not self._body_wants_quarantine
        #: Блокировка (ТЗ блокировки актов): держатели «модуль → кортеж жетонов» — словарь слоя, создаётся при первой
        #: блокировке; `_block_count` — зеркало числа жетонов, меняется только под замком ядра (атомарные двери
        #: менеджера), горячий путь читает одно целое поле и при нуле дальше не смотрит.
        self._blocks = None
        self._block_count = 0

    # --- паспорт ---

    @property
    def kind(self):
        return self._shadow.kind if self._shadow is not None else self._kind

    @property
    def owner(self):
        return self._shadow.owner if self._shadow is not None else self._owner

    @property
    def is_kernel_act(self):
        return self.owner == KERNEL_IDENTITY

    @property
    def is_shadowed(self):
        return self._shadow is not None

    @property
    def is_alive(self):
        return self._alive

    @property
    def is_blocked(self):
        return self._block_count > 0

    def visible_to(self, identity):
        return self.visibility == PUBLIC or self.owner == identity

    def describe_call(self, args):
        """Аргументы для записи в кадр/трассу и нагрузку событий: секретные позиции — заглушка без длины."""
        if not self._secret_positions:
            return tuple(args)
        secret = self._secret_positions
        return tuple(SECRET_MASK if i in secret else value for i, value in enumerate(args))

    def restore_secrets(self, substituted, original):
        """Подменённые аргументы с возвращёнными секретами: секретные позиции подмене не подлежат (арх 041 §7)."""
        if not self._secret_positions:
            return substituted
        out = list(substituted)
        for i in self._secret_positions:
            if i < len(out) and i < len(original):
                out[i] = original[i]
        return tuple(out)

    def __repr__(self):
        return (f'{type(self).__name__}({self.name!r}, kind={self.kind}, sync={self.sync}, visibility={self.visibility}, '
                f'owner={self.owner!r})')

    # --- служебное для менеджера ---

    def _kill(self):
        self._alive = False

    # --- блокировка (служебное для менеджера; зовётся под замком ядра) ---

    def _add_block(self, owner, token):
        if self._blocks is None:
            self._blocks = ReadWriteDict(f'acts.blocks.{self.name}')
        self._blocks.add_or_update(owner, (token,), lambda tokens: tokens + (token,))
        self._block_count += 1

    def _remove_block(self, owner, token):
        """`True` — жетон держателя снят; чужой или неизвестный — `False`, ничего не тронуто."""
        if self._blocks is None:
            return False
        found, tokens = self._blocks.try_get(owner)
        if not found or token not in tokens:
            return False
        rest = tuple(t for t in tokens if t != token)
        if rest:
            self._blocks.set(owner, rest)
        else:
            self._blocks.try_remove(owner)
        self._block_count -= 1
        return True

    def _blocks_of(self, owner):
        if self._blocks is None:
            return ()
        found, tokens = self._blocks.try_get(owner)
        return tokens if found else ()

    def _blockers(self):
        """Имена держателей в порядке первой блокировки; без жетонов."""
        return () if self._blocks is None else tuple(self._blocks.keys_snapshot())

    def _check_blocked(self):
        """Шаг 1б: у акта есть держатель — отказ до кадра, границы, событий и тела; WARNING надзору (вердикт В3):
        имя акта и вызывающий, держатели не называются."""
        if self._block_count:
            caller = current_identity()
            self._manager._notify(SEVERITY_WARNING, 'acts.blocked_call',
                                  f'вызов заблокированного акта «{self.name}» (вызывающий «{caller}») отклонён')
            raise ActBlockedError(f'акт «{self.name}» заблокирован: действие временно недоступно')

    def _set_shadow(self, shadow):
        self._shadow = shadow
        self._simple = shadow is None and self._wrapper is None and not self._body_wants_quarantine

    def _frame_for(self, caller):
        frame = self._frames.get(caller)
        if frame is None:
            frame = self._frames[caller] = ActionFrame(kind=FRAME_ACT, module=caller, entity=self.name)
        return frame

    def _quarantine_owner(self):
        return self._shadow.owner if self._shadow is not None else self._owner

    def _own_kwargs(self):
        """Подстановки телу собственного слоя акта (оригинала): карантин его владельца."""
        if self._body_wants_quarantine:
            return {QUARANTINE_PARAMETER: self._manager._quarantine_for(self._owner, self.visibility == PRIVATE)}
        return None

    def _shadow_kwargs(self, shadow, original):
        """Подстановки телу затеняющего слоя: карантин затенителя и оригинал — по объявлению в сигнатуре тела."""
        kwargs = {}
        if shadow.wants_quarantine:
            kwargs[QUARANTINE_PARAMETER] = self._manager._quarantine_for(shadow.owner, self.visibility == PRIVATE)
        if shadow.wants_original:
            kwargs[ORIGINAL_PARAMETER] = original
        return kwargs or None

    def _make_original(self, touched):
        """Оригинал для затеняющего слоя (концепт 041 «Затенение актов»): акт ядра целиком — его обёртка и тело, как
        при незатенённом вызове тем же вызывающим. Один объект на вызов затеняющего: обёртка и тело затеняющего зовут
        его 0 или 1 раз в сумме, второй вызов — ошибка протокола. Флаг «внешний мир затронут» оригинала пишется в
        `touched[0]`. Синхронного акта оригинал синхронный, асинхронного — корутина."""
        state = [False]
        act = self
        manager = self._manager

        def enter():
            if state[0]:
                raise ActProtocolError(f'затеняющий слой акта «{act.name}» позвал оригинал второй раз: оригинал '
                                       f'зовётся 0 или 1 раз на вызов (концепт 041 «Затенение актов»)')
            state[0] = True

        def failed(error):
            # Исключение из оригинала судится по его владельцу: честный отказ ядра — ответ, поломка кода ядра —
            # доклад на ядро; затенитель за чужой код не отвечает. Метка — чтобы граница затеняющего не судила снова.
            act._judge(error, act._owner)
            try:
                setattr(error, _JUDGED_BY_ORIGINAL, True)
            except AttributeError:
                pass                # исключение с __slots__ без места под метку: граница затенителя рассудит сама

        if self.sync == SYNC:
            def original(*args):
                enter()
                bare = act._wrapper is None
                if bare:
                    args = manager._inner_boundary(act, args)
                # Обёртка оригинала и суд над его исключением — внутренняя среда, не тело затенителя (доклад воронки
                # рождает событие, а из тела акта событий не бывает).
                with act_body_scope(None):
                    try:
                        value, inner_touched = act._run_layer(act._wrapper, act._body, act._own_kwargs(), args)
                    except Exception as error:
                        failed(error)
                        raise
                touched[0] = touched[0] or inner_touched
                return manager._inner_boundary(act, value) if bare else value
            return original

        async def original_async(*args):
            enter()
            bare = act._wrapper is None
            if bare:
                args = manager._inner_boundary(act, args)
            with act_body_scope(None):
                try:
                    value, inner_touched = await act._run_layer_async(act._wrapper, act._body, act._own_kwargs(), args)
                except Exception as error:
                    failed(error)
                    raise
            touched[0] = touched[0] or inner_touched
            return manager._inner_boundary(act, value) if bare else value
        return original_async

    def _invoke_body_direct(self, args):
        """Тело как есть, без конвейера — внутренняя механика ядра (энтропия талонов, замер тиков). Затеняющее тело
        получает оригинал по объявлению, как в конвейере."""
        shadow = self._shadow
        if shadow is None:
            body, kwargs = self._body, self._own_kwargs()
        else:
            body = shadow.body
            kwargs = self._shadow_kwargs(shadow, self._make_original([False]) if shadow.wants_original else None)
        with act_body_scope(self.name):
            return body(*args) if kwargs is None else body(*args, **kwargs)

    # --- конвейер ---

    def run(self, *args, hints=()):
        """Синхронное исполнение; замок ядра не берётся (акт не атомарен по концепции)."""
        if self.sync != SYNC:
            raise TypeError(f'акт «{self.name}» асинхронный: зовётся через run_async')
        manager = self._manager
        # Шаг 1 — жив ли акт; шаг 1а — скоуп разрешённых актов (флаг внешнего взаимодействия тула, арх 044 §3).
        if not self._alive:
            raise ActNotRegisteredError(f'акт «{self.name}» не зарегистрирован (удалён)')
        self._check_scope()
        # Шаг 1б — блокировка (ТЗ блокировки актов §3): одно чтение поля, при нуле держателей — ничего.
        if self._block_count:
            self._check_blocked()
        # Шаг 2 — идентичность вызывающего из контекста и кадр «акт».
        caller = current_identity()
        with frame_scope(self._frame_for(caller)):
            # Шаг 3 — гейт З-10: из-под замка и синхронного обработчика — только атомарные.
            kind = self.kind
            if kind != KIND_ATOMIC:
                self._gate_z10()
            locked = in_atomic_operation()
            # Шаг 4 — граница входа (пустой кортеж аргументов границы не проходит — проходить нечему).
            if args:
                args = manager._boundary(self, args, 'input', caller)
            # Шаг 5 — событие «перед»: при нуле подписчиков (и в тишине механики ядра) — одна проверка.
            events = manager._live_events()
            if events is not None:
                args, substituted, tasks = manager._before(events, self, args, hints, caller, locked)
            else:
                substituted = tasks = ()
            # Шаг 6 — обёртка/тело; в отладочных режимах — под замером сторожа честности (акт монотонных тиков
            # через тот же конвейер; сам он не замеряется).
            measure = manager._measure and self._measured
            try:
                if measure:
                    started = manager._tick()
                    value, touched = self._invoke(args)
                    elapsed = manager._tick() - started
                    if kind == KIND_ATOMIC:
                        manager._guard.record(self, elapsed, started + elapsed)
                else:
                    elapsed = 0.0
                    if self._simple:
                        with act_body_scope(self.name):
                            value = self._body(*args)
                        touched = True
                    else:
                        value, touched = self._invoke(args)
            except Exception as error:
                self._body_failed(error)
                raise
            # Шаг 7 — граница выхода (числа и None — только проверка типа).
            if type(value) not in _TRIVIAL_RESULTS:
                value = manager._boundary(self, value, 'output', caller)
            # Шаг 8 — событие «после».
            if events is not None:
                value, substituted_after, tasks_after = manager._after(events, self, args, value, touched, hints,
                                                                       caller, locked)
                substituted += substituted_after
                tasks += tasks_after
            # Шаг 9 — возврат со сведениями.
            manager._calls.increment()
            return ActOutcome(value, touched, substituted, elapsed, tasks)

    async def run_async(self, *args, hints=()):
        """Асинхронное исполнение; отмена — штатная asyncio-отмена задачи, события отмены рождает менеджер."""
        if self.sync != ASYNC:
            raise TypeError(f'акт «{self.name}» синхронный: зовётся через run')
        manager = self._manager
        if not self._alive:
            raise ActNotRegisteredError(f'акт «{self.name}» не зарегистрирован (удалён)')
        self._check_scope()
        if self._block_count:
            self._check_blocked()
        caller = current_identity()
        with frame_scope(self._frame_for(caller)):
            self._gate_z10()
            if args:
                args = manager._boundary(self, args, 'input', caller)
            events = manager._live_events()
            if events is not None:
                args, substituted, tasks = manager._before(events, self, args, hints, caller, False)
            else:
                substituted = tasks = ()
            measure = manager._measure
            started = manager._tick() if measure else 0.0
            try:
                value, touched = await self._invoke_async(args)
            except asyncio.CancelledError:
                manager._cancelled(self, hints, caller)
                raise
            except Exception as error:
                self._body_failed(error)
                raise
            elapsed = manager._tick() - started if measure else 0.0
            if type(value) not in _TRIVIAL_RESULTS:
                value = manager._boundary(self, value, 'output', caller)
            if events is not None:
                value, substituted_after, tasks_after = manager._after(events, self, args, value, touched, hints,
                                                                       caller, False)
                substituted += substituted_after
                tasks += tasks_after
            manager._calls.increment()
            return ActOutcome(value, touched, substituted, elapsed, tasks)

    def _body_failed(self, error):
        """Шаг 6 упал (вердикты 2 и 3 открытия 1.16): вызывающему исключение летит всегда. Ответ внешнего мира
        (`OSError`, включая таймауты) — штатный исход, не доклад. Поломка кода тела или обёртки акта модуля — доклад
        `act_error` с владельцем акта (у затенённого — затеняющим). У актов самого ядра (вердикт (б) к вопросу 1
        отчёта 1.16) намеренный отказ — `ActRefusedError` или собственный класс ошибки ядра; прочее — поломка ядра,
        `internal_kernel_error`. Намеренный отказ акта модуля — тот же `ActRefusedError` (вердикт (б) к вопросу 2
        отчёта 1.16): отказ по делу, не поломка. Исключение, вылетевшее из оригинала затенённого акта, уже рассужено
        по владельцу оригинала — второй раз не судится."""
        if getattr(error, _JUDGED_BY_ORIGINAL, False):
            return
        self._judge(error, self.owner)

    def _judge(self, error, owner):
        """Суд над исключением слоя акта по его владельцу: ответ мира и намеренный отказ — без доклада; поломка —
        доклад воронки (`internal_kernel_error` у ядра, `act_error` у модуля)."""
        if isinstance(error, (OSError, ActRefusedError)):
            return
        if owner == KERNEL_IDENTITY:
            if _kernel_defined(error):
                return                  # намеренный отказ тела ядра — честный ответ вызывающему
            report_boundary(self._manager._kernel, error, ErrorKind.INTERNAL_KERNEL_ERROR, culprit=KERNEL_IDENTITY,
                            where=f'акт ядра «{self.name}»')
            return
        report_boundary(self._manager._kernel, error, ErrorKind.ACT_ERROR, culprit=owner, where=f'акт «{self.name}»')

    def _check_scope(self):
        """Шаг 1а: действует ограничение и имя не подходит — отказ до кадра, событий и тела."""
        if not acts_scope.is_allowed(self.name):
            restriction = acts_scope.current_restriction()
            who = current_identity()
            tool = next((frame.entity for frame in reversed(action_context_snapshot()) if frame.kind == FRAME_TOOL_BODY),
                        None)
            where = f'тул «{tool}» модуля «{who}»' if tool is not None else f'вызывающий «{who}»'
            raise ActNotAllowedError(
                f'акт «{self.name}» запрещён в текущем контексте ({where}): разрешены только {list(restriction)!r} — '
                f'тул без флага внешнего взаимодействия к актам не допускается (арх 044 §3)')

    def _gate_z10(self):
        try:
            assert_allowed_here(GATE_ACT)
        except KernelGateError as error:
            raise KernelGateError(f'акт «{self.name}» (ступень {self.kind}): {error}') from None

    def _invoke(self, args):
        """Шаг 6 для синхронного акта: слой затенителя поверх оригинала либо собственный слой акта."""
        shadow = self._shadow
        if shadow is None:
            return self._run_layer(self._wrapper, self._body, self._own_kwargs(), args)
        touched = [False]
        original = self._make_original(touched) if shadow.wants_original or shadow.wrapper_wants_original else None
        value, layer_touched = self._run_layer(shadow.wrapper, shadow.body, self._shadow_kwargs(shadow, original), args,
                                               original if shadow.wrapper_wants_original else None)
        return value, layer_touched or touched[0]

    async def _invoke_async(self, args):
        """Шаг 6 для асинхронного акта — то же, что `_invoke`."""
        shadow = self._shadow
        if shadow is None:
            return await self._run_layer_async(self._wrapper, self._body, self._own_kwargs(), args)
        touched = [False]
        original = self._make_original(touched) if shadow.wants_original or shadow.wrapper_wants_original else None
        value, layer_touched = await self._run_layer_async(shadow.wrapper, shadow.body,
                                                           self._shadow_kwargs(shadow, original), args,
                                                           original if shadow.wrapper_wants_original else None)
        return value, layer_touched or touched[0]

    def _run_layer(self, wrapper, body, body_kwargs, args, original=None):
        """Один слой акта, синхронно: голый — тело (внешний мир затронут всегда); обёрнутый — обёртка с `call_body`
        (тело 0 или 1 раз, между ними граница) и `raise_external_touched`; `original` — подстановка обёртке слоя
        затенителя. → (значение, затронут ли внешний мир)."""
        if wrapper is None:
            with act_body_scope(self.name):
                return (body(*args) if body_kwargs is None else body(*args, **body_kwargs)), True
        state = [0, False]                                    # [вызовов тела, external_touched]
        manager = self._manager
        act = self

        def call_body(*body_args):
            if state[0]:
                raise ActProtocolError(f'обёртка акта «{act.name}» позвала тело второй раз: тело зовётся 0 или 1 раз')
            state[0] = 1
            state[1] = True
            body_args = manager._inner_boundary(act, body_args)
            with act_body_scope(act.name):
                result = body(*body_args) if body_kwargs is None else body(*body_args, **body_kwargs)
            return manager._inner_boundary(act, result)

        def raise_external_touched():
            state[1] = True

        if original is None:
            value = wrapper(*args, call_body=call_body, raise_external_touched=raise_external_touched)
        else:
            value = wrapper(*args, call_body=call_body, raise_external_touched=raise_external_touched,
                            original=original)
        return value, state[1]

    async def _run_layer_async(self, wrapper, body, body_kwargs, args, original=None):
        """Один слой асинхронного акта — то же, что `_run_layer`; тело и обёртка вправе вернуть ожидаемое."""
        if wrapper is None:
            with act_body_scope(self.name):
                return (await (body(*args) if body_kwargs is None else body(*args, **body_kwargs))), True
        state = [0, False]
        manager = self._manager
        act = self

        async def call_body(*body_args):
            if state[0]:
                raise ActProtocolError(f'обёртка акта «{act.name}» позвала тело второй раз: тело зовётся 0 или 1 раз')
            state[0] = 1
            state[1] = True
            body_args = manager._inner_boundary(act, body_args)
            with act_body_scope(act.name):
                result = body(*body_args) if body_kwargs is None else body(*body_args, **body_kwargs)
                if inspect.isawaitable(result):
                    result = await result
            return manager._inner_boundary(act, result)

        def raise_external_touched():
            state[1] = True

        if original is None:
            value = wrapper(*args, call_body=call_body, raise_external_touched=raise_external_touched)
        else:
            value = wrapper(*args, call_body=call_body, raise_external_touched=raise_external_touched,
                            original=original)
        if inspect.isawaitable(value):
            value = await value
        return value, state[1]


class WrappedExternalAct(ExternalAct):
    """Обёрнутый акт: обёртка (внутренняя среда, замыкания легальны) + тело (внешняя среда, без замыканий)."""

    __slots__ = ()

    def __init__(self, manager, name, body, wrapper, categories, arguments, sync, description, visibility, owner):
        super().__init__(manager, name, body, categories, arguments, sync, description, KIND_WRAPPED, visibility,
                         owner, wrapper=wrapper)
