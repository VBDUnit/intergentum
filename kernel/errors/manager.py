# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`KernelErrorManager` — точка политики ошибок, не точка перехвата (арх 080 §1; записка `design_errors.md` §2).

Перехваты живут там, где ядро зовёт чужой код, и все стекаются сюда через две воронки (вердикт 4 открытия 1.16;
каталог событий, строки 26–27): `kernel_report_error_atomic` — из-под замка, `kernel_report_error_non_atomic` — вне
замка. Воронка: класс → виновник (передан или из контекста действия) → критичность (табель модулей; ядро —
критическое всегда) → действие политики → счётчик → оповещение `errors.reported` (CRITICAL, если остановка) →
событие «ошибка доложена» ДО действия (080 §5) → действие. Остановка — задачей ядра с кодом 92 (из-под замка ждать
нельзя), один раз на жизнь ядра.

Точка перехвата зовёт `catch(...)`: он выбирает дверь по контексту и пишет строку доклада примечанием к исключению —
вызывающий, которому исключение достанется (строгий режим, акт, эффектор, публичная функция), видит виновника.
Слой 3 (процесс) ставит до-ядерный `main`; ядро даёт ему две функции-приёмника, само процесс-глобальных ловушек не
ставит (070 §8).
"""
import asyncio
import dataclasses
import traceback

from kernel.action_context import (FRAME_ATOMIC_OPERATION, KERNEL_IDENTITY, action_context_snapshot, current_identity,
                                   identity_of)
from kernel.atomic import atomic_operation, in_atomic_operation
from kernel.errors.kinds import EXIT_CODE_ERROR_POLICY, ErrorAction, ErrorKind
from kernel.errors.names import ERROR_REPORTED_ATOMIC_NAME, ERROR_REPORTED_NON_ATOMIC_NAME
from kernel.errors.policy import ErrorPolicies
from kernel.errors.report import ErrorReport, frame_name
from kernel.events.declared import declare_event_kind
from kernel.events.model import SCOPE_OUTSIDE_LOCK, SCOPE_UNDER_LOCK, EventPayload
from kernel.notifications import SEVERITY_CRITICAL, SEVERITY_ERROR
from kernel.subsystem import KernelSubsystem
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict
from sync.tasks import TaskHandle

#: События воронки — по замку (каталог событий, строки 26–27): синхронный подписчик доклада «вне замка» замок ядра
#: не держит.
ERROR_REPORTED_ATOMIC = declare_event_kind(ERROR_REPORTED_ATOMIC_NAME, SCOPE_UNDER_LOCK,
                                           'ошибка доложена из-под замка ядра (до действия политики)')
ERROR_REPORTED_NON_ATOMIC = declare_event_kind(ERROR_REPORTED_NON_ATOMIC_NAME, SCOPE_OUTSIDE_LOCK,
                                               'ошибка доложена вне замка ядра (до действия политики)')
ERROR_EVENTS = frozenset((ERROR_REPORTED_ATOMIC, ERROR_REPORTED_NON_ATOMIC))
#: Метка на исключении «уже доложено»: одно исключение, пролетевшее несколько границ, докладывается нижней из них.
REPORTED_MARK = '_kernel_error_report'
#: Имя атомарной операции воронки под замком — её кадр в доклад не входит.
REPORT_OPERATION = 'errors.report'


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ErrorReportedPayload(EventPayload):
    """Нагрузка «ошибка доложена»: сам доклад (неизменяемый, с тощим контекстом)."""

    report: ErrorReport | None = None


class ErrorDoorError(RuntimeError):
    """Воронка «вне замка» позвана из-под замка: из атомарной операции и синхронного обработчика под замком —
    `kernel_report_error_atomic` (ошибка вызывающего)."""


class KernelErrorManager(KernelSubsystem):
    def __init__(self, kernel):
        super().__init__(kernel, 'errors')
        self._policies = ErrorPolicies.from_raw(kernel.error_policies)
        #: (виновник, класс) → число докладов: диагностика «этот модуль сыпется» (080 §1).
        self._counters = ConcurrentDict('errors.counters')
        #: Критичность виновника по табелю — ставит менеджер модулей при своём старте (ядро о табеле не знает раньше).
        self._resolver = None
        #: Остановка по политике просится один раз на жизнь ядра: 0 → 1 выигрывает первый доклад.
        self._shutdown_requested = Atomic(0)

    @property
    def policies(self):
        return self._policies

    @property
    def strict(self):
        """Строгий режим (080 §2): после доклада исключение перебрасывается вызвавшей операции."""
        return self._kernel.settings.strict_errors

    def set_owner_criticality_resolver(self, resolver):
        """Узнаватель «критичен ли модуль» (табель 060) — ставит менеджер модулей."""
        self._resolver = resolver

    # --- воронки ---

    @atomic_operation(REPORT_OPERATION)
    def kernel_report_error_atomic(self, error, kind, culprit=None, where=None):
        """Доклад из-под замка (или откуда угодно — замок берёт декоратор): событие `error_reported_atomic`."""
        return self._report(error, kind, culprit, where, locked=True)

    def kernel_report_error_non_atomic(self, error, kind, culprit=None, where=None):
        """Доклад вне замка: событие `error_reported_non_atomic`; из-под замка — ошибка вызывающего."""
        if in_atomic_operation():
            raise ErrorDoorError('kernel_report_error_non_atomic позван из-под замка ядра: под замком доклад идёт '
                                 'через kernel_report_error_atomic (каталог событий, строки 26–27)')
        return self._report(error, kind, culprit, where, locked=False)

    @atomic_operation('errors.counters')
    def kernel_get_error_counters_atomic(self):
        """Счётчики докладов `{(виновник, класс): число}` — копия."""
        return dict(self._counters.snapshot())

    def catch(self, error, kind, *, culprit=None, where=None):
        """Доклад точки перехвата: дверь — по контексту (под замком или нет); строка доклада — примечанием к `error`
        (исключение, которое уйдёт вызывающему, называет виновника). → доклад."""
        earlier = getattr(error, REPORTED_MARK, None)
        if earlier is not None:
            return earlier          # уже доложено нижней границей (акт внутри акта, функция внутри функции) — один раз
        if in_atomic_operation():
            report = self.kernel_report_error_atomic(error, kind, culprit, where)
        else:
            report = self.kernel_report_error_non_atomic(error, kind, culprit, where)
        error.add_note(report.describe())
        try:
            setattr(error, REPORTED_MARK, report)
        except AttributeError:
            pass                    # исключение с __slots__ без места под метку: повторный доклад возможен, не потеря
        return report

    def _report(self, error, kind, culprit, where, *, locked):
        kind = ErrorKind(kind)                                 # «прочего» нет: чужое имя — ValueError вызывающему
        if not isinstance(error, BaseException):
            raise TypeError(f'доклад об ошибке ждёт исключение, получено {type(error).__name__}')
        culprit = identity_of(culprit) if culprit is not None else current_identity()
        critical = culprit == KERNEL_IDENTITY or bool(self._resolver is not None and self._resolver(culprit))
        action = self._policies.action(kind, culprit, critical=critical)
        frames = action_context_snapshot()
        if locked and frames and frames[-1].kind == FRAME_ATOMIC_OPERATION and frames[-1].entity == REPORT_OPERATION:
            frames = frames[:-1]                    # кадр самой воронки — не контекст ошибки
        context = tuple(frame_name(frame) for frame in frames)
        if where is None:
            where = frame_name(frames[-1]) if frames else 'ядро'
        trace = ''.join(traceback.format_exception(error)) if error.__traceback__ is not None else ''
        report = ErrorReport(kind=kind, culprit=culprit, critical=critical, where=where,
                             error_type=type(error).__name__, error_text=str(error), context=context, action=action,
                             trace=trace)
        self._counters.add((culprit, kind), 1)
        severity = SEVERITY_CRITICAL if action == ErrorAction.SHUTDOWN else SEVERITY_ERROR
        self._kernel.notifications.kernel_notify_atomic(severity, 'errors.reported', report.as_payload(), source=culprit)
        self._publish(report, locked)
        if action == ErrorAction.SHUTDOWN:
            self._request_shutdown(report)
        return report

    def _publish(self, report, locked):
        """Событие до действия (детектор каскада его не рвёт — менеджер событий, анти-эхо держит кольцо)."""
        payload = ErrorReportedPayload(report=report)
        if locked:
            self._kernel.events.kernel_emit_atomic(ERROR_REPORTED_ATOMIC, payload)
        else:
            self._kernel.events.kernel_emit_non_atomic(ERROR_REPORTED_NON_ATOMIC, payload)

    def _request_shutdown(self, report):
        if self._shutdown_requested.compare_exchange(0, 1) != 0:
            return
        from kernel.tasks import schedule_or_defer_detached_kernel_task
        schedule_or_defer_detached_kernel_task(self._kernel, TaskHandle('errors.shutdown'),
                                               self._kernel.kernel_shutdown_async, (EXIT_CODE_ERROR_POLICY,),
                                               reason=f'докладе об ошибке «{report.kind.value}» с остановкой')

    # --- слой 3: приёмники для ловушек процесса, которые ставит `main` (080 §2 п.3) ---

    def kernel_handle_uncaught_exception_non_atomic(self, error_type, error, trace):
        """Приёмник `sys.excepthook`: исключение мимо всех слоёв — внутренняя ошибка ядра."""
        if error is None:
            error = error_type()
        return self.kernel_report_error_non_atomic(error, ErrorKind.INTERNAL_KERNEL_ERROR, KERNEL_IDENTITY,
                                                   'верхний уровень процесса')

    def kernel_handle_loop_exception_non_atomic(self, loop, context):
        """Приёмник обработчика исключений цикла: виновник — из контекста задачи, если цикл его знает (у задачи — да,
        у сырого обратного вызова — нет: тогда ядро); модуль — `background_task_error`, ядро — внутренняя."""
        error = context.get('exception')
        if error is None:
            error = RuntimeError(context.get('message', 'цикл сообщил об ошибке без исключения'))
        # Задача или будущее цикла — среди значений контекста (ключ у задачи и у будущего разный, смысл один).
        task = next((value for value in context.values() if isinstance(value, asyncio.Future)), None)
        culprit = KERNEL_IDENTITY
        get_context = getattr(task, 'get_context', None)
        if get_context is not None:
            culprit = get_context().run(current_identity)
        kind = ErrorKind.INTERNAL_KERNEL_ERROR if culprit == KERNEL_IDENTITY else ErrorKind.BACKGROUND_TASK_ERROR
        where = f'задача цикла «{task.get_name()}»' if hasattr(task, 'get_name') else 'обратный вызов цикла'
        return self.kernel_report_error_non_atomic(error, kind, culprit, where)

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot['reports'] = sum(count for _, count in self._counters.snapshot())
        return snapshot
