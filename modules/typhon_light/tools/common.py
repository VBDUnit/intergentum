# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее тулов модуля: описание аргумента, разбор текстовых аргументов, флаги регулярок, оформление отказа исполнения
и финального сообщения с меткой `import` (арх §15: продукт скрипта — весь ответ тула помечен целиком)."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.tools import ToolArgument
from modules.typhon_light import flags, run, state, texts
from modules.typhon_light.lib import typhon_light as lib

MODULE = 'typhon_light'
IMPORT_KEY = 'import'
#: Глобальный ключ меты чанка «что в чанке из продукта скрипта» (письмо сессии графов 02.11; правило для всех модулей
#: исполнения кода): помеченный чанк — ровно содержимое, без оформления; оформление — в чанках без метки.
SCRIPT_OUTPUT_KEY = 'script_output'
SCRIPT_VALUE = 'value'
SCRIPT_STDOUT = 'stdout'
#: Таймаут жизни всех тулов модуля, секунды (принцип таймаутов 19.10: покрывает самый медленный честный сценарий с
#: запасом; вычисления и регулярки — «мгновенные» тулы, им 1–5 минут; верх диапазона — потому что первый запуск
#: поднимает процесс-песочницу).
DEFAULT_TIMEOUT = 300
#: Пометки меток потоков пустые (арх §7): наружу ничего не утекает, снаружи ничего не приходит.
META = {'auto_export_mark': [], 'auto_import_mark': []}
TRUE_WORDS = ('true', 'yes', '1')
FALSE_WORDS = ('false', 'no', '0')


def argument(name, ru, en, *, optional=False):
    return ToolArgument(name, 'text', {'ru': ru, 'en': en}, optional=optional)


CONTEXT_ARGUMENT = argument('context', 'зачем считаем — что хотим узнать (для сжатия больших ответов)',
                            'why this is computed — what we want to learn (used to compress large answers)', optional=True)


def parse_count(name, value, default):
    """Целое ≥ 0 из текста аргумента → `(число, None)` либо `(None, текст отказа)`."""
    if value is None or not value.strip():
        return default, None
    text = value.strip()
    if text.isdigit():
        return int(text), None
    return None, texts.text('bad_integer', name=name, value=value)


def parse_flag(name, value, default):
    if value is None or not value.strip():
        return default, None
    word = value.strip().casefold()
    if word in TRUE_WORDS:
        return True, None
    if word in FALSE_WORDS:
        return False, None
    return None, texts.text('bad_flag_value', name=name, value=value)


def parse_flags(value):
    """Список имён флагов → `(битовая маска, None)` либо `(None, текст отказа)`."""
    try:
        return flags.parse(value), None
    except flags.UnknownFlagError as error:
        return None, texts.text('bad_flags', flag=error.flag, known=', '.join(sorted(flags.FLAGS)))


def failure_text(error, *, regex=False):
    """Текст отказа исполнения для агента (арх II.7.5): остановка защитой — одна формулировка за все причины; сбой
    исполнителя — свой нейтральный текст; прочее — публичный текст библиотеки (он для агента); у регулярок ошибка
    синтаксиса шаблона — с подсказкой про `re_check_syntax`, не смешиваясь с остановкой."""
    if error.kind in run.STOPPED_KINDS:
        return texts.variant('stopped')
    if error.kind in (lib.ErrorKind.PROTOCOL_VIOLATION, lib.ErrorKind.INTERNAL):
        return texts.variant('internal')
    if regex and error.kind == lib.ErrorKind.SYNTAX:
        return error.message + '\n' + texts.variant('regex_syntax_hint')
    return with_column(error)


def with_column(error):
    """Публичный текст ошибки со строкой И колонкой, когда позиция известна (просьба владельца 06.11, как у
    TyphonHeavy): библиотека пишет впереди только «line N:», колонка — из поля позиции."""
    position = getattr(error, 'position', None)
    if position is None:
        return error.message
    prefix = f'line {position.line}: '
    rest = error.message[len(prefix):] if error.message.startswith(prefix) else error.message
    return f'line {position.line}, column {position.column}: {rest}'


def script_output(text, kind):
    """Текстовый чанк продукта скрипта с меткой `script_output` = `kind` (`value` / `stdout`): ровно содержимое."""
    chunk = TextChunk(text)
    chunk.meta.set(AREA_GLOBAL, SCRIPT_OUTPUT_KEY, kind)
    return chunk


def imported(parts):
    """Финальное сообщение тула из чанков и строк с меткой `import` (значение — имя модуля, гейт смотрит на факт)."""
    chunks = tuple(TextChunk(part) if isinstance(part, str) else part for part in parts)
    message = Message(chunks)
    message.meta.set(AREA_GLOBAL, IMPORT_KEY, MODULE)
    return message


def own_activity():
    return state.CTX.kernel_get_current_activity_atomic()
