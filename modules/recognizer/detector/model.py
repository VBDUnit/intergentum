# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Данные детектора (ТЗ 2.3 §2.5): участок текста, дефект починки, разобранный вызов, потуга, отчёт; бюджет в шагах.

Всё неизменяемое: детектор собирается в `init` и читается из обработчиков без замков. Бюджет — счётчик шагов, не
часы: на одном тексте исход всегда один (обрыв по времени ломал бы детерминизм)."""
import dataclasses

# --- зоны текста (ТЗ §2.5, концепт «Форматы») ---
ZONE_PLAIN = 'plain'
ZONE_THINKING_OPEN = 'thinking_open'            # рассуждение не закрыто: вызов — настоящий, исполнить с замечанием
ZONE_THINKING_CLOSED = 'thinking_closed'        # закрытое рассуждение: пересказ — не кандидат (ТЗ контракта §2.3)
ZONE_QUOTE = 'quote'                            # цитата markdown `>` — спросить
ZONE_FENCE = 'fence'                            # блок кода с чем-то ещё, кроме вызова — фрагмент программы: спросить
ZONE_FENCE_WRAPPER = 'fence_wrapper'            # блок кода, внутри которого ровно один вызов, — обёртка (вердикт Р24)

# --- виды дефектов: имя вида — ключ таблицы штрафов `[detector.penalties]` ---
FENCE = 'fence'
TRAILING_COMMA = 'trailing_comma'
PYTHON_LITERALS = 'python_literals'             # True/False/None, одинарные кавычки, ключи без кавычек — один дефект
COMMENTS = 'comments'
DOUBLE_SERIALIZED = 'double_serialized'
FOREIGN_MARKER = 'foreign_marker'
FOREIGN_ARGUMENTS = 'foreign_arguments'         # аргументы XML-вызова записаны по другому XML-формату (решение 02.11)
CLOSED_BRACKETS = 'closed_brackets'             # закрыты скобки после законченных значений
MISSING_OPEN = 'missing_open'                   # `<function=` без `<tool_call>`
MISSING_CLOSE_TAG = 'missing_close_tag'         # незакрытый `</parameter>` / закрывающий маркер
TRAILING_TEXT = 'trailing_text'                 # текст после полного значения внутри маркера
IN_THINKING = 'in_thinking'
CONTROL_IN_STRING = 'control_in_string'         # настоящий перевод строки внутри строки JSON
BAD_ESCAPE = 'bad_escape'
LOST_BRACKETS = 'lost_brackets'                 # пропавшие `<` у XML — не выше «спросить»
GLUED_ARGUMENTS = 'glued_arguments'
YAML_INDENT = 'yaml_indent'
PYTHON_IN_MARKER = 'python_in_marker'
EXPRESSION_VALUE = 'expression_value'           # значение аргумента — выражение, не литерал (`read_file(path)`)

# --- дефекты сопоставления с тулом (оценка вызова, ТЗ §2.6): та же таблица штрафов ---
NAME_NORMALIZED = 'name_normalized'             # регистр, `-`/`_`, camelCase, префикс пространства имён, хвост `:N`
NAME_TYPO = 'name_typo'                         # одна буква: пропущена, лишняя, заменена или переставлена с соседней
NAME_TOKENS = 'name_tokens'                     # те же слова имени в другом порядке или одно слово другое
NAME_FAR = 'name_far'                           # дальше — по расстоянию правки (множитель ещё и по доле совпадения)
ARG_RENAMED_TOKENS = 'arg_renamed_tokens'       # `file_path` вместо `path`: слова имени аргумента вложены одно в другое
ARG_RENAMED_EDIT = 'arg_renamed_edit'           # имя аргумента — с опечаткой
ARG_POSITIONAL = 'arg_positional'               # позиционный аргумент разложен по схеме
ARG_MISSING = 'arg_missing'                     # обязательного аргумента нет
ARG_UNKNOWN = 'arg_unknown'                     # аргумента, которого у тула нет

#: Все виды дефектов — ключи таблицы штрафов `[detector.penalties]` настроек модуля; таблица обязана назвать каждый
#: (множители — настройка, не код: арх модуля §13, стартовые — справочный блок §3.5).
DEFECT_KINDS = (
    FENCE, TRAILING_COMMA, PYTHON_LITERALS, COMMENTS, DOUBLE_SERIALIZED, FOREIGN_MARKER, FOREIGN_ARGUMENTS,
    CLOSED_BRACKETS, MISSING_OPEN,
    MISSING_CLOSE_TAG, TRAILING_TEXT, IN_THINKING, CONTROL_IN_STRING, BAD_ESCAPE, LOST_BRACKETS, GLUED_ARGUMENTS,
    YAML_INDENT, PYTHON_IN_MARKER, EXPRESSION_VALUE,
    NAME_NORMALIZED, NAME_TYPO, NAME_TOKENS, NAME_FAR, ARG_RENAMED_TOKENS, ARG_RENAMED_EDIT, ARG_POSITIONAL, ARG_MISSING,
    ARG_UNKNOWN,
)

# --- причины потуги без разбора ---
FAIL_TRUNCATED = 'truncated'                    # обрыв внутри строки: не чинится никогда
FAIL_SYNTAX = 'syntax'
FAIL_BUDGET = 'budget'
FAIL_NESTING = 'nesting'
FAIL_NO_NAME = 'no_name'


class ParseFailure(Exception):
    """Участок не разобран; `reason` — одна из `FAIL_*`."""

    def __init__(self, reason, detail=''):
        super().__init__(f'{reason}: {detail}' if detail else reason)
        self.reason = reason
        self.detail = detail


class StepBudget:
    """Счётчик шагов разбора: на участок и на сообщение. Исчерпан — `ParseFailure(FAIL_BUDGET)`."""

    __slots__ = ('left',)

    def __init__(self, steps):
        self.left = steps

    def charge(self, steps=1):
        self.left -= steps
        if self.left < 0:
            raise ParseFailure(FAIL_BUDGET)


@dataclasses.dataclass(frozen=True)
class Defect:
    kind: str
    detail: str = ''


@dataclasses.dataclass(frozen=True)
class Segment:
    """Текстовый чанк сообщения: номер чанка, текст, метка поля от инференса (`inference.field`) или `None`."""
    index: int
    text: str
    field: str | None = None
    call_id: str | None = None


@dataclasses.dataclass(frozen=True)
class DecodedCall:
    """Разобранный вызов: имя как написала модель, аргументы парами (значения — строки или структуры модели),
    дефекты разбора, где лежит (чанк, спан), зона, надёжность маркера (`None` — без маркера), id вызова от инференса,
    колея и маркер — для образца правильного вызова в формате модели (вердикт Р23)."""
    name: str
    arguments: tuple
    defects: tuple
    segment: int
    span: tuple
    zone: str
    reliability: str | None = None
    call_id: str | None = None
    track: str | None = None                    # колея разбора (`json`, `python`, `xml`, `xml_function`, `yaml`, …)
    marker: tuple | None = None                 # маркер локализатора: (открывающий, закрывающий или '')
    glue: str | None = None                     # маркер открытия значения у формата пар: склейка — по схеме тула
    #: Текст того же сегмента после вызова колеи без терминатора (`tool: <имя>`), не вошедший ни в один аргумент и не
    #: являющийся следующим вызовом или маркером размышления (ТЗ контракта вызова §1): непустой — вызов не исполняется.
    unaccounted: str = ''


@dataclasses.dataclass(frozen=True)
class Attempt:
    """Потуга: маркер вызова есть, разобрать нельзя."""
    segment: int
    span: tuple
    reason: str
    reliability: str | None = None


@dataclasses.dataclass(frozen=True)
class Report:
    calls: tuple = ()
    attempts: tuple = ()
