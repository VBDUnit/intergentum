# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Заглушка пустой ленты (концепт пересылки: «у любой активности всегда есть последнее сообщение»). Банк готовится
в `init` — вне замка: файл шаблонов синхронным актом, варианты рендерером (`VARIANTS_ONLY`, арх §3 п.1); под замком
рефлекс берёт готовую строку по кругу атомарным счётчиком — генератор из-под замка не зовётся никогда."""
import os
import tomllib

from kernel.acts import names as act_names
from kernel.notifications import SEVERITY_WARNING
from kernel.render import VARIANTS_ONLY
from modules.forwarding import state

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'
#: Зашитая константа — когда банка нет или он пуст (арх §3 п.1).
FALLBACK = {'ru': ('Активность завершилась, не оставив сообщений.',),
            'en': ('The activity finished without leaving any messages.',)}


def load(ctx, folder, settings):
    """Готовые строки по языкам из банка `folder/settings.file`; файла нет или он пуст — константа и WARNING."""
    path = os.path.join(folder, settings.file)
    try:
        raw = ctx.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME).run(path).value
    except FileNotFoundError:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'forwarding.stub_bank_missing',
                                 f'банк заглушки пустой ленты не найден: {path}; используется зашитая строка')
        return FALLBACK
    templates = tomllib.loads(raw.decode('utf-8')).get('templates', {})
    banks = {}
    for language, template in templates.items():
        variants = []
        for _ in range(settings.variants):
            text = ctx.kernel_try_render_text_non_atomic(template, None, VARIANTS_ONLY)
            if text and text not in variants:
                variants.append(text)
        if variants:
            banks[language] = tuple(variants)
    if not banks:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'forwarding.stub_bank_missing',
                                 f'банк заглушки пустой ленты пуст: {path}; используется зашитая строка')
        return FALLBACK
    return banks


def next_text(ctx):
    """Следующая строка заглушки на языке системы (откат — английский, затем любой имеющийся), по кругу."""
    found, language = ctx.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    banks = state.STUBS
    variants = banks.get(language if found else None) or banks.get(DEFAULT_LANGUAGE) or next(iter(banks.values()))
    return variants[state.STUB_INDEX.increment() % len(variants)]
