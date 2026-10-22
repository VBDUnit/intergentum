# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Слой 7 — набор инструкций байткода TyphonRegex (между компилятором и матчером-ВМ).

Компилятор переводит AST в линейную программу из этих инструкций; матчер-ВМ (следующая ступень) их
исполняет с явным стеком бэктрекинга, беря серотонин за каждый шаг.

Инструкция — список `[OP, арг, ...]` (список, а не кортеж, чтобы компилятор мог докручивать цели
переходов задним числом — backpatching forward-переходов). Программа — это `Program`:
  code         — список инструкций;
  ngroups      — число захватывающих групп (массив захватов = 2*(ngroups+1): слот 0/1 — всё
                 совпадение, слоты 2k/2k+1 — границы группы k);
  ncounters    — число счётчиков-регистров (для ограниченных повторов {n,m}); у вложенных
                 подпрограмм — свой набор;
  group_names  — имя → номер (для отчёта об именованных захватах наружу).

ОПИСАНИЕ ИНСТРУКЦИЙ (sp — позиция в строке, pc — указатель инструкции):
  потребляющие вход:
    [CHAR, ch]            — если s[sp]==ch: sp+=1; иначе откат
    [ANY]                 — любой символ (с учётом флага DOTALL для перевода строки)
    [CLASS, neg, items]   — символ принадлежит классу (с учётом neg); items как из парсера
    [BACKREF, gi]         — совпасть с текстом, ранее захваченным группой gi
  управление потоком (создают/не создают точки отката):
    [JMP, t]              — pc=t
    [SPLIT, t1, t2]       — попробовать t1; t2 — на откат (создаёт точку отката)
    [MATCH]               — всё совпадение успешно (а в подпрограмме — успех ассерции)
  захваты:
    [SAVE, slot]          — captures[slot]=sp (откатывается при бэктрекинге)
  нулевой ширины:
    [ASSERT, kind]        — якорь: line_start/line_end/word_boundary/not_word_boundary/
                            string_start/string_end
    [LOOK, behind, neg, subprog]  — окружение: запустить subprog от sp (вперёд/назад), zero-width
    [ATOMIC, subprog]     — атомарная группа/притяжательный повтор: матч subprog и «запереть»
                            (без отката внутрь)
    [COND, gi, t_no]      — если группа gi участвовала: дальше (ветка yes); иначе pc=t_no
  счётчики ограниченных повторов (регистр r — часть состояния, откатывается):
    [ZERO, r]             — r=0
    [INC, r]              — r+=1
    [CMPLT, r, val, t]    — если r<val: pc=t
    [CMPGE, r, val, t]    — если r>=val: pc=t
  защита от пустого цикла (регистр r хранит sp — тоже часть состояния):
    [MARK, r]             — r=sp (запомнить позицию на входе в итерацию)
    [PROGRESS, r, t]      — если sp==r (итерация не сдвинулась): pc=t (прервать цикл)
    [SETLAST, g]          — пометить g как последнюю закрытую группу (для m.lastindex); откатывается
"""

from collections import namedtuple

# потребляющие вход
CHAR = "char"
ANY = "any"
CLASS = "class"
BACKREF = "backref"
# поток
JMP = "jmp"
SPLIT = "split"
MATCH = "match"
# захваты
SAVE = "save"
# нулевой ширины
ASSERT = "assert"
LOOK = "look"
ATOMIC = "atomic"
COND = "cond"
# счётчики и защита от пустого цикла
ZERO = "zero"
INC = "inc"
CMPLT = "cmplt"
CMPGE = "cmpge"
MARK = "mark"
PROGRESS = "progress"
SETLAST = "setlast"
CALL = "call"          # [CALL, ref] — войти в подпрограмму subprograms[ref] ОТМАТЫВАЕМО (рекурсия по
                       #   номеру/имени): кладёт кадр возврата, её MATCH делает RET; см. CALL/MATCH в vm


# subprograms — ОБЩИЙ на всю компиляцию словарь {номер_ссылки → Program}; None у нерекурсивных.
# Главная программа и все подпрограммы держат ССЫЛКУ на один и тот же словарь, поэтому подпрограмма
# может позвать ref 0 (весь паттерн) или свой номер — самоссылка = рекурсия (см. CALL в vm).
Program = namedtuple("Program", ("code", "ngroups", "ncounters", "group_names", "subprograms"),
                     defaults=(None,))


def disasm(program, _depth=0):
    """Программа → список строк «индекс: op аргы» для тестов и отладки. Подпрограммы (LOOK/ATOMIC)
    разворачиваются с отступом."""
    lines = []
    pad = "    " * _depth
    code = program.code if isinstance(program, Program) else program
    for i, instr in enumerate(code):
        op = instr[0]
        if op in (LOOK, ATOMIC):
            sub = next(a for a in instr[1:] if isinstance(a, Program))   # подпрограмма по типу
            head = [a for a in instr[1:] if not isinstance(a, Program)]  # behind/negate/width
            args = " ".join(map(_fmt, head))
            lines.append("%s%d: %s %s[" % (pad, i, op, (args + " ") if args else ""))
            lines.extend(disasm(sub, _depth + 1))
            lines.append("%s]" % pad)
        else:
            args = " ".join(_fmt(a) for a in instr[1:])
            lines.append(("%s%d: %s %s" % (pad, i, op, args)).rstrip())
    return lines


def _fmt(a):
    return repr(a) if isinstance(a, (str, tuple)) else str(a)
