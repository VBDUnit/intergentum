# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Эталонная печать вызова тула (арх 044 §5а, канон v26.55) — единственная в системе.

Строгий YAML: `tool:` + аргументы; многострочные значения — блок-литералом; аргументы-вложения — ссылки по
одному на строку; нагрузка тула высшего порядка (разобранный вызов `ToolLaunchParams`) — вторым документом после
`---`, как её написала бы модель. Чистые функции: ленты и реестр не трогают, секреты не заглушают — это забота
вызывающего. Внутри ядра зовутся напрямую; модулям — чистая утилита ядра `kernel_generate_tool_call_text_atomic`
(ТЗ `TZ_kernel_tool_call_text`)."""

from kernel.entities.activity import PAYLOAD_ARGUMENT, ToolLaunchParams, check_arguments
from kernel.entities.chunks import BinaryChunk
from kernel.lib import strict_yaml

__all__ = ('split_payload', 'format_tool_call', 'format_chunks', 'call_chunks', 'check_call')


def split_payload(arguments):
    """Разделить проверенные аргументы вызова на обычные и нагрузку под `tool` (разобранный вызов; приложение §4а)."""
    plain = []
    payload = None
    for name, value in arguments:
        if name == PAYLOAD_ARGUMENT and isinstance(value, ToolLaunchParams):
            payload = value
        else:
            plain.append((name, value))
    return tuple(plain), payload


def check_call(tool_name, arguments, payload):
    """Форма вызова для печати: имя — непустая строка; аргументы — словарь или пары (`check_arguments`), без
    нагрузки (у неё свой параметр); нагрузка — `ToolLaunchParams` или `None`. Вернуть кортеж пар."""
    if not isinstance(tool_name, str) or not tool_name:
        raise TypeError(f'имя тула — непустая строка, получено {tool_name!r}')
    if isinstance(arguments, dict):
        arguments = tuple(arguments.items())
    arguments = check_arguments(arguments)
    if any(name == PAYLOAD_ARGUMENT for name, _ in arguments):
        raise TypeError(f'нагрузка тула высшего порядка печатается параметром payload, не аргументом «{PAYLOAD_ARGUMENT}»')
    if payload is not None and not isinstance(payload, ToolLaunchParams):
        raise TypeError(f'нагрузка — разобранный вызов ToolLaunchParams или None, получено {type(payload).__name__}')
    return arguments


def format_tool_call(tool_name, arguments, payload=None):
    """Текст вызова эталонным синтаксисом. `arguments` — проверенные пары «имя → строка | кортеж чанков».

    Текст кончается пустой строкой значения (`|+` — значение с несколькими хвостовыми переводами строк) — он
    завершается переводом строки: за последним переводом строки строки нет (YAML), и без него последняя пустая строка
    значения потерялась бы при чтении. Остальные вызовы — без завершающего перевода строки, как прежде."""
    text = _format(tool_name, arguments, payload)
    return text + '\n' if text.endswith('\n') else text


def format_chunks(chunks):
    """Бинарные вложения по полным ссылкам, текстовые по видимым именам; порядок и повторы значимы."""
    return '\n'.join(chunk.attachment_reference if isinstance(chunk, BinaryChunk) else chunk.visible_name
                     for chunk in chunks)


def _format(tool_name, arguments, payload):
    lines = [strict_yaml.format_pair('tool', tool_name)]
    for name, value in arguments:
        if isinstance(value, str):
            lines.append(strict_yaml.format_pair(name, value, typed=False))
        else:
            lines.append(strict_yaml.format_pair(name, format_chunks(value), typed=False))
    text = '\n'.join(lines)
    if payload is not None:
        inner_plain, inner_payload = split_payload(payload.arguments)
        text = f'{text}\n---\n{_format(payload.tool_name, inner_plain, inner_payload)}'
    return text


def call_chunks(arguments, payload=None):
    """Чанки-вложения вызова в порядке печати (сообщение-вызов несёт их сразу за текстом)."""
    chunks = [chunk for _, value in arguments if not isinstance(value, str) for chunk in value]
    if payload is not None:
        inner_plain, inner_payload = split_payload(payload.arguments)
        chunks.extend(call_chunks(inner_plain, inner_payload))
    return tuple(chunks)
