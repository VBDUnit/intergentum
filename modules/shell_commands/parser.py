# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""«Распознающий» разборщик строки оболочки для утверждений (арх §11 «Почему разбор свой»).

Это НЕ разборщик безопасной оболочки (`safe_shell`): там разбор исполняющий (что разобрали, то и выполнят, и обещание
честно по построению), здесь — распознающий (строку исполнит чужая оболочка по своим правилам, и что она сделает —
неизвестно). Задача скромная и честная: найти имена команд и обнаружить конструкции (конвейер, перенаправление,
подстановка, группировка, связки, переменные, фон), **не притворяясь, что понимает строку целиком**. Регулярных
выражений внутри нет (иначе синхронность утверждений потерялась бы, арх §11).

**Кавычки — обязательная часть** (арх §11): одинарные, двойные, вложенность одних в другие, экранирование внутри.
Символ-конструкция внутри кавычек — данные, а не конструкция; не учесть это значит отказывать на законных вызовах.

**Диалект.** Утверждение проверяет аргумент `command` и не видит соседнего аргумента `shell` (ядро даёт утверждению
только его значение), поэтому разбор ведётся по единым, bash-подобным правилам кавычек и экранирования (обратный слеш)
— самым распространённым. Это сознательное отступление от арх §11 «разбирать под ту оболочку, где исполнится»:
под другую оболочку (cmd, PowerShell) распознавание может отличаться, и гарантия утверждения — «форма записи по
bash-подобным правилам», а не безопасность действия (вопрос В10 в отчёте захода)."""
import dataclasses

PIPELINE = 'pipeline'
REDIRECTION = 'redirection'
SUBSTITUTION = 'substitution'
GROUPING = 'grouping'
LOGICAL = 'logical'
SEQUENCE = 'sequence'
VARIABLE = 'variable'
BACKGROUND = 'background'
#: Все распознаваемые конструкции — умолчание перечня запрещённых у «самого строгого без конструкций».
CONSTRUCTS = (PIPELINE, REDIRECTION, SUBSTITUTION, GROUPING, LOGICAL, SEQUENCE, VARIABLE, BACKGROUND)

SINGLE = "'"
DOUBLE = '"'
#: В двойных кавычках bash экранирует этим набором; вне кавычек обратный слеш экранирует любой следующий символ.
DOUBLE_ESCAPABLE = ('"', '\\', '$', '`')


@dataclasses.dataclass(frozen=True)
class Inspection:
    """Итог разбора: разобралось ли, имена команд, число звеньев цепочки, встреченные конструкции, ошибка разбора."""
    ok: bool
    command_names: tuple
    link_count: int
    constructs: frozenset
    error: dict | None = None


def _var_or_subst(s, i, n):
    """После `$` вне одинарных кавычек: `$(` — подстановка, `${`/`$имя` — переменная, иначе ничего."""
    if i + 1 >= n:
        return None
    nxt = s[i + 1]
    if nxt == '(':
        return SUBSTITUTION
    if nxt == '{' or nxt.isalnum() or nxt in '_?!@*#-':
        return VARIABLE
    return None


def _percent_var(s, i, n):
    """`%ИМЯ%` (переменная cmd): буква/`~` после `%` и закрывающий `%` недалеко — чтобы не считать `50%` переменной."""
    if i + 1 >= n or not (s[i + 1].isalpha() or s[i + 1] == '~'):
        return False
    return s.find('%', i + 1, i + 130) != -1


def inspect(line):
    """Разобрать строку наружу. Не бросает: отказ разбора (незакрытая кавычка) — тоже результат, вызывающему он нужен
    как провал утверждения с причиной, а не исключение."""
    s = line if isinstance(line, str) else ''
    names = []
    constructs = set()
    seps = 0                      # разделителей звеньев (конвейер, связки, последовательность, фон)
    expecting = True              # ждём первое слово звена — это имя команды
    in_word = False
    word = []
    word_plain = True             # слово из обычных символов (без раскрытий) — только такое годится в имя команды
    in_single = in_double = False
    subst_depth = 0               # глубина `$(…)`: её закрывающая скобка — не отдельная группировка
    quote_at = -1                 # где открыта незакрытая кавычка — для текста ошибки
    i, n = 0, len(s)

    def end_word():
        nonlocal in_word, word, word_plain, expecting
        if in_word:
            if expecting and word and word_plain:
                names.append(''.join(word))
                expecting = False
            in_word, word, word_plain = False, [], True

    def new_segment():
        nonlocal seps, expecting
        end_word()
        seps += 1
        expecting = True

    def open_word():
        nonlocal in_word, word, word_plain
        if not in_word:
            in_word, word, word_plain = True, [], True

    def taint():
        """Слово содержит раскрытие (переменную/подстановку) — командным именем оно уже не станет."""
        nonlocal word_plain
        open_word()
        word_plain = False

    while i < n:
        c = s[i]
        if in_single:
            if c == SINGLE:
                in_single = False
            elif in_word:
                word.append(c)
            i += 1
            continue
        if in_double:
            if c == DOUBLE:
                in_double = False
            elif c == '\\' and i + 1 < n and s[i + 1] in DOUBLE_ESCAPABLE:
                if in_word:
                    word.append(s[i + 1])
                i += 2
                continue
            elif c == '$':
                kind = _var_or_subst(s, i, n)
                if kind:
                    constructs.add(kind)
                    word_plain = False                 # раскрытие в двойных кавычках — слово не имя команды
            elif c == '`':
                constructs.add(SUBSTITUTION)
                word_plain = False
            elif in_word:
                word.append(c)
            i += 1
            continue
        # --- вне кавычек ---
        if c == '\\':
            if i + 1 < n:
                open_word()
                word.append(s[i + 1])
                i += 2
                continue
            i += 1
            continue
        if c == SINGLE:
            open_word()
            in_single, quote_at = True, i
            i += 1
            continue
        if c == DOUBLE:
            open_word()
            in_double, quote_at = True, i
            i += 1
            continue
        if c.isspace():
            end_word()
            i += 1
            continue
        if c == '|':
            constructs.add(LOGICAL if s[i + 1:i + 2] == '|' else PIPELINE)
            new_segment()
            i += 2 if s[i + 1:i + 2] == '|' else 1
            continue
        if c == '&':
            if s[i + 1:i + 2] == '&':
                constructs.add(LOGICAL)
                i += 2
            else:
                constructs.add(BACKGROUND)
                i += 1
            new_segment()
            continue
        if c == ';':
            constructs.add(SEQUENCE)
            new_segment()
            i += 1
            continue
        if c in '<>':
            constructs.add(REDIRECTION)
            end_word()
            i += 2 if s[i + 1:i + 2] == c else 1       # >> и << — тоже перенаправление
            continue
        if c in '({':
            constructs.add(GROUPING)
            end_word()
            expecting = True                           # внутри группировки первое слово — тоже имя команды
            i += 1
            continue
        if c == ')' and subst_depth > 0:
            subst_depth -= 1                           # закрытие `$(…)`, не группировка
            end_word()
            i += 1
            continue
        if c in ')}':
            constructs.add(GROUPING)
            end_word()
            i += 1
            continue
        if c == '$':
            kind = _var_or_subst(s, i, n)
            if kind:
                constructs.add(kind)
            if kind == SUBSTITUTION:                    # `$(` — проглотить скобку, внутри ждём имя команды
                subst_depth += 1
                end_word()
                expecting = True
                i += 2
                continue
            taint()                                     # `$VAR`/`${…}` — не имя команды
            if kind == VARIABLE and s[i + 1:i + 2] == '{':
                close = s.find('}', i + 2)              # проглотить `${…}` целиком, скобка — не группировка
                i = close + 1 if close != -1 else i + 2
                continue
            i += 1
            continue
        if c == '`':
            constructs.add(SUBSTITUTION)
            i += 1
            continue
        if c == '%' and _percent_var(s, i, n):
            constructs.add(VARIABLE)
            taint()
            i += 1
            continue
        open_word()
        word.append(c)
        i += 1

    if in_single or in_double:
        return Inspection(False, tuple(names), 0, frozenset(constructs),
                          {'text': f'незакрытая кавычка (открыта в позиции {quote_at + 1})', 'pos': quote_at})
    end_word()
    link_count = (seps + 1) if s.strip() else 0
    return Inspection(True, tuple(names), link_count, frozenset(constructs), None)
