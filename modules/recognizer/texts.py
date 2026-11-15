# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты для модели (ТЗ 2.3 §2.14): отказы, вопросы, замечания, потуги — всегда вариативные; заглушка секрета —
одна строка реестра служебных текстов ядра без вариантов (концепт «Секретные аргументы тулов»).

Шаблоны — банки модуля `banks/<язык>.toml` (варианты `{a|b}`, параметры `{имя}` без «|»). Рендер вариантов
(`kernel_try_render_text_non_atomic`, `VARIANTS_ONLY`) под замком нельзя, поэтому строки готовит заранее фоновая
задача: по очереди готовых строк на шаблон и язык (`ConcurrentQueue`), доливка до `[remarks].variants` — когда в
очереди меньше `[remarks].bank_low_water`, в том числе при первом обращении к шаблону. Наполнять все очереди при
старте не надо: рендер стоит порядка миллисекунды, 130 шаблонов по 95 вариантов — секунды процессора на каждый старт,
а в ходу обычно десяток шаблонов. Обработчик под замком только берёт готовую строку и подставляет параметры простой
заменой. Очередь пуста (первое обращение, шторм вызовов между доливами) — строка, отрендеренная один раз в `init`:
текст есть всегда.

Язык — глобальная переменная `kernel_language` (как у модуля базовых тулов), настройка `[remarks].language` её
перекрывает; нет языка в банках — английский. Имя тула в тексте — каким звала модель."""
import os
import tomllib

from kernel.acts import names as act_names
from kernel.language import pick_text
from kernel.render import VARIANTS_ONLY
from modules.recognizer import state
from sync.collections_concurrent import ConcurrentQueue
from sync.collections_rw import ReadWriteSet

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'
AUTO = 'auto'
BANKS_FOLDER = 'banks'
BANK_SECTION = 'texts'
LANGUAGES = ('ru', 'en')
REFILL_TASK = 'recognizer.texts.refill'
#: Шаблон заглушки секрета — из настроек `[secrets].stub_template`, дефолт которых — константа ядра
#: `SECRET_PLACEHOLDER` (арх модуля §13, решение владельца 15.11), не из банков; в очередях — тем же ключом, что
#: шаблоны банков.
SECRET_STUB = 'secret_stub'


class BankError(ValueError):
    """Банк текстов не по форме: нет файла, нет секции, у языков разные ключи."""


def load(ctx):
    """Прочитать банки (синхронным актом — `init` вне замка), добавить к ним шаблон заглушки секрета из настроек,
    проверить, что ключи у языков одни, и отрендерить по одной запасной строке на шаблон."""
    folder = os.path.join(os.path.dirname(__file__), BANKS_FOLDER)
    read = ctx.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME)
    banks = {}
    for language in LANGUAGES:
        path = os.path.join(folder, f'{language}.toml')
        table = tomllib.loads(read.run(path).value.decode('utf-8')).get(BANK_SECTION)
        if not isinstance(table, dict) or not all(isinstance(value, str) for value in table.values()):
            raise BankError(f'{path}: нет секции [{BANK_SECTION}] со строками-шаблонами')
        if SECRET_STUB in table:
            raise BankError(f'{path}: шаблон «{SECRET_STUB}» — настройка [secrets].stub_template, не банк')
        #: Заглушка — одна строка на всю систему, языков у неё меньше, чем банков модуля (дефолт — константа ядра с
        #: одним ключом `en`), поэтому берётся общей цепочкой отката: язык → язык системы → английский.
        stub = pick_text(state.SETTINGS.secrets.stub_template, language)
        if not isinstance(stub, str) or not stub:
            raise BankError('[secrets].stub_template: нет ни одного шаблона заглушки')
        banks[language] = dict(table, **{SECRET_STUB: stub})
    keys = set(banks[DEFAULT_LANGUAGE])
    for language, table in banks.items():
        if set(table) != keys:
            raise BankError(f'банк «{language}»: ключи не совпадают с банком «{DEFAULT_LANGUAGE}»: '
                            f'{sorted(set(table) ^ keys)}')
    state.BANKS = banks
    state.TEXTS = {(language, key): ConcurrentQueue() for language in banks for key in banks[language]}
    state.FALLBACK = {(language, key): _render(ctx, template)
                      for language, table in banks.items() for key, template in table.items()}
    state.REFILLING = ReadWriteSet('recognizer.texts.refilling')


def language():
    configured = state.SETTINGS.remarks.language if state.SETTINGS is not None else AUTO
    if configured != AUTO:
        return configured if configured in LANGUAGES else DEFAULT_LANGUAGE
    found, value = state.CTX.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    return value if found and value in LANGUAGES else DEFAULT_LANGUAGE


def text(key, **values):
    """Готовая строка шаблона `key` на языке модели с подставленными параметрами."""
    slot = (language(), key)
    queue = state.TEXTS[slot]
    taken, line = queue.try_dequeue()
    if not taken:
        line = state.FALLBACK[slot]
    if queue.size() < state.SETTINGS.remarks.bank_low_water and state.REFILLING.add(slot):
        state.CTX.kernel_spawn_task_non_atomic(_refill_async, *slot, name=REFILL_TASK)
    for name, value in values.items():
        line = line.replace('{' + name + '}', str(value))
    return line


def has(key):
    """Есть ли шаблон в банках (виды дефектов без текста в замечание не попадают)."""
    return key in state.BANKS[DEFAULT_LANGUAGE]


def ready(key):
    """Очередь шаблона на языке модели наполнена (для стенда)."""
    return state.TEXTS[(language(), key)].size() >= state.SETTINGS.remarks.variants


async def _refill_async(language_code, key):
    slot = (language_code, key)
    try:
        queue = state.TEXTS[slot]
        template = state.BANKS[language_code][key]
        while queue.size() < state.SETTINGS.remarks.variants:
            queue.enqueue(_render(state.CTX, template))
    finally:
        state.REFILLING.try_remove(slot)


def _render(ctx, template):
    return ctx.kernel_try_render_text_non_atomic(template, None, VARIANTS_ONLY)
