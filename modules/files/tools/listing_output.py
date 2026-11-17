# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ограниченное представление листинга. Полные пути обхода сюда не возвращаются: сокращается только ответ.

YAML остаётся за штатной дверью ядра; при измерении учитываются её кавычки и экранирование, а также вложенность.
"""
import re

from modules.files import state

CLAMP_MARKER = '...[*path_was_clamped*]...'
_SEPARATORS = re.compile(r'[/\\]')


def clamp_path(value, limit, measure=len):
    """Сначала убираем целые средние компоненты, затем середину имени; маркер входит в бюджет.

    measure для YAML измеряет сериализованный скаляр вместе с ключом, кавычками и экранированием.
    Поиск двоичный: длинный путь не собирается заново для каждой его буквы/компоненты.
    """
    if measure(value) <= limit:
        return value
    separators = [match.start() for match in _SEPARATORS.finditer(value)]
    if len(separators) >= 2:
        def components(kept):
            left = (kept + 1) // 2
            right = kept // 2
            return value[:separators[left - 1] + 1] + CLAMP_MARKER + value[separators[-right]:]
        low, high = 2, len(separators)
        best = None
        while low <= high:
            middle = (low + high) // 2
            candidate = components(middle)
            if measure(candidate) <= limit:
                best = candidate
                low = middle + 1
            else:
                high = middle - 1
        if best is not None:
            return best
    low, high = 0, min(len(value), limit)
    best = CLAMP_MARKER
    while low <= high:
        kept = (low + high) // 2
        left = (kept + 1) // 2
        right = kept // 2
        candidate = value[:left] + CLAMP_MARKER + (value[-right:] if right else '')
        if measure(candidate) <= limit:
            best = candidate
            low = kept + 1
        else:
            high = kept - 1
    return best


def text_line(value, limit):
    """Имена с управляющими символами не могут создавать новые строки/управлять терминалом."""
    visible = ''.join(char if char.isprintable() else ascii(char)[1:-1] for char in value)
    return clamp_path(visible, limit)


def yaml_answer(data, limit):
    """Ограничиваем значения до сериализации. Список entries добавляет четыре позиции отступа на уровень.

    Измеряется всё представление поля: это ограничивает также многострочные значения и расширение escape-последовательностей.
    Большая width запрещает скрыть длинное значение переносами по пробелам вместо его сокращения.
    """
    dump = state.CTX.kernel_dump_yaml_non_atomic
    stack = [(data, 0)]
    clamped = False
    while stack:
        node, depth = stack.pop()
        for key, value in tuple(node.items()):
            if isinstance(value, str):
                available = limit - 4 * depth
                # Даже самое длинное YAML-экранирование занимает не больше десяти символов на знак.
                # Обычные строки (особенно GUI с миллионным лимитом) не сериализуются по полю для измерения.
                if len(value) * 10 + len(key) + 8 <= available:
                    continue
                measure = lambda candidate: len(dump({key: candidate}, width=10 ** 9).rstrip('\n'))
                shown = clamp_path(value, available, measure)
                clamped |= shown != value
                node[key] = shown
            elif key == 'entries':
                stack.extend((child, depth + 1) for child in value)
    if clamped:
        data['paths_clamped'] = True
    return dump(data, width=10 ** 9)
