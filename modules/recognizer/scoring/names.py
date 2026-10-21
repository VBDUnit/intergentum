# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Безопасные нормализации имени тула (ТЗ 2.3 §2.6б) — без расстояния правки: регистр, `-`/`_`, camelCase, префиксы
пространств имён (`functions.`, `default_api.`, `tools.`, `mcp__сервер__`), хвост `:N` (Kimi). Нормализованное имя
сравнивается с реестром как есть; опечатки — дело алгоритма оценки, не нормализации."""

PREFIXES = ('functions.', 'function.', 'default_api.', 'tools.', 'tool.', 'api.')
MCP_PREFIX = 'mcp__'


def normalize(name):
    """Имя как написала модель → каноническая форма для сравнения (snake_case в нижнем регистре)."""
    text = name.strip().strip('"\'`')
    lowered = text.lower()
    for prefix in PREFIXES:
        if lowered.startswith(prefix):
            text = text[len(prefix):]
            lowered = lowered[len(prefix):]
            break
    if lowered.startswith(MCP_PREFIX):
        rest = text[len(MCP_PREFIX):]
        cut = rest.find('__')
        if cut > 0:
            text = rest[cut + 2:]
    colon = text.rfind(':')
    if colon > 0 and text[colon + 1:].isdigit():
        text = text[:colon]
    return _snake(text)


def _snake(text):
    out = []
    previous = ''
    for ch in text:
        if ch in '- .':
            out.append('_')
        elif ch.isupper():
            if previous and (previous.islower() or previous.isdigit()):
                out.append('_')
            out.append(ch.lower())
        else:
            out.append(ch)
        previous = ch
    snake = ''.join(out)
    while '__' in snake:
        snake = snake.replace('__', '_')
    return snake.strip('_')


def tokens(name):
    return tuple(part for part in normalize(name).split('_') if part)
