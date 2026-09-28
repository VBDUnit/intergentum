# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Служебные тексты ядра в лентах инструментальных активностей — банки на двух языках (приложение к ТЗ 1.10 §7):
вводная и завершающая строки первого сообщения, заглушка секретного аргумента, ошибка тела, замечание о таймауте,
«прервано», отказ предварительной проверки, выгрузка модуля. Язык — язык системы."""
from kernel.language import DEFAULT_LANGUAGE

FIRST_MESSAGE = {
    'ru': {'header': '# тул `{name}` вызван с аргументами:',
           'no_arguments': '# тул `{name}` вызван без аргументов',
           'footer': '# это все аргументы, переданные тулу'},
    'en': {'header': '# tool `{name}` called with arguments:',
           'no_arguments': '# tool `{name}` called without arguments',
           'footer': '# these are all the arguments passed to the tool'},
}
SECRET_PLACEHOLDER = {'ru': '[секретный аргумент скрыт]', 'en': '[secret argument hidden]'}
BODY_ERROR = {'ru': 'ошибка тула `{name}`: {error}', 'en': 'tool `{name}` error: {error}'}
BAD_RESULT = {'ru': 'ошибка тула `{name}`: тело вернуло значение неподдерживаемого типа {type}',
              'en': 'tool `{name}` error: the body returned a value of unsupported type {type}'}
LAUNCH_REFUSED = {'ru': 'запуск тула `{name}` отклонён предварительной проверкой',
                  'en': 'launch of tool `{name}` refused by the pre-launch check'}
LAUNCH_CHECK_ERROR = {'ru': 'предварительная проверка тула `{name}` не удалась: {error}',
                      'en': 'the pre-launch check of tool `{name}` failed: {error}'}
INTERRUPTED = {'ru': 'исполнение тула `{name}` прервано принудительно',
               'en': 'execution of tool `{name}` interrupted forcibly'}
UNLOADED = {'ru': 'исполнение тула `{name}` прервано: модуль выгружается',
            'en': 'execution of tool `{name}` interrupted: the module is unloading'}
#: Банк замечаний о таймауте (арх 044 §7б: «рандомизированный стандартный банк»); вариант — по идентификатору.
TIMEOUT = {
    'ru': ('работа тула `{name}` прервана по таймауту: истёк потолок жизни {seconds} с',
           'тул `{name}` не уложился в {seconds} с и остановлен по таймауту',
           'таймаут: тул `{name}` работал дольше {seconds} с и был прерван'),
    'en': ('tool `{name}` interrupted by timeout: the lifetime ceiling of {seconds} s has expired',
           'tool `{name}` did not finish within {seconds} s and was stopped by timeout',
           'timeout: tool `{name}` ran longer than {seconds} s and was interrupted'),
}


def pick(bank, language):
    """Значение банка на языке с откатом на английский."""
    return bank.get(language) or bank[DEFAULT_LANGUAGE]


def timeout_text(language, name, seconds, variant):
    variants = pick(TIMEOUT, language)
    return variants[variant % len(variants)].format(name=name, seconds=seconds)
