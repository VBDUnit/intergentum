# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Колея вызова функции в стиле Python (ТЗ 2.3 §2.6б): `имя(ключ="значение")`, список `[f(…), g(…)]` (Llama 3.x
pythonic), префиксы пространств имён (`functions.read_file(…)`).

Разбор — модулем `ast` без исполнения; до разбора вход ограничен по длине и глубине скобок (`ast.parse` на глубокой
вложенности роняет интерпретатор — ресерч 2.3а). Значения — `ast.literal_eval` по каждому узлу; не литерал —
исходный текст узла (вызов модели не исполняется никогда). Позиционные аргументы — ключи `#0`, `#1`, …: их
раскладывает по схеме оценка вызова."""
import ast

from modules.recognizer.detector.model import (EXPRESSION_VALUE, FAIL_NESTING, FAIL_SYNTAX, FAIL_TRUNCATED, Defect,
                                               ParseFailure)

POSITIONAL = '#'


def _guard(text, budget, max_nesting):
    depth = 0
    for ch in text:
        budget.charge()
        if ch in '([{':
            depth += 1
            if depth > max_nesting:
                raise ParseFailure(FAIL_NESTING)
        elif ch in ')]}':
            depth -= 1


def _parse(text, budget, max_nesting):
    _guard(text, budget, max_nesting)
    try:
        return ast.parse(text.strip(), mode='eval').body
    except SyntaxError as error:
        raise ParseFailure(FAIL_TRUNCATED if 'never closed' in str(error) or 'EOF' in str(error) else FAIL_SYNTAX,
                           str(error)) from None
    except (RecursionError, MemoryError, ValueError) as error:
        raise ParseFailure(FAIL_NESTING, type(error).__name__) from None


def _dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return '.'.join(reversed(parts))
    return None


def _plain(value):
    """Значение из набора вызова — того же, что даёт разбор JSON (строки, числа, логика, `None`, списки и кортежи,
    словари со строковыми ключами). `literal_eval` шире: `...`, байты, комплексные числа, множества — у вызова таких
    значений нет, это запись кода (трасса `shepherd` 09.11: `Image.new(...)` в прозе дал аргумент `Ellipsis`, и перевод
    аргумента в текст уронил обработчик ленты)."""
    if value is None or isinstance(value, (str, bool, int, float)):
        return True
    if isinstance(value, (list, tuple)):
        return all(_plain(item) for item in value)
    if isinstance(value, dict):
        return all(isinstance(key, str) and _plain(item) for key, item in value.items())
    return False


def _value(node, source, defects):
    try:
        value = ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, RecursionError, MemoryError):
        pass                                             # не литерал — как и литерал вне набора вызова
    else:
        if _plain(value):
            return value
    # Выражение вместо литерала (`read_file(path)`, `new(...)`): так пишут в коде и прозе, не в вызове — дефект, не
    # исполнять без спроса.
    if not defects:
        defects.append(Defect(EXPRESSION_VALUE))
    return ast.get_source_segment(source, node) or ''


def _call(node, source):
    if not isinstance(node, ast.Call):
        raise ParseFailure(FAIL_SYNTAX, 'не вызов')
    name = _dotted(node.func)
    if not name:
        raise ParseFailure(FAIL_SYNTAX, 'имя вызова — не имя')
    defects = []
    arguments = [(f'{POSITIONAL}{index}', _value(arg, source, defects)) for index, arg in enumerate(node.args)]
    for keyword in node.keywords:
        if keyword.arg is None:
            raise ParseFailure(FAIL_SYNTAX, '**распаковка')
        arguments.append((keyword.arg, _value(keyword.value, source, defects)))
    return name, tuple(arguments), tuple(defects)


def decode_one(text, budget, max_nesting):
    source = text.strip()
    return _call(_parse(source, budget, max_nesting), source)


def decode_many(text, budget, max_nesting):
    """Один вызов или список вызовов → список `(имя, аргументы, дефекты)`."""
    source = text.strip()
    node = _parse(source, budget, max_nesting)
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_call(item, source) for item in node.elts]
    return [_call(node, source)]


def call_end(text, start, budget, max_nesting):
    """Конец выражения вызова, начатого `имя(` в позиции `start` (открывающая скобка): баланс с учётом строк →
    позиция за `)`; оборвано — `None`."""
    depth = 0
    quote = None
    i = start
    while i < len(text):
        budget.charge()
        ch = text[i]
        if quote is not None:
            if ch == '\\':
                i += 2
                continue
            if text.startswith(quote, i):
                i += len(quote)
                quote = None
                continue
        elif text.startswith('"""', i) or text.startswith("'''", i):
            quote = text[i:i + 3]
            i += 3
            continue
        elif ch in '"\'':
            quote = ch
        elif ch in '([{':
            depth += 1
            if depth > max_nesting:
                raise ParseFailure(FAIL_NESTING)
        elif ch in ')]}':
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return None
