# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Каталог сообщений (ТЗ §9.1).

Единственное место, где живут строки, уходящие наружу. Ни одной строки мимо
этого файла: проверка §0.3 выполнима только если её можно провести чтением
одного файла целиком.

Правила письма (§9.4, §0.3, §9.7):
  - природа движка не называется: для модели это оболочка Linux с запретами;
  - замена формулируется как замена: "replace X with Y", а не "Y is required";
  - из текста обязан следовать следующий шаг; "try again" - провал проверки;
  - перечень допустимого добавляется там, где диалект наш и догадаться нельзя;
  - данные внутрь текста не вкладываются (§9.7);
  - только английский (§9.5).

Подстановки - параметрами, не склейкой (§9.1).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class MessageId(str, Enum):
    """Идентификатор сообщения. Счётчики §9.2 ведутся по этим ключам."""

    # --- лексика: незавершённое -------------------------------------------
    UNTERMINATED_QUOTE = "unterminated_quote"
    UNTERMINATED_SUBSTITUTION = "unterminated_substitution"
    TRAILING_CONTINUATION = "trailing_continuation"

    # --- лексика: заблокированные конструкции ------------------------------
    BLOCKED_BACKTICK = "blocked_backtick"
    BLOCKED_BACKGROUND = "blocked_background"
    BLOCKED_HEREDOC = "blocked_heredoc"
    BLOCKED_SUBSHELL = "blocked_subshell"
    BLOCKED_ARITHMETIC = "blocked_arithmetic"
    BLOCKED_BRACE_GROUP = "blocked_brace_group"
    BLOCKED_BRACE_EXPANSION = "blocked_brace_expansion"
    BLOCKED_PARAM_DEFAULT = "blocked_param_default"
    BLOCKED_TILDE = "blocked_tilde"
    BLOCKED_PROCESS_SUBSTITUTION = "blocked_process_substitution"
    BLOCKED_KEYWORD = "blocked_keyword"

    # --- лексика: форма ----------------------------------------------------
    BAD_VARIABLE_NAME = "bad_variable_name"
    UNSUPPORTED_DESCRIPTOR = "unsupported_descriptor"

    # --- ограничители (§5) -------------------------------------------------
    LIMIT_INPUT_LENGTH = "limit_input_length"
    LIMIT_WORD_LENGTH = "limit_word_length"
    LIMIT_NESTING_DEPTH = "limit_nesting_depth"
    LIMIT_PIPELINE_LINKS = "limit_pipeline_links"
    LIMIT_COMMAND_COUNT = "limit_command_count"

    # --- строение строки ---------------------------------------------------
    MISSING_COMMAND_BEFORE = "missing_command_before"
    MISSING_COMMAND_AFTER = "missing_command_after"
    MISSING_REDIRECT_TARGET = "missing_redirect_target"
    ASSIGNMENT_IN_PIPELINE = "assignment_in_pipeline"
    ASSIGNMENT_WITH_REDIRECT = "assignment_with_redirect"
    ASSIGNMENT_PREFIX = "assignment_prefix"
    EMPTY_COMMAND_NAME = "empty_command_name"
    DUPLICATE_REDIRECT = "duplicate_redirect"

    # --- поиск имени (§4.3) ------------------------------------------------
    COMMAND_NOT_AVAILABLE = "command_not_available"
    COMMAND_NOT_ALLOWED = "command_not_allowed"

    # --- флаги (ЧАСТЬ 8) ---------------------------------------------------
    UNKNOWN_FLAG = "unknown_flag"
    FLAG_NEEDS_VALUE = "flag_needs_value"
    FLAG_TAKES_NO_VALUE = "flag_takes_no_value"
    FLAG_REPEATED = "flag_repeated"

    # --- раскрытия (§2.6, §2.7) --------------------------------------------
    UNDEFINED_VARIABLE = "undefined_variable"
    SUBSTITUTION_NEEDS_TEXT = "substitution_needs_text"
    LIMIT_EXPANSION_SIZE = "limit_expansion_size"

    # --- служебные механизмы (§3.14) ---------------------------------------
    NO_WRITER = "no_writer"
    NO_READER = "no_reader"
    NO_LISTER = "no_lister"

    # --- исполнение --------------------------------------------------------
    CANCELLED = "cancelled"
    COMMAND_FAILED = "command_failed"
    TOO_MANY_ARGUMENTS = "too_many_arguments"


