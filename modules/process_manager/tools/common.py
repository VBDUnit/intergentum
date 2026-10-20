# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее тулов модуля: аргументы, мета, таймаут, разрешение ручки и проверка «свой ли» (арх §7, II.6).

Мета у всех тулов: `only_direct_resolution` (снятие процесса и смена приоритета не должны доставаться слабым правом),
`auto_import_mark = ("process",)` — сведения о процессах приходят от ОС; у воздействующих ещё
`auto_export_mark = ("process",)`. Метки `external_code` нет: модуль не отдаёт данных в чужой код (арх II.5.3)."""
from kernel.notifications import SEVERITY_WARNING
from kernel.tools import ToolArgument
from modules.process_manager import handle, state, texts, tree

GROUP = 'process_control'
MARK = ('process',)
#: Таймаут жизни всех тулов модуля, секунды (принцип таймаутов 19.10): покрывает самый медленный честный сценарий —
#: обход процессов большой машины и снятие ветки с ожиданием мягкого сигнала до 60 с — с запасом.
DEFAULT_TIMEOUT = 120
OBSERVE_META = (('only_direct_resolution', True), ('auto_import_mark', MARK))
ACT_META = OBSERVE_META + (('auto_export_mark', MARK),)

#: Пояснение про ручку — ужимается по уровням (арх §7 «Уровни детализации»); на кого действует тул — вне блоков.
HANDLE_NOTE = {
    'ru': '{{#lod}} Ручка процесса — «номер:жетон старта» из перечня процессов; передавай её как есть. Номер сам по '
          'себе не годится: ОС переиспользует номера, и по номеру из старого перечня можно задеть чужой процесс.'
          '{{#or}} Ручка — из перечня процессов, как есть.{{#or}}{{/lod}}',
    'en': '{{#lod}} A process handle is «number:start token» from a process list; pass it as is. A bare number does '
          'not do: the OS reuses numbers, and a number from an old list may hit a foreign process.'
          '{{#or}} The handle comes from a process list, as is.{{#or}}{{/lod}}',
}


def argument(name, ru, en, *, optional=False):
    return ToolArgument(name, 'text', {'ru': ru, 'en': en}, optional=optional)


CONTEXT = argument('context', 'зачем — что хотим сделать (для сжатия больших ответов)',
                   'why — what we want to do (used to compress large answers)', optional=True)
PROCESS = argument('process', 'ручка процесса из перечня («номер:жетон»)', 'process handle from a list («number:token»)')


def descriptor(body, ru, en, arguments, meta, *, handle_note=True):
    description = {'ru': ru + (HANDLE_NOTE['ru'] if handle_note else ''),
                   'en': en + (HANDLE_NOTE['en'] if handle_note else '')}
    return (dict(name=body.__name__, description=description, arguments=arguments, group=GROUP, external=True,
                 meta=meta, required=False, default_timeout=DEFAULT_TIMEOUT), body)


def resolve(value):
    """Ручка из аргумента → `(ProcessIdentity, None)` либо `(None, текст ответа)`: не ручка — отказ по аргументу;
    процесса с этой ручкой уже нет — штатный ответ «уже завершился», не ошибка агента (арх II.3.2)."""
    parsed = handle.parse(value)
    if parsed is None:
        return None, texts.text('bad_handle', value=value)
    if not tree.is_current(parsed):
        return None, texts.variant('already_gone')
    return parsed, None


def refuse_outside_tree(tool, identity):
    """Отказ тула «своих» на процессе вне нашего дерева: факт попытки — оператору (WARNING), ответ — агенту."""
    state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'process_manager.kill_outside_tree',
                                   {'tool': tool, 'pid': identity.pid, 'handle': handle.to_text(identity)})
    if identity.pid == tree.own_pid():
        return texts.text('self_refused')
    return texts.variant('outside_tree')


def reason_of(error):
    """Текст ответа ОС для агента: без класса исключения, только что сказала система."""
    return error.strerror or str(error)
