# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты ответов тула и пунктов интерфейса модуля сжатия на двух языках (навык `tools` §9а: тул сам ничего не
переводит — банк и язык системы). Язык — глобальная переменная `kernel_language`; нет языка в банке — английский."""
from modules.compress import state

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'

BANK = {
    'refused': {'ru': 'отказ: {reason}', 'en': 'refused: {reason}'},
    'bad_id': {'ru': 'идентификатор «{text}» не разобран: {error}', 'en': 'identifier «{text}» is not valid: {error}'},
    'gone': {'ru': 'активности {target} нет', 'en': 'activity {target} does not exist'},
    'no_target': {'ru': 'чью ленту сжимать — неизвестно: у этого вызова нет вызвавшей активности',
                  'en': 'whose feed to compress is unknown: this call has no calling activity'},
    'policy': {'ru': 'политика сжатия не годится: {error}', 'en': 'the compression policy is not usable: {error}'},
    'done': {'ru': 'контекст сжат ({policy}): {metrics}', 'en': 'context compressed ({policy}): {metrics}'},
    'metric': {'ru': '{name} {before} → {after} (цель {target})', 'en': '{name} {before} → {after} (target {target})'},
    'nothing': {'ru': 'сжимать нечего: цели политики уже достигнуты', 'en': 'nothing to compress: the policy targets '
                                                                         'are already met'},
    'failed': {'ru': 'не сжато, лента не тронута: {reason}', 'en': 'not compressed, the feed is untouched: {reason}'},
    'running': {'ru': 'сжатие ленты {target} уже идёт — второе не запускается; ответ первого придёт его вызвавшему',
                'en': 'compression of the feed {target} is already running — a second one is not started; the first one '
                      'answers its own caller'},
    'menu_running': {'ru': 'сжатие уже идёт', 'en': 'compression is already running'},
    'menu_short': {'ru': 'лента ещё короткая', 'en': 'the feed is still short'},
    'menu_unknown': {'ru': 'неизвестный пункт меню', 'en': 'unknown menu item'},
}


def language():
    found, value = state.CTX.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    return value if found and isinstance(value, str) and value in BANK['refused'] else DEFAULT_LANGUAGE


def text(_key, **values):
    """Строка банка на языке системы с подстановкой."""
    bank = BANK[_key]
    template = bank.get(language()) or bank[DEFAULT_LANGUAGE]
    return template.format(**values) if values else template


def refusal(_key, **values):
    """Честный отказ тула — текст ответа, не исключение."""
    return text('refused', reason=text(_key, **values))
