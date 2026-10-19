# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сроки мира в модулях — секундомером ядра (заход К-2 ТЗ 2.6; вердикты архитектора В1 и В6).

Всякий срок мира (таймаут ожидания, интервал прогресса, «агент молчит N секунд») обязан стоять на паузе мира и не
обязан звать акты (тело тула без флага внешнего взаимодействия актов не зовёт). Обе вещи даёт секундомер ядра
`kernel_create_stopwatch_atomic` по грубым рабочим часам. Ручная арифметика «часы + таймаут» этого не умеет: по
монотонным часам срок идёт на паузе, по стенным — тоже, а рабочие часы актом — это переизобретение секундомера с
дырой на месте точки отсчёта.

Два правила разного уровня — вердикт В6: «в однозначных местах — «не делай так», в подозрительных — предупреждение».
- `module_work_clock_act` (ошибка): модуль читает рабочие часы актом `sys.time.work` — у рабочих часов нет другого
  применения, кроме сроков мира, а сроки мира меряет секундомер; акт в модуле — всегда ошибка.
- `module_deadline_by_hand` (подсказка): модуль читает монотонные или стенные часы актом либо складывает срок руками
  (`часы + таймаут`, `дедлайн - часы`, переменная `deadline`/`expires_at` из арифметики, квант ожидания из арифметики).
  Это подозрительно, но не всегда ошибка: срок внешнего мира (сетевой таймаут, ожидание ответа ОС) по настоящим часам
  законен — он не должен стоять на паузе. Поэтому подсказка, не запрет: смотрящий решает, мир это или внешняя среда.
"""
import ast

from tools.lint.core import AREA_MODULES, LEVEL_HINT, Rule, Violation

SRC_CLOCK = ('вердикты архитектора В1 и В6 к ТЗ 2.6 (TZ_phase2_06_basic_tools §I.2 К-2: сроки мира — секундомером ядра '
             'по грубым рабочим часам, пауза мира их замораживает) / навык tools §9, modules §8б')

#: Имена актов часов (`kernel/acts/names.py`) — литералом и константой: модули называют акты строкой либо константой.
WORK_CLOCK = ('sys.time.work', 'WORK_CLOCK_ACT_NAME')
REAL_CLOCKS = ('sys.time.monotonic', 'CLOCK_ACT_NAME', 'sys.time.now', 'WALL_CLOCK_ACT_NAME')
#: Имена переменных, которые выдают срок, посчитанный руками.
DEADLINE_WORDS = ('deadline', 'expires', 'expiry', 'until', 'due')
#: Ожидания слоя с квантом: квант из арифметики — признак «остаток срока» руками.
WAITS_WITH_TIMEOUT = ('try_wait_for', 'result_within_async')


def _names_in(node):
    """Строковые литералы и имена-константы, встречающиеся в узле (аргументы вызова, цепочка атрибутов)."""
    for sub in ast.walk(node):
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
            yield sub.value
        elif isinstance(sub, ast.Name):
            yield sub.id
        elif isinstance(sub, ast.Attribute):
            yield sub.attr


def _mentions(node, names):
    return any(name in names for name in _names_in(node))


def _check_work_clock(unit):
    out = []
    for node in ast.walk(unit.tree):
        if isinstance(node, ast.Call) and any(_mentions(arg, WORK_CLOCK) for arg in node.args):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_WORK_CLOCK, 'акт sys.time.work'))
    return out


def _is_arithmetic(node):
    return isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub))


def _target_names(target):
    for sub in ast.walk(target):
        if isinstance(sub, ast.Name):
            yield sub.id
        elif isinstance(sub, ast.Attribute):
            yield sub.attr


def _check_deadline_by_hand(unit):
    out = []
    seen = set()

    def add(node, detail):
        if node.lineno not in seen:
            seen.add(node.lineno)
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_DEADLINE_BY_HAND, detail))

    for node in ast.walk(unit.tree):
        if isinstance(node, ast.Call):
            if any(_mentions(arg, REAL_CLOCKS) for arg in node.args):
                add(node, 'настоящие часы актом: если это срок мира — секундомер ядра')
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr in WAITS_WITH_TIMEOUT and node.args \
                    and _is_arithmetic(node.args[0]):
                add(node, f'{func.attr} с квантом из арифметики: остаток срока считает секундомер')
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [name for target in targets for name in _target_names(target)]
            if _is_arithmetic(node.value) and any(word in name.casefold() for name in names for word in DEADLINE_WORDS):
                add(node, 'срок посчитан руками: секундомер ядра со сроком')
    return out


RULE_WORK_CLOCK = Rule(
    'module_work_clock_act', SRC_CLOCK, (AREA_MODULES,),
    'модуль читает рабочие часы актом sys.time.work: у рабочих часов нет применения, кроме сроков мира, а сроки мира '
    'меряет секундомер ядра kernel_create_stopwatch_atomic (пауза учтена, точка отсчёта честная, актов не нужно)',
    _check_work_clock)
RULE_DEADLINE_BY_HAND = Rule(
    'module_deadline_by_hand', SRC_CLOCK, (AREA_MODULES,),
    'срок считается руками по настоящим часам: если это срок мира (таймаут ожидания, прогресс, молчание агента) — он '
    'обязан стоять на паузе мира, то есть быть секундомером ядра kernel_create_stopwatch_atomic; по настоящим часам '
    'законен только срок внешней среды (сеть, ОС)',
    _check_deadline_by_hand, level=LEVEL_HINT)

RULES = [RULE_WORK_CLOCK, RULE_DEADLINE_BY_HAND]
