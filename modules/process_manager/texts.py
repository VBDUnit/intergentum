# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты модуля для агента на двух языках (навык `tools` §9а: тул сам ничего не переводит — банк и язык системы).

Два рода текстов:
- **вариативные** (устаревшая ручка, отказ вне дерева, обрыв загрузкой) — из банков `[texts].bank_ru` / `bank_en`;
  варианты готовит генератор ядра в `init` (`VARIANTS_ONLY`), в телах берётся готовая строка по кругу атомарным
  счётчиком;
- **с данными** (строки перечня, итоги снятия, отказы по аргументам) — словарь ниже, подстановка `str.format`.

Язык — глобальная переменная `kernel_language`; нет языка в банке — английский."""
import os
import tomllib

from kernel.acts import names as act_names
from kernel.render import VARIANTS_ONLY
from modules.process_manager import state

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'
VARIANT_KEYS = ('already_gone', 'outside_tree', 'aborted')

FIXED = {
    # --- перечни ---
    'list_header': {'ru': 'процессов: {count} (ручка · имя{parent_column})',
                    'en': 'processes: {count} (handle · name{parent_column})'},
    'parent_column': {'ru': ' · ручка родителя', 'en': ' · parent handle'},
    'my_header': {'ru': 'процессов агентной системы: {count} (ручка · имя; вложенность — потомки)',
                  'en': 'agent system processes: {count} (handle · name; indentation — descendants)'},
    'my_root': {'ru': 'сама система: {handle} · {name}', 'en': 'the system itself: {handle} · {name}'},
    'row': {'ru': '{indent}{handle} · {name}{extra}', 'en': '{indent}{handle} · {name}{extra}'},
    'command_line': {'ru': ' · {command}', 'en': ' · {command}'},
    'truncated': {'ru': '… показано {shown} из {total}: перечень обрезан по потолку строк',
                  'en': '… {shown} of {total} shown: the list is cut at the row ceiling'},
    'no_handle': {'ru': '{pid}:? (ОС не отдаёт жетон старта — действовать по этой строке нельзя)',
                  'en': '{pid}:? (the OS gives no start token — this row cannot be acted on)'},
    # --- снятие ---
    'killed': {'ru': 'процесс {handle} снят', 'en': 'process {handle} killed'},
    'killed_soft': {'ru': 'процесс {handle} завершился по мягкому сигналу', 'en': 'process {handle} exited on the soft signal'},
    'killed_hard': {'ru': 'процесс {handle} не завершился за {grace} с и снят жёстко',
                    'en': 'process {handle} did not exit within {grace} s and was killed hard'},
    'soft_unsupported': {'ru': 'мягко завершить процесс на этой платформе нечем — снят жёстко',
                         'en': 'this platform has no way to end the process softly — killed hard'},
    'kill_failed': {'ru': 'процесс {handle} снять не удалось: {reason}', 'en': 'process {handle} could not be killed: {reason}'},
    'still_alive': {'ru': 'процесс {handle} всё ещё жив после жёсткого снятия', 'en': 'process {handle} is still alive after a hard kill'},
    'tree_summary': {'ru': 'ветка {handle}: снято {killed}, уже завершились {gone}, не удалось {failed}',
                     'en': 'tree {handle}: killed {killed}, already exited {gone}, failed {failed}'},
    'tree_remaining': {'ru': 'остались живы: {handles}', 'en': 'still alive: {handles}'},
    'tree_failed_item': {'ru': '{handle}: {reason}', 'en': '{handle}: {reason}'},
    # --- настройка ---
    'priority_set': {'ru': 'приоритет процесса {handle}: {level}', 'en': 'priority of process {handle}: {level}'},
    'affinity_set': {'ru': 'процесс {handle} привязан к ядрам {cores}', 'en': 'process {handle} is bound to cores {cores}'},
    'tune_failed': {'ru': 'не сделано: {reason}', 'en': 'not done: {reason}'},
    'platform_cannot': {'ru': 'операционная система этого не умеет', 'en': 'the operating system cannot do this'},
    # --- отказы по аргументам ---
    'bad_handle': {'ru': 'ручка процесса — «номер:жетон» из перечня процессов, получено «{value}»',
                   'en': 'a process handle is «number:token» from a process list, got «{value}»'},
    'bad_level': {'ru': 'уровня приоритета «{value}» нет; допустимы: {known}',
                  'en': 'there is no priority level «{value}»; known: {known}'},
    'bad_cores': {'ru': 'ядра — номера через запятую от 0 до {last}, получено «{value}»',
                  'en': 'cores are comma-separated numbers from 0 to {last}, got «{value}»'},
    'self_refused': {'ru': 'это процесс самой агентной системы, а не порождённый ею',
                     'en': 'this is the agent system process itself, not one it started'},
}


def load(ctx, folder, settings):
    """Готовые варианты по языкам из банков модуля (синхронный акт чтения файла — `init` зовётся вне замка). Банка
    нет, он без нужного ключа или пуст — исключение: `init` упадёт, и ядро назовёт причину."""
    banks = {}
    for language, relative in (('ru', settings.bank_ru), ('en', settings.bank_en)):
        raw = ctx.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME).run(os.path.join(folder, relative)).value
        templates = tomllib.loads(raw.decode('utf-8')).get('templates', {})
        bank = {}
        for key in VARIANT_KEYS:
            template = templates.get(key)
            if not isinstance(template, str) or not template:
                raise ValueError(f'банк текстов {relative}: нет шаблона «{key}» в секции [templates]')
            variants = []
            for _ in range(settings.variants):
                text = ctx.kernel_try_render_text_non_atomic(template, None, VARIANTS_ONLY)
                if text and text not in variants:
                    variants.append(text)
            bank[key] = tuple(variants)
        banks[language] = bank
    return banks


def language():
    found, value = state.CTX.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    return value if found else DEFAULT_LANGUAGE


def variant(key):
    """Следующий готовый вариант текста `key` на языке системы, по кругу."""
    banks = state.TEXTS
    bank = banks.get(language()) or banks.get(DEFAULT_LANGUAGE) or next(iter(banks.values()))
    variants = bank[key]
    return variants[state.TEXT_INDEX.increment() % len(variants)]


def text(key, **values):
    """Текст с данными на языке системы."""
    entry = FIXED[key]
    template = entry.get(language()) or entry[DEFAULT_LANGUAGE]
    return template.format(**values)
