# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее утверждений модуля (арх §11, II.7.3).

- `sync_allowed=False` у всех: исполнение — в отдельном процессе, синхронно проверить нельзя ни одно. Листья —
  асинхронного вида: `can_run_sync` всегда «нет» (`never`), синхронное тело недостижимо (`unreachable`), работа — в
  `body_async`. Составные (со вложенным деревом) — генераторы с `awaits=True`: данные прогона — `yield kit.fetch(...)`,
  синхронная попытка которого всегда «не готово» (`not_ready`).
- Ошибка (невалидный шаблон, ошибка кода, остановка защитой, сбой исполнителя) — **исключение** `TyphonError`
  библиотеки, третий исход (вердикт 19.10), и WARNING `typhon_light.assertion_failed_by_error` оператору с именем
  утверждения, текстом ошибки и кодом/шаблоном (их писал автор роли); значения аргументов — никогда (Redaction §14а).
- Глобальные переменные ядра — коду словарём `global_vars`, копиями на начало проверки (арх §14)."""
from decimal import Decimal

from kernel.notifications import SEVERITY_WARNING
from kernel.rules.kit import NOT_READY
from modules.typhon_light import run, state

GLOBAL_VARS = 'global_vars'
#: Флаг ASCII движка `tre` (значение — как у `re.ASCII`): у байтовых регулярок классы \w, \d, \s и регистр — только
#: ASCII, так же их понимает движок над текстом с этим флагом.
ASCII_FLAG = 256
#: Кодировка «байт → символ» один к одному: каждый байт 0–255 — символ с тем же кодом, и обратно.
BYTES_AS_TEXT = 'latin-1'
#: Типы, которые граница библиотеки пропускает внутрь скрипта (Typhon.md «Данные на входе и выходе»).
_VALUE_TYPES = (type(None), bool, int, float, Decimal, str, bytes)


def never(argument, **params):
    """`can_run_sync` всех листьев: мгновенного ответа без процесса-песочницы не бывает."""
    return False


def unreachable(argument, ctx=None, **params):
    """Синхронное тело листа асинхронного вида: движок зовёт его только после «да» от `can_run_sync`, а его не бывает."""
    raise RuntimeError('a synchronous run of a TyphonLight assertion is unreachable: can_run_sync always answers no')


def not_ready():
    """Синхронная попытка данных составного: прогона без процесса не бывает."""
    return NOT_READY


def _transportable(value):
    if isinstance(value, _VALUE_TYPES):
        return True
    if isinstance(value, (list, tuple, set)):
        return all(_transportable(item) for item in value)
    if isinstance(value, dict):
        return all(_transportable(key) and _transportable(item) for key, item in value.items())
    return False


def global_vars():
    """Глобальные переменные ядра копиями на начало проверки. Значение вида, которого граница библиотеки не пропускает
    (не из замкнутого набора Typhon), в словарь не кладётся: обращение к нему из кода даёт обычную ошибку «нет ключа»."""
    return {name: value for name, value in state.CTX.kernel_global_get_pairs_atomic() if _transportable(value)}


async def value_of(assertion, job, source):
    """Прогон для утверждения → значение; ошибка — оповещение оператору и исключение вызывающему (движку правил)."""
    return checked(assertion, await run.execute(job, run.PATH_ASSERTION, report_source=source), source)


def checked(assertion, result, source):
    """Значение успешного прогона; ошибка — WARNING `assertion_failed_by_error` и исключение (третий исход)."""
    if not result.ok:
        error = result.error
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'typhon_light.assertion_failed_by_error',
                                       {'assertion': assertion, 'kind': error.kind, 'error': error.debug,
                                        'source': source, 'output': ''.join(result.output)})
    return run.value_or_raise(result)


def prose(ru, en):
    """Прозы утверждения: шаблон фразы на языке → вызываемое `params → фраза` (вложенное приходит фразой)."""
    return {'ru': lambda params: ru.format_map(params), 'en': lambda params: en.format_map(params)}


def short(value, limit=80):
    text = repr(value)
    return text if len(text) <= limit else text[:limit] + '…'
