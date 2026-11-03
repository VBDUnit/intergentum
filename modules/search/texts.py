# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты модуля для агента на двух языках (навык tools §9а: тул сам ничего не переводит — словарь и язык системы).
Язык — глобальная переменная `kernel_language`; нет текста на языке — английский. Ключи ошибок поиска совпадают с
`SearchError.key` (`types.py`). Текст запроса в оповещения не попадает (арх §14а, Redaction) — только в ответ агенту,
который его и прислал."""
from modules.search import state

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'

TEXTS = {
    'nothing_found': {'ru': 'Ничего не найдено по запросу «{query}» (провайдер {provider}).',
                      'en': 'Nothing found for «{query}» (provider {provider}).'},
    'item': {'ru': '{number}. {title}\n{url}', 'en': '{number}. {title}\n{url}'},
    'untitled': {'ru': '(без заголовка)', 'en': '(untitled)'},
    'preview_too_big': {'ru': '[превью превысило потолок {limit} байт]',
                        'en': '[the preview exceeded the limit of {limit} bytes]'},
    'bad_number': {'ru': 'max_results — целое число не меньше 1, получено «{value}».',
                   'en': 'max_results must be a whole number of at least 1, got «{value}».'},
    'bad_flag': {'ru': '{name} — true или false, получено «{value}».',
                 'en': '{name} must be true or false, got «{value}».'},
    'bad_query': {'ru': 'запрос поиска не по форме: {reason}', 'en': 'the search query is malformed: {reason}'},
    'empty_query': {'ru': 'запрос пуст: дайте текст запроса или вложения.',
                    'en': 'the query is empty: give the query text or attachments.'},
    'query_too_long': {'ru': 'запрос длиннее {limit} символов ({length}): сократите его.',
                       'en': 'the query is longer than {limit} characters ({length}): shorten it.'},
    'bad_param': {'ru': 'параметр запроса {name}: {reason}', 'en': 'query parameter {name}: {reason}'},
    'provider_not_found': {'ru': 'провайдера поиска «{name}» нет; доступны: {names}.',
                           'en': 'there is no search provider «{name}»; available: {names}.'},
    'provider_ambiguous': {'ru': 'имя провайдера «{name}» есть в нескольких модулях — укажите одно из: {names}.',
                           'en': 'the provider name «{name}» exists in several modules — give one of: {names}.'},
    'not_ready': {'ru': 'перечень провайдеров поиска ещё не собран — повторите позже.',
                  'en': 'the list of search providers is not collected yet — try again later.'},
    'not_accepted': {'ru': 'провайдер «{provider}» не принимает такое ({kinds}); принимает: {accepts}.',
                     'en': 'the provider «{provider}» does not accept this ({kinds}); it accepts: {accepts}.'},
    'provider_failed': {'ru': 'провайдер «{provider}» не справился: {reason}',
                        'en': 'the provider «{provider}» failed: {reason}'},
    'provider_bad_answer': {'ru': 'провайдер «{provider}» вернул выдачу не по форме: {reason}',
                            'en': 'the provider «{provider}» returned malformed results: {reason}'},
    'provider_timeout': {'ru': 'провайдер «{provider}» не ответил за {seconds} с.',
                         'en': 'the provider «{provider}» did not answer within {seconds} s.'},
}


def language():
    found, value = state.CTX.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    return value if found and value in ('ru', 'en') else DEFAULT_LANGUAGE


def text(key, **values):
    entry = TEXTS[key]
    return entry.get(language(), entry[DEFAULT_LANGUAGE]).format(**values)
