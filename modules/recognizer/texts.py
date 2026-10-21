# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты для модели (ТЗ 2.3 §2.14): отказы по причинам, вопрос, замечание, потуга, заглушка секрета.

Здесь — зашитые константы на двух языках: их берёт обработчик, когда очередь готовых вариантов пуста (ТЗ §2.8, §2.14 —
«замена происходит всегда»). Вариативные формулировки из банков с очередью готовых строк — поверх этих констант.
Язык — глобальная переменная `kernel_language` (как у модуля базовых тулов), настройка `[remarks].language` её
перекрывает; нет языка в банке — английский. Имя тула в тексте — каким звала модель."""
from modules.recognizer import state

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'
AUTO = 'auto'

CONSTANTS = {
    'refused.denied': {'ru': 'Тул {tool} не запущен: он запрещён в этой ветке.',
                       'en': 'Tool {tool} did not start: it is forbidden in this branch.'},
    'refused.no_right': {'ru': 'Тул {tool} не запущен: права на него нет. Список доступных тулов — list_tools().',
                         'en': 'Tool {tool} did not start: there is no right for it. Available tools — list_tools().'},
    'refused.only_direct': {'ru': 'Тул {tool} не запущен: ему нужно прямое право в твоей ленте, наследуемого мало.',
                            'en': 'Tool {tool} did not start: it needs a direct right in your feed, an inherited '
                                  'one is not enough.'},
    'refused.no_strong': {'ru': 'Тул {tool} не запущен: слабое право есть, а сильного выше по ветке нет.',
                          'en': 'Tool {tool} did not start: there is a weak right, but no strong one up the branch.'},
    'refused.unknown': {'ru': 'Тула {tool} нет. Список доступных тулов — list_tools().',
                        'en': 'There is no tool {tool}. Available tools — list_tools().'},
    'refused.arguments': {'ru': 'Тул {tool} не запущен: {detail}',
                          'en': 'Tool {tool} did not start: {detail}'},
    'refused.attachment': {'ru': 'Тул {tool} не запущен: вложение «{name}» не найдено в этой беседе и выше по ветке.',
                           'en': 'Tool {tool} did not start: attachment «{name}» was not found in this conversation '
                                 'or up the branch.'},
    'refused.unavailable': {'ru': 'Тул {tool} сейчас недоступен: {detail}',
                            'en': 'Tool {tool} is unavailable now: {detail}'},
    'refused.no_payload': {'ru': 'Тул {tool} не запущен: он запускает следующий вызов, а следующего вызова за ним в '
                                 'сообщении нет. Пиши нужный вызов сразу после него.',
                           'en': 'Tool {tool} did not start: it runs the next call, and there is no call after it in the '
                                 'message. Write the call you need right after it.'},
    'refused.chain_depth': {'ru': 'Цепочка из {count} вызовов длиннее предела {limit}: не запущена.',
                            'en': 'A chain of {count} calls is longer than the limit of {limit}: it did not start.'},
    'question': {'ru': 'Ты хотел вызвать {options}? Напиши вызов ещё раз правильно.',
                 'en': 'Did you mean to call {options}? Write the call again correctly.'},
    'remark': {'ru': 'Вызов тула записан с ошибками. Правильно так:\n{sample}',
               'en': 'The tool call has mistakes. The correct form is:\n{sample}'},
    'attempt': {'ru': 'Вызов тула не разобран ({reason}): запиши его заново целиком.',
                'en': 'The tool call could not be parsed ({reason}): write it again in full.'},
    'secret_stub': {'ru': '[секретный аргумент скрыт]', 'en': '[secret argument hidden]'},
}


def language():
    configured = state.SETTINGS.remarks.language if state.SETTINGS is not None else AUTO
    if configured != AUTO:
        return configured
    found, value = state.CTX.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    return value if found and isinstance(value, str) else DEFAULT_LANGUAGE


def text(key, **values):
    bank = CONSTANTS[key]
    template = bank.get(language()) or bank[DEFAULT_LANGUAGE]
    return template.format(**values) if values else template