class Severity(str, Enum):
    """Род отказа разбора.

    INCOMPLETE выделен отдельно (§2.2): вызывающий вправе дособрать строку и
    позвать снова. Прочее дособиранием не лечится.
    """

    INCOMPLETE = "incomplete"
    INVALID = "invalid"
    LIMIT = "limit"


@dataclass(frozen=True)
class Message:
    template: str
    severity: Severity


# Тексты. Английский - §9.5. Читаются целиком глазами - в этом весь смысл файла.
CATALOG: dict[MessageId, Message] = {
    MessageId.UNTERMINATED_QUOTE: Message(
        "A {quote} quote opened at line {line}, column {column} is never closed. "
        "Add a matching {quote} at the end of the text it opens.",
        Severity.INCOMPLETE,
    ),
    MessageId.UNTERMINATED_SUBSTITUTION: Message(
        "A command substitution opened at line {line}, column {column} is never "
        "closed. Add the matching ) that ends it.",
        Severity.INCOMPLETE,
    ),
    MessageId.TRAILING_CONTINUATION: Message(
        "The input ends with a line continuation, so a following line is expected. "
        "Either add that line, or remove the trailing backslash.",
        Severity.INCOMPLETE,
    ),
    MessageId.BLOCKED_BACKTICK: Message(
        "Backticks are blocked here. Replace `command` with $(command).",
        Severity.INVALID,
    ),
    MessageId.BLOCKED_BACKGROUND: Message(
        "Running in the background with & is blocked here. Remove the & and run "
        "the command in the foreground; use && if a second command should follow.",
        Severity.INVALID,
    ),
    MessageId.BLOCKED_HEREDOC: Message(
        "Here-documents are blocked here. Replace << with a file redirection using "
        "< , or pass the text as a quoted argument.",
        Severity.INVALID,
    ),
    MessageId.BLOCKED_SUBSHELL: Message(
        "Grouping with ( ) is blocked here. Write the commands one after another, "
        "separated by ; or by newlines.",
        Severity.INVALID,
    ),
    # ⚠ Отдельно от группировки команд. `$(( ))` - вычисление, и совет «пиши
    # команды через точку с запятой» к нему неприменим: разделять там нечего.
    # Тот же класс, что флаг `-delete`, названный `-d`: отказ верен по
    # существу, но говорит не о том, что написали.
    #
    # Следующий шаг здесь - получить числа командами и посчитать по их выводу.
    # Это выполнимо и именно так и делают.
    MessageId.BLOCKED_ARITHMETIC: Message(
        "Arithmetic with $(( )) is blocked here. Get the numbers with commands "
        "and work out the result from their output.",
        Severity.INVALID,
    ),
    MessageId.BLOCKED_BRACE_GROUP: Message(
        "Grouping with {{ }} is blocked here. Write the commands one after another, "
        "separated by ; or by newlines.",
        Severity.INVALID,
    ),
    MessageId.BLOCKED_BRACE_EXPANSION: Message(
        "Brace expansion is blocked here. Replace {{a,b}} with the separate values "
        "written out in full.",
        Severity.INVALID,
    ),
    MessageId.BLOCKED_PARAM_DEFAULT: Message(
        "Default values in ${{name:-value}} are blocked here. Replace it with "
        "${{name}} and set the variable beforehand.",
        Severity.INVALID,
    ),
    MessageId.BLOCKED_TILDE: Message(
        "A leading ~ is blocked here. Replace ~ with the path written out in full.",
        Severity.INVALID,
    ),
    MessageId.BLOCKED_PROCESS_SUBSTITUTION: Message(
        "Process substitution is blocked here. Replace <(command) with a pipeline "
        "using | , or write the output to a file first.",
        Severity.INVALID,
    ),
    MessageId.BLOCKED_KEYWORD: Message(
        "`{keyword}` is blocked here. Only what is listed is allowed: write the "
        "steps out as separate commands.",
        Severity.INVALID,
    ),
    MessageId.BAD_VARIABLE_NAME: Message(
        "The variable reference at line {line}, column {column} is not a valid name. "
        "Replace it with $name, where name starts with a letter or underscore.",
        Severity.INVALID,
    ),
    MessageId.UNSUPPORTED_DESCRIPTOR: Message(
        "Redirecting stream {descriptor} is blocked here. Replace it with > for "
        "output, 2> for errors, or &> for both.",
        Severity.INVALID,
    ),
    MessageId.LIMIT_INPUT_LENGTH: Message(
        "The input is longer than the {limit} character limit. Split it into "
        "separate, shorter commands.",
        Severity.LIMIT,
    ),
    MessageId.LIMIT_WORD_LENGTH: Message(
        "A single word starting at line {line}, column {column} is longer than the "
        "{limit} character limit. Split it, or read the value from a file instead.",
        Severity.LIMIT,
    ),
    MessageId.LIMIT_NESTING_DEPTH: Message(
        "Substitutions at line {line}, column {column} are nested deeper than the "
        "limit of {limit}. Rewrite them as separate commands, one result at a time.",
        Severity.LIMIT,
    ),
    MessageId.LIMIT_PIPELINE_LINKS: Message(
        "The pipeline at line {line}, column {column} has more than {limit} stages. "
        "Split it into shorter pipelines and pass the result through a file.",
        Severity.LIMIT,
    ),
    MessageId.LIMIT_COMMAND_COUNT: Message(
        "The input holds more than {limit} commands. Split it into several "
        "separate inputs.",
        Severity.LIMIT,
    ),
    MessageId.MISSING_COMMAND_BEFORE: Message(
        "The {operator} at line {line}, column {column} has no command before it. "
        "Add the command that produces the input, or remove the {operator}.",
        Severity.INVALID,
    ),
    MessageId.MISSING_COMMAND_AFTER: Message(
        "The {operator} at line {line}, column {column} has no command after it. "
        "Add the command that should follow, or remove the {operator}.",
        Severity.INCOMPLETE,
    ),
    MessageId.MISSING_REDIRECT_TARGET: Message(
        "The {operator} at line {line}, column {column} has no target after it. "
        "Add the name to redirect to.",
        Severity.INCOMPLETE,
    ),
    MessageId.ASSIGNMENT_IN_PIPELINE: Message(
        "An assignment cannot be part of a pipeline, because it produces no output. "
        "Move `{name}=` to its own command, before the pipeline, and separate them "
        "with ; or a newline.",
        Severity.INVALID,
    ),
    MessageId.ASSIGNMENT_WITH_REDIRECT: Message(
        "An assignment cannot be redirected, because it produces no output. "
        "Move `{name}=` to its own command, and redirect the command that uses it.",
        Severity.INVALID,
    ),
    MessageId.ASSIGNMENT_PREFIX: Message(
        "Setting `{name}` in front of a command is blocked here. Replace "
        "`{name}=... {command} ...` with `{name}=...` as its own command, followed "
        "by ; or a newline, then the command. The value stays set until the input "
        "ends.",
        Severity.INVALID,
    ),
    MessageId.EMPTY_COMMAND_NAME: Message(
        "The command at line {line}, column {column} has an empty name. "
        "Write the command name before its arguments.",
        Severity.INVALID,
    ),
    MessageId.DUPLICATE_REDIRECT: Message(
        "The command at line {line}, column {column} redirects the same stream "
        "twice. Keep one redirection per stream and remove the other.",
        Severity.INVALID,
    ),
    # §4.3: два отказа, и разница в них намеренная.
    #
    # NOT_AVAILABLE - имени нет вовсе: опечатка либо память о настоящей
    # оболочке, и править надо ИМЯ. Слово "blocked" здесь было бы вредным
    # (§0.3): автор опечатки пошёл бы искать несуществующее ограничение.
    #
    # NOT_ALLOWED - имя есть, но в этом прогоне не объявлено, и править надо
    # ПОДХОД. Текст обязан вести к исправлению: сказать, что команда не входит
    # в объявленные для этого прогона, - тогда понятно, что забыли объявить,
    # а не что команды не существует.
    #
    # ⚠ Оба перечисляют доступное, а НЕ отсылают к `help`. Своих команд движок
    # не заводит (§4.6), значит `help` может быть не зарегистрирована - и тогда
    # отказ вёл бы к команде, которой нет, а модель получила бы второй такой же
    # отказ. Это петля, которую §9.4 запрещает прямо.
    MessageId.COMMAND_NOT_AVAILABLE: Message(
        "There is no command named `{name}`. Replace it with one of the commands "
        "available here: {allowed}.",
        Severity.INVALID,
    ),
    MessageId.COMMAND_NOT_ALLOWED: Message(
        "`{name}` is not among the commands enabled for this session. Replace it "
        "with one of: {allowed}.",
        Severity.INVALID,
    ),
    MessageId.UNKNOWN_FLAG: Message(
        "`{name}` does not take the flag {flag}. Replace it with one of the flags "
        "it does take: {supported}.",
        Severity.INVALID,
    ),
    MessageId.FLAG_NEEDS_VALUE: Message(
        "The flag {flag} needs a value after it. Replace {flag} with "
        "{flag} followed by the value.",
        Severity.INVALID,
    ),
    MessageId.FLAG_TAKES_NO_VALUE: Message(
        "The flag {flag} takes no value. Replace {flag}={value} with {flag} on "
        "its own.",
        Severity.INVALID,
    ),
    MessageId.FLAG_REPEATED: Message(
        "The flag {flag} is given more than once. Keep one of them and remove "
        "the rest.",
        Severity.INVALID,
    ),
    # §2.7: в настоящей оболочке неопределённая переменная тихо становится
    # пустотой. Здесь - отказ, и расхождение намеренное: пустота даёт неверный
    # результат, который принимают за верный.
    MessageId.UNDEFINED_VARIABLE: Message(
        "The variable {reference} has no value here. Set it with {name}=value "
        "before this command, or replace {reference} with the value itself.",
        Severity.INVALID,
    ),
    MessageId.SUBSTITUTION_NEEDS_TEXT: Message(
        "The output of `{name}` inside $( ) is not text, so it cannot be "
        "placed into a command line. Write the output to a file instead, or "
        "use a command whose output is text.",
        Severity.INVALID,
    ),
    MessageId.LIMIT_EXPANSION_SIZE: Message(
        "The arguments of `{name}` grew past the {limit} byte limit once expanded. "
        "Replace the expansion with fewer or smaller values.",
        Severity.LIMIT,
    ),
    # §6.3: диагностика называет СТЫК, а не одно звено. Одного получателя мало -
    # агент правил бы его, а виноват источник; одного источника мало - неясно,
    # кому он не подошёл.
    # §3.14: служебные механизмы - обычные команды. Не зарегистрированы -
    # соответствующий синтаксис отказывает, а движок продолжает работать.
    MessageId.NO_WRITER: Message(
        "Redirecting to a name is not available here. Replace {operator} with a "
        "command that stores the output.",
        Severity.INVALID,
    ),
    MessageId.NO_READER: Message(
        "Reading from a name is not available here. Replace < with a command that "
        "produces the input.",
        Severity.INVALID,
    ),
    MessageId.NO_LISTER: Message(
        "Patterns like {pattern} cannot be expanded here. Replace it with the "
        "names written out in full.",
        Severity.INVALID,
    ),
    # ⚠ Единственное место каталога, где следующий шаг - повторить. Обычно это
    # признак плохого текста (§9.4), но отмена не ошибка модели: работу
    # остановили снаружи, писать было нечего иначе, и повтор здесь - именно то
    # осмысленное действие, которого проверка §9.4 требует.
    # ⚠ Без этого текста сбой команды уходил наружу голым кодом 125: пустой
    # вывод, пустая диагностика. Снаружи это неотличимо от «команда отработала
    # и ничего не нашла» - тихий неверный результат, худший из исходов.
    MessageId.COMMAND_FAILED: Message(
        "`{name}` could not complete. Check its arguments against `{name} --help`, "
        "or narrow what it works on.",
        Severity.INVALID,
    ),
    MessageId.TOO_MANY_ARGUMENTS: Message(
        "`{name}` takes {expected} arguments, but {given} were given. Remove the "
        "extra ones, or pipe the input in with | instead of naming it.",
        Severity.INVALID,
    ),
    MessageId.CANCELLED: Message(
        "The work was stopped before it finished. Nothing it started was left "
        "running; run it again if the result is still needed.",
        Severity.INVALID,
    ),
}


