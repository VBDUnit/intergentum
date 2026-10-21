# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Приватная функция исполнения — единственная точка вызова библиотеки (арх II.7.1; ТЗ §3).

Четыре пути — тул, утверждение, эффектор, публичная функция регулярок — ведут сюда и различаются запасом
(`[limits].serotonin_*`) и тем, куда идёт ошибка (решает вызывающий: тул — текстом в ленту, остальные — исключением
`TyphonError` библиотеки). Код и выражения — `run_async`, регулярки — `tre.<операция>_extended_async` напрямую, без
скрипта-обёртки (арх II.4.3). Таймаутов библиотеке модуль не передаёт (арх §8б); паузу держит ядро (вердикт 19.10).

**Работа библиотеки идёт задачей модуля.** Воркеры пула — процессы, их талоны в карантине ядра принадлежат
идентичности того, кто их запустил; утверждения и эффекторы исполняются в кадре вызывающего модуля, и воркер,
запущенный одним вызывающим, другому недоступен. Задача модуля (`kernel_spawn_task_non_atomic`) всегда действует от
имени TyphonLight — пул общий на модуль, как и сказано в арх II.5.1.
# CANON-QUESTION: задача модуля идёт с отсоединённым контекстом, то есть без ограничения актов вызвавшего тула; без
# этого утверждение TyphonLight внутри тула без флага внешнего взаимодействия не исполнилось бы вовсе (вопрос в отчёте).

**Отмена вызывающего не отменяет работу библиотеки.** Задача доигрывает сама — её длительность ограничена запасом, —
а вызывающий уходит сразу. (До 0.6.5 отменённый посреди задачи воркер библиотека возвращала в пул с недочитанным
результатом; в 0.6.5 исправлено — прерванная задача снимает воркер.)

Остаток запаса (`serotonin_remaining`) отсюда наружу не уходит никогда — только в оповещение оператору."""
import hashlib

from kernel.notifications import SEVERITY_ERROR, SEVERITY_INFO
from modules.typhon_light import state
from modules.typhon_light.lib import typhon_light as lib

PATH_TOOL = 'tool'
PATH_ASSERTION = 'assertion'
PATH_EFFECTOR = 'effector'
PATH_PUBLIC = 'public'

#: Виды остановки защитой: агенту — одна формулировка за все причины (арх II.3.3), оператору — INFO с подробностями.
STOPPED_KINDS = frozenset((lib.ErrorKind.BURNOUT, lib.ErrorKind.TIMEOUT, lib.ErrorKind.WORKER_CRASHED))


def code_job(source, inputs=None):
    """Задание «исполнить код или выражение»."""
    return ('code', source, inputs)


def regex_job(operation, *args):
    """Задание «операция `tre`» — имя функции `tre` и её позиционные аргументы (как в `re`)."""
    return ('regex', operation, args)


def serotonin_for(path):
    limits = state.SETTINGS.limits
    if path == PATH_ASSERTION:
        return limits.serotonin_assertions
    if path == PATH_EFFECTOR:
        return limits.serotonin_effectors
    return limits.serotonin_tools          # тулы и публичные функции регулярок (ТЗ §7а)


async def _job_body(job, serotonin, on_output):
    if job[0] == 'code':
        _, source, inputs = job
        return await lib.run_async(source, serotonin, inputs, on_output=on_output)
    _, operation, args = job
    return await getattr(lib.tre, operation + '_extended_async')(*args, serotonin=serotonin)


async def execute(job, path, *, serotonin=None, on_output=None, report_source=None):
    """Исполнить задание и вернуть `RunResult` библиотеки (наружу не бросает ошибок исполнения — они в конверте).
    `report_source` — исходник для оповещения оператору как есть (код утверждений писал автор роли); `None` — код от
    модели: в оповещение идут только длина и хеш (арх §14а, Redaction)."""
    ctx = state.CTX
    amount = serotonin_for(path) if serotonin is None else serotonin
    handle = ctx.kernel_spawn_task_non_atomic(_job_body, job, amount, on_output, name=f'исполнение ({path})',
                                              awaited=True)
    result = await handle.result_async(state.alive)
    if not result.ok:
        _report(ctx, job, path, result, report_source)
    return result


def _describe_source(job, report_source):
    if report_source is not None:
        return report_source
    text = job[1] if job[0] == 'code' else repr(job[2])
    digest = hashlib.sha256(text.encode('utf-8', 'surrogatepass')).hexdigest()[:16]
    return f'<{len(text)} символов, sha256 {digest}>'


def _report(ctx, job, path, result, report_source):
    error = result.error
    if error.kind == lib.ErrorKind.WORKER_CRASHED:
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'typhon_light.worker_crashed',
                                 {'path': path, 'detail': error.debug, 'source': _describe_source(job, report_source)})
    elif error.kind in STOPPED_KINDS and path in (PATH_TOOL, PATH_EFFECTOR):
        ctx.kernel_notify_atomic(SEVERITY_INFO, 'typhon_light.script_stopped',
                                 {'path': path, 'kind': error.kind, 'detail': error.debug,
                                  'serotonin_remaining': result.serotonin_remaining,
                                  'source': _describe_source(job, report_source)})


def value_or_raise(result):
    """Значение успешного прогона либо ошибка библиотеки исключением (пути без ленты: утверждение, эффектор,
    публичная функция — исключение уходит вызывающему, вид — в `TyphonError.kind`)."""
    if result.ok:
        return result.value
    raise result.error
