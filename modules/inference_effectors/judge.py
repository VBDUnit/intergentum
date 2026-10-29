# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Выбивание числа из ответа модели (арх §9.4): числа в тексте — статичным шаблоном `re` из кода; одно число (или
несколько одинаковых) — ответ; несколько разных — переспрос «какое из них?»; ни одного — «выдай одно число».
Переспрос — шаблон банка модуля на языке системы, вариативность рендерит ядро."""
import os
import re
import tomllib

from kernel.acts import names as act_names
from kernel.render import TextRenderOptions
from modules.inference_effectors import state

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'
BANK_FILE = os.path.join('texts', 'reask.toml')
MANY = 'many_numbers'
NONE = 'no_number'
KEYS = (MANY, NONE)
#: Необязательный знак, цифры, необязательная дробная часть через точку или запятую; соседние знаки и единицы не мешают.
NUMBER = re.compile(r'(?<![\w.,])[-+]?\d+(?:[.,]\d+)?(?![\d])')
#: Рендер переспроса: подстановка `{{numbers}}` и вариативность `{a|b}`; глобальных нет.
REASK_OPTIONS = TextRenderOptions(substitute_jinja=True, substitute_variants=True, substitute_globals=False,
                                  missing_policy='empty')


def load_banks(ctx, folder):
    """Банки переспросов из файла модуля (синхронным актом — `init` вне замка): язык → {ключ → шаблон}. Ключа нет —
    `ValueError`: без шаблона переспросить нечем, модуль не загружается."""
    path = os.path.join(folder, BANK_FILE)
    raw = ctx.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME).run(path).value
    banks = {}
    for language, table in tomllib.loads(raw.decode('utf-8')).items():
        missing = [key for key in KEYS if not isinstance(table.get(key), str) or not table[key].strip()]
        if missing:
            raise ValueError(f'банк переспросов {path}, язык «{language}»: нет шаблонов {missing}')
        banks[language] = {key: table[key] for key in KEYS}
    if DEFAULT_LANGUAGE not in banks:
        raise ValueError(f'банк переспросов {path}: нет языка «{DEFAULT_LANGUAGE}»')
    return banks


def numbers(text):
    """Числа ответа по порядку, без повторов значения: `[(как написано, значение)]`; значение — `int` у целого,
    `float` — с дробной частью."""
    found = []
    for match in NUMBER.finditer(text or ''):
        written = match.group(0)
        literal = written.replace(',', '.')
        value = float(literal) if '.' in literal else int(literal)
        if all(value != known for _, known in found):
            found.append((written, value))
    return found


async def reask_text(ctx, found):
    """Текст переспроса на языке системы: несколько разных чисел — «какое из них?», ни одного — «выдай число»."""
    present, language = ctx.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    bank = state.BANKS.get(language if present else None) or state.BANKS[DEFAULT_LANGUAGE]
    if found:
        return await ctx.kernel_render_text_async(bank[MANY], {'numbers': ', '.join(w for w, _ in found)},
                                                  REASK_OPTIONS)
    return await ctx.kernel_render_text_async(bank[NONE], None, REASK_OPTIONS)
