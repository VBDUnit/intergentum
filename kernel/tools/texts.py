# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Служебные тексты ядра в лентах инструментальных активностей — банки на двух языках (приложение к ТЗ 1.10 §7):
вводная и завершающая строки первого сообщения, заглушка секретного аргумента, ошибка тела, замечание о таймауте,
«прервано», отказ предварительной проверки, выгрузка модуля, отказ настройки корневой комнаты; описание тула
`room` ядра. Язык — язык системы."""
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
#: Комната с корнем-агентом не состоялась (приложение к ТЗ 1.10 §4а): функция настройки комнатного тула отказала,
#: упала или удалила корневую — комната завершается с ошибкой.
ROOM_CONFIGURE_REFUSED = {'ru': 'комнатный тул `{name}` отказался настраивать корневую активность: комната завершается',
                          'en': 'room tool `{name}` refused to configure the root activity: the room is finishing'}
ROOM_CONFIGURE_ERROR = {'ru': 'настройка корневой активности комнатным тулом `{name}` не удалась: {error}',
                        'en': 'configuration of the root activity by room tool `{name}` failed: {error}'}
ROOM_ROOT_DELETED = {'ru': 'комнатный тул `{name}` удалил корневую активность при настройке: комната завершается',
                     'en': 'room tool `{name}` deleted the root activity while configuring it: the room is finishing'}
#: Описание тула `room`, который ядро регистрирует само (концепт 030, 044; приложение к ТЗ 1.10 §4а).
ROOM_DESCRIPTION = {'ru': 'комната: контейнер активностей с корневой активностью и общей лентой; из ленты не '
                          'вызывается — комнаты порождают комнатные тулы модулей и функции ядра создания комнат',
                    'en': 'room: a container of activities with a root activity and a shared feed; not callable '
                          'from a feed — rooms are spawned by room tools of modules and by kernel room-creation '
                          'functions'}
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
