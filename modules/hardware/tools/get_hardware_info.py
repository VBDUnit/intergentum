# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Выбранные сведения о локальной системе."""
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from kernel.tools import ToolArgument
from modules.hardware import selection, state, texts
from modules.hardware.lib.system_info.fields import FIELDS
from modules.hardware.session import CollectorCleanupError, CollectorError, CollectorStartError


async def body(fields=None):
    ctx = state.CTX
    try:
        names = selection.enabled(FIELDS) if fields is None else selection.parse(fields)
    except ValueError:
        return texts.variant('invalid')
    if not selection.enabled(names):
        return selection.render(names, {}) if names else texts.variant('none')
    try:
        timeout = max(1, min(30, state.SETTINGS.collector.request_timeout_sec))
        report = await state.SESSION.collect_async(lambda: selection.enabled(names), timeout=timeout)
    except CollectorStartError:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'hardware.collector_start_failed', texts.variant('start'))
        return texts.variant('start')
    except CollectorCleanupError:
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'hardware.collector_cleanup_failed', texts.variant('cleanup'))
        return texts.variant('cleanup')
    except (CollectorError, TimeoutError):
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'hardware.collector_exchange_failed', texts.variant('exchange'))
        return texts.variant('exchange')
    await ctx.kernel_wait_world_resumed_async()
    values = report['fields'] if report is not None else {}
    active = selection.enabled(names)
    displayed = active if fields is None else names
    return selection.render(displayed, {name: values[name] for name in active if name in values})


async def aborted():
    return texts.variant('aborted')


_FIELDS = ', '.join(FIELDS)
DESCRIPTOR = dict(
    name='get_hardware_info',
    description={
        'ru': 'Получить выбранные сведения об ОС и оборудовании, видимых сборщику. '
              'Передавай только нужные поля. Пустой аргумент опусти для общей разрешённой сводки.',
        'en': 'Read selected OS and hardware information visible to the collector. '
              'Pass only the required fields. Omit the argument for a summary of all enabled fields.',
    },
    arguments=(ToolArgument('fields', 'text',
                            {'ru': f'Имена полей через запятую. Допустимы {_FIELDS}.',
                             'en': f'Comma-separated field names. Available names are {_FIELDS}.'}, optional=True),),
    external=True, required=False, group=None,
    meta=(('only_direct_resolution', True), ('auto_export_mark', ('process',)), ('auto_import_mark', ('process',))),
    default_timeout=60,
)
