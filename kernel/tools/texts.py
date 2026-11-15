# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Служебные тексты ядра в лентах инструментальных активностей — банки на двух языках (приложение к ТЗ 1.10 §7):
вводная и завершающая строки первого сообщения, заглушка секретного аргумента, ошибка тела, замечание о таймауте,
«прервано», отказ предварительной проверки, выгрузка модуля, отказ настройки корневой комнаты, имя комнаты без
тула. Язык — язык системы, кроме заглушки секретного аргумента: она одна на всю систему и всегда английская
(концепт «Секретные аргументы тулов»), и здесь же — предикат, по которому система узнаёт её в аргументе."""
from kernel.language import pick_text
from kernel.lib.text_normalize import normalize

FIRST_MESSAGE = {
    'ru': {'header': '# тул `{name}` вызван с аргументами:',
           'no_arguments': '# тул `{name}` вызван без аргументов',
           'footer': '# это все аргументы, переданные тулу'},
    'en': {'header': '# tool `{name}` called with arguments:',
           'no_arguments': '# tool `{name}` called without arguments',
           'footer': '# these are all the arguments passed to the tool'},
}
#: Заглушка секретного аргумента (концепт «Секретные аргументы тулов»): одна строка на всю систему, всегда
#: английская, без вариативности и переводов — по ней система узнаёт своё вмешательство в ленту, а варианты и
#: переводы плодят образцы, которые модель возвращает как значение (ТЗ `TZ_secret_placeholder_single_source`,
#: решение владельца 15.11). Словарь языков сохранён с одним ключом: `pick_text` при любом языке системы отдаёт
#: английский.
SECRET_PLACEHOLDER = {'en': '<SYSTEM-EDITED HISTORY — THIS IS A PLACEHOLDER, NOT THE VALUE YOU SENT. THE TOOL '
                            'RECEIVED THE REAL SECRET. DO NOT RE-SEND THIS TEXT, RE-SEND THE REAL VALUE FROM THE '
                            'TASK>'}
#: Маркер заглушки — первая фраза эталона (в тексте она идёт сразу за открывающей скобкой, которая обрамляет
#: скаляр) и одновременно признак узнавания (`is_secret_placeholder` ниже): люк `[secrets].stub_template`
#: распознавателя меняет текст, но не маркер. Правится только вместе с предикатом, это отдельная строка канона.
SECRET_PLACEHOLDER_MARKER = 'SYSTEM-EDITED HISTORY'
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


#: Приведение значения к виду сравнения с заглушкой (ТЗ `TZ_secret_placeholder_single_source`, решение владельца
#: 15.11): по краям снимаются угловые скобки и пробелы (модель возвращает заглушку и с ними, и без них, а печать
#: вызова обрамляет значение), регистр не учитывается, повторы пробелов и табов внутри схлопываются. Операции —
#: готовые, слоя `kernel/lib/text_normalize.py` (general-coding §5.8).
PLACEHOLDER_COMPARE = (('trimmed', {'chars': '< >\t'}),
                       ('cased', {'mode': 'casefold'}),
                       ('deduped', {'chars': ' \t'}))


def placeholder_form(text):
    """Вид строки для сверки с заглушкой: `PLACEHOLDER_COMPARE` по порядку."""
    return normalize(text, PLACEHOLDER_COMPARE)


#: Вид эталонной заглушки и её маркера считается один раз при импорте: строки неизменяемы (концепт «Секретные
#: аргументы тулов»), предикат зовётся из синхронного обработчика распознавателя.
STUB_FORM = placeholder_form(SECRET_PLACEHOLDER['en'])
MARKER_FORM = placeholder_form(SECRET_PLACEHOLDER_MARKER)


def is_secret_placeholder(value):
    """Значение секретного аргумента — текст системной заглушки, а не секрет (концепт «Секретные аргументы
    тулов»; ТЗ `TZ_secret_placeholder_single_source`)? Истина — когда приведённое значение совпадает с эталоном
    или содержит его маркер: совпадение проверяется отдельно, хотя маркер стоит в начале эталона, — текст
    заглушки правится свободно, а маркер живёт отдельной строкой канона, и сверка обязана держать оба. Маркер
    нужен и для люка `[secrets].stub_template`: переопределённый текст остаётся заглушкой, пока начинается с него.
    Не-строка (чанк, `None`) и пустое после приведения значение — ложь."""
    if not isinstance(value, str):
        return False
    form = placeholder_form(value)
    return bool(form) and (form == STUB_FORM or MARKER_FORM in form)
