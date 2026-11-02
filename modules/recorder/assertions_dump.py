# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дамп утверждений движка правил в файл (письмо головной сессии 02.11; решение владельца 02.11).

Для составления прав на тулы оператору нужен перечень всех утверждений живой сборки: имя, владелец, вид, параметры
схемы, описание, фразы. Настройка `[debug].assertions_dump` (по умолчанию выключена); один раз по «все модули
загружены» — перебор `kernel_get_assertions_atomic()` и markdown-файл файловым актом; INFO с путём и числом.
Позже загруженные модули повтора не дают (письмо: хватит одного раза после старта)."""
import os

from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from modules.recorder import state, storage

WORKING_DIR = 'working_dir'
#: Подстановка в фразу утверждения вместо значения параметра — фраза показывает форму, а не пример.
PLACEHOLDER = '‹{}›'


def target_path():
    """Путь файла дампа: абсолютный — как есть; относительный — от рабочей папки, без неё — от папки настроек
    пользователя (`recorder/`); ни той ни другой — `None`."""
    path = state.SETTINGS.debug.assertions_dump_path
    if os.path.isabs(path):
        return path
    ctx = state.CTX
    found, working = ctx.kernel_global_try_get_atomic(WORKING_DIR)
    if found and isinstance(working, str) and working:
        return os.path.join(working, path)
    settings_dir = ctx.kernel_get_settings_dir_atomic()
    if settings_dir:
        return os.path.join(settings_dir, 'recorder', path)
    return None


def _cell(text):
    return str(text).replace('|', '\\|').replace('\r', ' ').replace('\n', ' ')


def _parameter(parameter):
    parts = [f'`{parameter.name}`', parameter.kind]
    if parameter.required:
        parts.append('обязательный')
    else:
        parts.append(f'умолчание `{parameter.default!r}`')
    if parameter.choices:
        parts.append('варианты ' + ', '.join(f'`{choice!r}`' for choice in parameter.choices))
    return ' '.join(parts)


def _prose(assertion, language):
    """Фраза утверждения с метками вместо значений; не собралась на метках — сказать об этом, а не молчать."""
    params = {parameter.name: PLACEHOLDER.format(parameter.name) for parameter in assertion.schema.parameters}
    try:
        return assertion.proses[language](params)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as error:
        return f'(фраза не собирается на метках параметров: {type(error).__name__})'


def render(assertions):
    """Утверждения → markdown: таблица-оглавление и раздел на каждое."""
    ordered = sorted(assertions, key=lambda item: item.name)
    lines = ['# Утверждения движка правил', '', f'Всего: {len(ordered)}.', '',
             '| имя | владелец | вид | параметры |', '|---|---|---|---|']
    for item in ordered:
        kind = 'асинхронное' if item.is_async else 'синхронное'
        names = ', '.join(parameter.name for parameter in item.schema.parameters) or '—'
        lines.append(f'| `{item.name}` | {_cell(item.owner)} | {kind} | {_cell(names)} |')
    for item in ordered:
        lines += ['', f'## `{item.name}`', '',
                  f'- владелец: {item.owner}',
                  f'- вид: {"асинхронное" if item.is_async else "синхронное"}'
                  f'{"" if item.sync_allowed else " (синхронная проверка не разрешена)"}']
        if item.description:
            lines.append(f'- описание: {_cell(item.description)}')
        parameters = item.schema.parameters
        if parameters:
            lines.append('- параметры:')
            lines += [f'  - {_parameter(parameter)}' for parameter in parameters]
        else:
            lines.append('- параметры: нет')
        for language in item.languages:
            lines.append(f'- фраза ({language}): {_cell(_prose(item, language))}')
    return '\n'.join(lines) + '\n'


async def dump():
    """Снять дамп, если включён. Нет пути или отказ диска — WARNING, запуск не роняется."""
    ctx = state.CTX
    if not state.SETTINGS.debug.assertions_dump:
        return None
    path = target_path()
    if path is None:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'recorder.assertions_dump_failed',
                                 {'reason': 'относительный путь, а рабочей папки и папки настроек нет'})
        return None
    assertions = ctx.kernel_get_assertions_atomic()
    try:
        folder = os.path.dirname(path)
        if folder and not await storage.run_act(storage.EXISTS_ACT, folder):
            await storage.run_act(storage.CREATE_ACT, folder, True)
        await storage.run_act(storage.WRITE_ACT, path, render(assertions).encode('utf-8'))
    except OSError as error:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'recorder.assertions_dump_failed', {'path': path,
                                                                                       'reason': str(error)})
        return None
    ctx.kernel_notify_atomic(SEVERITY_INFO, 'recorder.assertions_dumped', {'path': path, 'count': len(assertions)})
    return path
