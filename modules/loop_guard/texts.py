# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Банк текстов модуля (`banks/texts.toml`): пломбы, подпись говорящего, подписи стадий для окна. Готовится в `init`
вне замка — файл синхронным актом, варианты шаблонов `{a|b}` рендерером ядра (`VARIANTS_ONLY`); под замком и в
задачах берётся готовая строка (рендер из-под замка не зовётся, `pitfalls.md`, вариативные тексты). Язык — глобальная
`kernel_language`; нет языка или текста на нём — английский."""
import os
import tomllib

from kernel.acts import names as act_names
from kernel.render import VARIANTS_ONLY
from modules.loop_guard import state
from modules.loop_guard.lib import guardkit

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'
FILE = os.path.join('banks', 'texts.toml')
#: Сколько разных формулировок готовится из одного шаблона (шаблон даёт десятки сочетаний; хватает дюжины).
VARIANTS_PER_TEMPLATE = 12
#: Попыток рендера на одну новую формулировку: варианты случайны, дубли отбрасываются.
RENDER_TRIES = 3


def load(ctx, folder):
    """Раздел → язык → кортеж готовых строк (строка-значение — кортеж из неё одной)."""
    raw = ctx.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME).run(os.path.join(folder, FILE)).value
    bank = {}
    for section, languages in tomllib.loads(raw.decode('utf-8')).items():
        bank[section] = {language: _variants(ctx, value) for language, value in languages.items()}
    return bank


def _variants(ctx, value):
    if isinstance(value, str):
        return (value,)
    ready = []
    for template in value:
        own = []
        for _ in range(VARIANTS_PER_TEMPLATE * RENDER_TRIES):
            text = ctx.kernel_try_render_text_non_atomic(template, None, VARIANTS_ONLY)
            if text and text not in own and text not in ready:
                own.append(text)
            if len(own) >= VARIANTS_PER_TEMPLATE:
                break
        ready.extend(own)
    return tuple(ready)


def language():
    found, value = state.CTX.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    return value if found and isinstance(value, str) else DEFAULT_LANGUAGE


def variants(section):
    by_language = state.TEXTS.get(section, {})
    return by_language.get(language()) or by_language.get(DEFAULT_LANGUAGE) or ()


def choose(section, used=()):
    """Готовая строка раздела, по возможности не из `used` (номера) → `(номер, текст)`."""
    return guardkit.pick(variants(section), used, state.CTX.kernel_random_float_atomic())


def first(section):
    found = variants(section)
    return found[0] if found else ''
