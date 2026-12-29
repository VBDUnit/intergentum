# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Строки ограждённых блоков Markdown. Символ и длина определяются открывающей строкой."""
import re

_OPEN = re.compile(r' {0,3}(`{3,}|~{3,})(.*)')
_TICKS = re.compile(r'`+')


def fence_after(line, opened):
    """Состояние ограждения после строки без перевода строки — маркер открытия либо None."""
    if opened:
        stripped = line.lstrip(' ')
        if len(line) - len(stripped) <= 3 and stripped.startswith(opened) and not stripped.lstrip(opened[0]).strip():
            return None
        return opened
    match = _OPEN.fullmatch(line)
    if match and not (match[1][0] == '`' and '`' in match[2]):
        return match[1]
    return None


def fenced(text, start=0):
    """Сохранить префикс перед началом строки и заключить оставшийся текст в один блок."""
    if start < 0 or start > len(text) or start and text[start - 1] not in '\r\n':
        raise ValueError('ограждение начинается с новой строки')
    opened = None
    prefix = text[:start]
    for line in prefix.splitlines():
        opened = fence_after(line, opened)
    if opened:
        prefix += opened + '\n'
    return prefix + _block(text[start:])


def _block(text):
    """Один буквальный блок, даже если его содержимое включает другие блоки."""
    width = max((len(run) for run in _TICKS.findall(text)), default=0)
    marker = '`' * max(3, width + 1)
    end = '' if text.endswith(('\n', '\r')) else '\n'
    return marker + '\n' + text + end + marker