@dataclass
class Counters:
    """Счётчики §9.2.

    Три измерения, и третье легко не сделать, потому что первые два выглядят
    достаточными. Не достаточны:

      частота          сколько раз сработало сообщение;
      повторы подряд   признак ПЕТЛИ, а не частоты события. Текст, после
                       которого модель повторяет то же самое, провалил
                       проверку §9.4, и увидеть это можно только так;
      имена            какие несуществующие команды звали.

    ⚠ Первые два говорят о КАЧЕСТВЕ ТЕКСТОВ, третье - о СОСТАВЕ КОМАНД. Без
    него испытание покажет «недоступна сработала четыреста раз» и не покажет,
    что триста из них - одно и то же незарегистрированное имя, которого мы
    просто не написали.

    Инкремент делает слой над разбором, а не сама функция разбора (§9.2):
    чистота разбора этим и держится.
    """

    max_name_length: int = 64
    max_distinct_names: int = 256

    fired: dict[str, int] = field(default_factory=dict)
    repeats: dict[str, int] = field(default_factory=dict)
    unknown_names: dict[str, int] = field(default_factory=dict)
    unknown_names_dropped: int = 0
    _last: str | None = None

    def note(self, message_id: MessageId) -> None:
        key = message_id.value
        self.fired[key] = self.fired.get(key, 0) + 1
        if self._last == key:
            self.repeats[key] = self.repeats.get(key, 0) + 1
        self._last = key

    def note_unknown_name(self, name: str) -> None:
        """Запомнить имя, которого нет в словаре.

        ⚠ Имя берётся ИЗ СТРОКИ, то есть из недоверенного источника. Пределы -
        не формальность: без них счётчик, заведённый ради наблюдения, сам
        станет способом съесть память.
        """
        if len(name) > self.max_name_length:
            self.unknown_names_dropped += 1
            return
        if name not in self.unknown_names:
            if len(self.unknown_names) >= self.max_distinct_names:
                self.unknown_names_dropped += 1
                return
        self.unknown_names[name] = self.unknown_names.get(name, 0) + 1

    def start_run(self) -> None:
        """Начало прогона.

        ⚠ Цепочка повторов здесь НЕ обрывается, вопреки буквальной
        формулировке §9.2 «повтор подряд в одном прогоне».

        Внутри одного прогона повтора быть не может: отказ движка обрывает
        прогон целиком (§6.5), значит отказ на прогон ровно один. Петля, ради
        которой измерение и заведено, выглядит иначе: агент получил отказ,
        написал НОВУЮ строку - новый прогон - и получил тот же отказ. Оборви
        цепочку на границе прогонов, и петля станет невидимой ровно тогда,
        когда она есть.

        Метод оставлен как место, где такое решение будет заметно, если
        поведение однажды понадобится изменить.
        """

    def drain(self) -> dict:
        """Отдать дельту и обнулить: §9.2 требует отдавать с каждым ответом.

        Цепочка повторов переживает выдачу по той же причине: она про
        поведение агента, а не про порцию телеметрии.
        """
        delta = {
            "fired": dict(self.fired),
            "repeats": dict(self.repeats),
            "unknown_names": dict(self.unknown_names),
            "unknown_names_dropped": self.unknown_names_dropped,
        }
        self.fired.clear()
        self.repeats.clear()
        self.unknown_names.clear()
        self.unknown_names_dropped = 0
        return delta


def render(message_id: MessageId, **params: object) -> str:
    """Собрать текст. Подстановки параметрами, не склейкой (§9.1)."""
    return CATALOG[message_id].template.format(**params)


def severity_of(message_id: MessageId) -> Severity:
    return CATALOG[message_id].severity
