# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты модуля gui в ленты и ответы тула — на двух языках (навык `tools` §9а: тул сам ничего не переводит — банк и
язык системы). Язык — глобальная переменная `kernel_language`; нет языка в банке — английский. Тексты окна браузера
здесь не живут: у окна свой язык, его тексты — фронтенд и `.gui/texts.toml`."""
from modules.gui import state

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'
#: Языки, на которых модуль говорит. Двери ядра «поддерживаемые языки» для модулей пока нет (просьба головной 23.10) —
#: до неё `hello` отдаёт этот перечень банка.
LANGUAGES = ('ru', 'en')

#: Описание связи по умолчанию для поля ввода окна (caps `note_one` / `note_two`, server/reach.py): шаблоны с местами
#: {to:dat} и т. п. — их заполняет фронтенд именами на языке шаблона (`links/names.js`); на всех языках сразу.
LINK_NOTE_ONE = {'ru': 'Пиши {to:dat}, когда это нужно для дела.', 'en': 'Write to {to} when the work needs it.'}
LINK_NOTE_TWO = {'ru': 'Общайтесь друг с другом, когда это нужно для дела.', 'en': 'Talk to each other when the work needs it.'}

BANK = {
    # описание связи по умолчанию (арх gui «Связи»: link_add; server/links_io.py); письма агентам о связях — у модуля
    # графов (решение владельца 03.11, 04.11)
    'link_default_one': {'ru': 'Пиши {to}, когда это нужно для дела.', 'en': 'Write to {to} when the work needs it.'},
    'link_default_two': {'ru': 'Общайтесь друг с другом, когда это нужно для дела.',
                         'en': 'Talk to each other when the work needs it.'},
    # вид активности в нужном падеже (имя — id): «агенту agent_…», «с тулом tool_…»
    'kind_agent_nom': {'ru': 'агент {id}', 'en': 'agent {id}'},
    'kind_agent_dat': {'ru': 'агенту {id}', 'en': 'agent {id}'},
    'kind_agent_ins': {'ru': 'агентом {id}', 'en': 'agent {id}'},
    'kind_tool_nom': {'ru': 'тул {id}', 'en': 'tool {id}'},
    'kind_tool_dat': {'ru': 'тулу {id}', 'en': 'tool {id}'},
    'kind_tool_ins': {'ru': 'тулом {id}', 'en': 'tool {id}'},
    'refused': {'ru': 'отказ: {reason}', 'en': 'refused: {reason}'},
    'bad_port': {'ru': 'порт — целое 1–65535, получено «{value}»', 'en': 'port is an integer 1–65535, got «{value}»'},
    'bad_flag': {'ru': 'аргумент {name} — true или false, получено «{value}»',
                 'en': 'argument {name} is true or false, got «{value}»'},
    'tls_pair': {'ru': 'tls_cert и tls_key задаются парой', 'en': 'tls_cert and tls_key go together'},
    'bad_users': {'ru': 'users — список записей {{name, token}} строгим YAML: {error}',
                  'en': 'users is a strict YAML list of {{name, token}} entries: {error}'},
    'port_busy': {'ru': 'порт {port} не открыть: {error}', 'en': 'port {port} cannot be opened: {error}'},
    'link': {'ru': 'Интерфейс открыт: {url}', 'en': 'The interface is up: {url}'},
    'link_users': {'ru': 'Интерфейс открыт: {url} — вход по токену пользователя ({names})',
                   'en': 'The interface is up: {url} — sign in with a user token ({names})'},
    'lan_hint': {'ru': 'С другого устройства — по адресу этой машины в сети вместо {host}.',
                 'en': 'From another device, use this machine’s network address instead of {host}.'},
    'ask_bad_variants': {'ru': 'ожидался список текстовых вариантов, например ["Да", "Нет"]; предел ввода {limit} символов',
                         'en': 'expected text choices, e.g. ["Yes", "No"]; input limit {limit} characters'},
    'ask_empty': {'ru': 'вопрос пустой', 'en': 'the question is empty'},
    'ask_variants': {'ru': 'Варианты ответа:', 'en': 'Answer variants:'},
    'ask_answer': {'ru': 'Человек ответил: {answer}', 'en': 'The human answered: {answer}'},
    'ask_timeout': {'ru': 'Человек не ответил за {seconds} с', 'en': 'The human did not answer within {seconds} s'},
    'ask_dropped': {'ru': 'Вопрос снят: того, кто спрашивал, уже нет', 'en': 'The question is withdrawn: the asker is gone'},
    # вопрос утверждения user_confirmed (assertions/user_confirmed.py): дочерний ask_user у проверяемого тула
    'confirm_question': {'ru': 'Разрешить вызов тула «{tool}»? Просит: {caller}.',
                         'en': 'Allow the call of the tool «{tool}»? Asked by: {caller}.'},
    'confirm_arguments': {'ru': 'Аргументы:', 'en': 'Arguments:'},
    'confirm_allow': {'ru': 'Разрешить', 'en': 'Allow'},
    'confirm_deny': {'ru': 'Запретить', 'en': 'Deny'},
    'bad_icon': {'ru': 'значок «{value}» — одно из: {icons}', 'en': 'icon «{value}» is one of: {icons}'},
    'no_caller': {'ru': 'вызвавшей активности нет', 'en': 'there is no calling activity'},
    'function_empty': {'ru': 'укажи непустое имя', 'en': 'provide a non-empty name'},
    'function_too_long': {'ru': 'имя не должно превышать {limit} символов',
                          'en': 'the name must not exceed {limit} characters'},
    'function_set': {'ru': 'имя в заголовке обновлено', 'en': 'the name in the header has been updated'},
    'attention_on': {'ru': 'внимание включено: мигать — {blink}, значок — {icon}',
                     'en': 'attention is on: blink — {blink}, icon — {icon}'},
    'attention_off': {'ru': 'внимание выключено', 'en': 'attention is off'},
    'browser_failed': {'ru': 'Системный браузер не открылся — откройте ссылку сами.',
                       'en': 'The system browser did not open — open the link yourself.'},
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
    """Отказ по вине вызвавшего — текст ответа, не исключение (навык `tools` §15)."""
    return text('refused', reason=text(_key, **values))
