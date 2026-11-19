# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`calculate` (арх §7, семья вычислений): посчитать выражение или выполнить короткий алгоритм на Typhon.

Вывод `print` идёт в ленту тула по мере работы — сообщениями с меткой `import`; в конце дублируется в финальное
сообщение отдельным блоком с потолком `[limits].max_console_chars` (лента тула умирает с активностью, наружу уезжает
только ответ). Значение: строка — текстом, байты — бинарным чанком (`bin`, подсказки типа нет), кортеж — поэлементно
по порядку (арх §6). Метка `script_output` (письмо сессии графов 02.11): значение без байтов — одним чанком `value`
(кортеж — элементы через перевод строки; CANON-QUESTION: арх §6 говорит «каждый элемент отдельно» — правило письма
расходится с ним только числом чанков, текст агенту тот же), вывод `print` в ответе — чанком `stdout`; заголовки,
пометка обрезки и напоминание — отдельными чанками без метки. К каждому ответу — короткое напоминание «здесь разрешена только часть Python» из банка вариантов. Остатка запаса в
ответе нет ни числом, ни словами (арх §7).

`inputs` — YAML-словарь «имя: значение» (письмо сессии графов 02.11; арх §7): разбирается дверью YAML ядра
(`kernel_load_yaml_non_atomic`, схема `core`), ключи становятся переменными кода; не YAML, не словарь, ключ — не имя
переменной → отказ текстом агенту, код не запускается. Описание с промптом языка библиотеки собирается в `init` (`build_descriptor`)."""
import keyword

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from modules.typhon_light import run, state, texts
from modules.typhon_light.lib import typhon_light as lib
from modules.typhon_light.tools.common import (CONTEXT_ARGUMENT, DEFAULT_TIMEOUT, IMPORT_KEY, META, MODULE,
                                               SCRIPT_STDOUT, SCRIPT_VALUE, argument, failure_text, imported,
                                               own_activity, script_output)

NAME = 'calculate'


def _flat(value):
    """Элементы значения по порядку: кортеж (и вложенный) — поэлементно, прочее — само значение."""
    if isinstance(value, tuple):
        for item in value:
            yield from _flat(item)
    else:
        yield value


def _item_text(item):
    return item if isinstance(item, str) else repr(item)


def _value_parts(value):
    """Значение → части ответа. Без байтов — ОДИН чанк `script_output = value`: строка как есть, иное — `repr`,
    кортеж — элементы через перевод строки (кортеж из строк `(кому, что)` ложится в правило узла графа само; агент
    видит тот же текст, что прежде давали отдельные чанки элементов). Пустой текст — чанка нет. Есть байты — прежний
    вид по элементам (байты — бинарным чанком `bin`) и без метки: узел графа шлёт только текст."""
    items = list(_flat(value))
    if any(isinstance(item, bytes) for item in items):
        return [state.CTX.kernel_create_binary_chunk_from_bytes_atomic(item, type_hint=None, extension='bin')
                if isinstance(item, bytes) else _item_text(item) for item in items]
    text = '\n'.join(_item_text(item) for item in items)
    return [script_output(text, SCRIPT_VALUE)] if text else []


def _output_parts(output):
    """Вывод `print` в ответе: заголовок, сам вывод (`script_output = stdout`, обрезанный потолком) и пометка обрезки —
    отдельными чанками."""
    text = ''.join(output)
    if not text:
        return []
    limit = state.SETTINGS.limits.max_console_chars
    parts = [texts.text('output_header'), script_output(text[:limit], SCRIPT_STDOUT)]
    if len(text) > limit:
        parts.append(texts.text('output_cut', limit=limit))
    return parts


def parse_inputs(text):
    """Текст аргумента `inputs` → `(словарь | None, None)` либо `(None, текст отказа)`."""
    if text is None or not text.strip():
        return None, None
    try:
        value = state.CTX.kernel_load_yaml_non_atomic(text, schema='core')
    except ValueError as error:                      # YamlError — ValueError: строка и позиция в тексте ошибки
        return None, texts.text('inputs_bad_yaml', error=error)
    if not isinstance(value, dict):
        return None, texts.text('inputs_not_mapping', kind=type(value).__name__ if value is not None else 'empty')
    for name, item in value.items():
        if not isinstance(name, str) or not name.isidentifier() or keyword.iskeyword(name):
            return None, texts.text('inputs_bad_name', name=name)
        if not _plain(item):
            # Тег YAML (`!имя …`) разбор отдаёт объектом `Tagged`: песочнице его не передать — отказ текстом, а не
            # «внутренняя ошибка» исполнителя.
            return None, texts.text('inputs_bad_value', name=name)
    return value, None


def _plain(value):
    """Значение YAML из простых типов (строки, числа, логические, пусто, списки, словари) — его можно отдать коду."""
    if value is None or isinstance(value, (str, bool, int, float)):
        return True
    if isinstance(value, list):
        return all(_plain(item) for item in value)
    if isinstance(value, dict):
        return all(_plain(key) and _plain(item) for key, item in value.items())
    return False


async def calculate(expression, inputs=None, context=None):
    activity_id = own_activity().id
    ctx = state.CTX
    values, refusal = parse_inputs(inputs)
    if refusal is not None:
        return refusal

    def on_output(piece):
        message = Message((TextChunk(piece),))
        message.meta.set(AREA_GLOBAL, IMPORT_KEY, MODULE)
        ctx.kernel_add_message_atomic(activity_id, message)

    result = await run.execute(run.code_job(expression, values), run.PATH_TOOL, on_output=on_output)
    if result.ok:
        parts = _value_parts(result.value) if result.value is not None else [texts.text('no_value')]
    else:
        parts = [failure_text(result.error)]
    return imported(parts + _output_parts(result.output) + [texts.variant('reminder')])


DESCRIPTION_HEAD = {
    'ru': 'Посчитать выражение или выполнить короткий алгоритм на Python. Запрещено всё, кроме: значений, if/for/'
          'while, включений, f-строк, `def` верхнего уровня с дефолтами и именованными аргументами, `dict(name=value)`, '
          '`dir(obj)`, `hasattr(obj, name)`, `try/except/else/finally`, `raise`, `assert`, `del`, встроенных функций, '
          '`math` и `tre` с необязательным import на уровне модуля, `print` и `exit(значение)`. '
          'Результат — значение последнего выражения или exit(значение); '
          'печать print видна в ответе. Входные данные — аргументом inputs: ключи приходят переменными.',
    'en': 'Calculate an expression or run a short algorithm in Python. Everything is forbidden except: values, if/for/'
          'while, comprehensions, f-strings, top-level `def` with defaults and keyword arguments, `dict(name=value)`, '
          '`dir(obj)`, `hasattr(obj, name)`, `try/except/else/finally`, `raise`, `assert`, `del`, the built-in functions, '
          '`math` and `tre` with optional import at module level, `print` and `exit(value)`. '
          'The result is the value of the last expression or exit(value); '
          '`print` output is shown in the answer. In long scripts, use `print` for brief progress updates and '
          'important intermediate results. Print at the end of a stage or before a long operation. '
          'Avoid printing on every iteration of a hot loop. If you need to process many independent items, '
          'split them into small batches and pass each batch through `inputs` in a separate `calculate` call. '
          'Input data — the inputs argument: its keys arrive as variables.',
}
DESCRIPTION_MEDIUM = {
    'ru': 'Есть: целые произвольной длины, float, Decimal, строки, байты, списки, словари, множества, кортежи; if/while/'
          'for, списковые включения, def с дефолтами и именованными аргументами, try/except/else/finally, '
          'raise, assert, dir/hasattr по разрешённому интерфейсу; math и tre доступны без импорта.',
    'en': 'Available: arbitrary-length int, float, Decimal, str, bytes, list, dict, set, tuple; if/while/for, list '
          'comprehensions, top-level def with defaults and keywords, try/except/else/finally, raise, assert, '
          'dir/hasattr over the allowed interface; math and tre are available without import.',
}
DESCRIPTION_SHORT = {'ru': 'Есть основные встроенные функции.', 'en': 'The basic built-in functions are available.'}
#: Конструкции рендерера, которые испортили бы промпт языка внутри описания (арх 040: блоки `{{…}}` и группы
#: вариативности); новая версия библиотеки с ними — отказ загрузки, а не молча испорченное описание.
RENDER_MARKS = ('{{', '}}')


def _check_prompt(prompt):
    depth = 0
    for char in prompt:
        if char == '{':
            depth += 1
        elif char == '}':
            depth = max(0, depth - 1)
        elif char == '|' and depth:
            raise ValueError('the library language prompt contains a renderer variant group ({…|…}) — the calculate '
                             'description would be corrupted; the library must be fixed or the text escaped')
    for mark in RENDER_MARKS:
        if mark in prompt:
            raise ValueError(f'the library language prompt contains «{mark}», a kernel renderer construct — the '
                             f'calculate description would be corrupted')


def build_descriptor():
    """Дескриптор `calculate` с промптом языка — собирается в `init` один раз (промпт статичен для версии библиотеки;
    вердикт 19.10). Три уровня детализации блоком `{{#lod}}` рендерера; критичное для корректности — вне блока."""
    prompt = lib.get_language_prompt()
    _check_prompt(prompt)
    description = {language: f'{DESCRIPTION_HEAD[language]}\n\n{{{{#lod}}}}{prompt}{{{{#or}}}}'
                             f'{DESCRIPTION_MEDIUM[language]}{{{{#or}}}}{DESCRIPTION_SHORT[language]}{{{{/lod}}}}'
                   for language in ('ru', 'en')}
    return dict(
        name=NAME,
        description=description,
        arguments=(argument('expression', 'код на Python: что посчитать; результат — последнее выражение либо exit(значение)',
                            'Python code: what to compute; the result is the last expression or exit(value)'),
                   argument('inputs', 'входные значения YAML-словарём «имя: значение» (например «x: 21»); каждый ключ — '
                                      'переменная в коде; длинный текст — блоком «|»',
                            'input values as a YAML mapping "name: value" (e.g. "x: 21"); every key is a variable in '
                            'the code; long text — as a "|" block', optional=True),
                   CONTEXT_ARGUMENT),
        group='python', external=True, meta=META, required=False, default_timeout=DEFAULT_TIMEOUT)
