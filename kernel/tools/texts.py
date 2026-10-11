# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Служебные тексты ядра в лентах инструментальных активностей — банки на двух языках (приложение к ТЗ 1.10 §7):
вводная и завершающая строки первого сообщения, заглушка секретного аргумента, ошибка тела, замечание о таймауте,
«прервано», отказ предварительной проверки, выгрузка модуля, отказ настройки корневой комнаты, имя комнаты без
тула. Язык — язык системы."""
from kernel.language import pick_text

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
#: Как замечания называют комнату, которую породил не тул, а функция ядра создания комнат (имени тула у неё нет).
NAMELESS_ROOM = {'ru': 'комната без тула', 'en': 'tool-less room'}
#: Восстановление из снимка (1.15в; арх 060, 090 §3): тул без владельца — спец-корутина ядра; запуск с
#: функцией-проверкой, которую никто не вернул, — обрыв.
RESTORE_OWNER_MISSING = {
    'ru': 'исполнение тула `{name}` не восстановлено: тул принадлежал модулю `{owner}`, модуль `{owner}` не найден',
    'en': 'tool `{name}` execution not restored: the tool belonged to module `{owner}`, module `{owner}` not found'}
RESTORE_BODY_INVALID = {
    'ru': 'исполнение тула `{name}` не восстановлено: модуль `{owner}` не вернул тело для продолжения ({error})',
    'en': 'tool `{name}` execution not restored: module `{owner}` returned no body to continue with ({error})'}
RESTORE_CHECK_MISSING = {
    'ru': 'исполнение тула `{name}` прервано восстановлением: запуск шёл с предварительной проверкой, и после '
          'загрузки снимка её никто не вернул — продолжение небезопасно',
    'en': 'tool `{name}` execution interrupted by restore: the launch had a pre-launch check and nobody returned it '
          'after the snapshot load — continuing is unsafe'}
#: Оболочка удалённой комнаты без ребёнка (1.15д; ТЗ 1.15 §1 п.35–36): параметры корня жили в ребёнке и линии его
#: кадров в снимке нет; контейнерные комнаты не поднимаются по настройке.
RESTORE_CHILD_LINE_MISSING = {
    'ru': 'комнату `{room}` загрузить не удалось, потому что в снимке нет линии кадров её дочернего мира, а '
          'параметры корня жили в нём: заказать ребёнка нечем',
    'en': 'room `{room}` could not be loaded because the snapshot carries no frame line of its child world and the '
          'root parameters lived there: nothing to order the child with'}
RESTORE_CONTAINER_STUBBED = {
    'ru': 'комнату `{room}` загрузить не удалось, потому что контейнерные комнаты не поднимаются (настройка '
          'snapshot_container_bodies = {policy})',
    'en': 'room `{room}` could not be loaded because container rooms are not started (setting '
          'snapshot_container_bodies = {policy})'}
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
    """Значение банка на языке; откат — общей цепочкой `kernel.language.pick_text`."""
    return pick_text(bank, language)


def timeout_text(language, name, seconds, variant):
    variants = pick(TIMEOUT, language)
    return variants[variant % len(variants)].format(name=name, seconds=seconds)
