# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты ответов, отказов и проекции «Каналы связи» на двух языках (навык `tools` §9а: банк и язык системы). Язык —
глобальная `kernel_language`; нет языка в банке — английский."""
from modules.graphs import state

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'

BANK = {
    'refused': {'ru': 'отказ: {reason}', 'en': 'refused: {reason}'},
    'bad_id': {'ru': '«{text}» — не id активности ({error})', 'en': '«{text}» is not an activity id ({error})'},
    'not_alive': {'ru': 'активности {id} нет среди живых', 'en': 'activity {id} is not among the living'},
    'is_room': {'ru': '{id} — комната, а не активность внутри неё', 'en': '{id} is a room, not an activity inside it'},
    'same': {'ru': 'связь активности с самой собой не нужна', 'en': 'a link of an activity to itself is not needed'},
    'other_room': {'ru': '{id} в другой комнате — это работа {tool}', 'en': '{id} is in another room — that is the job '
                                                                            'of {tool}'},
    'bad_direction': {'ru': 'направление «{value}» — одно из forward, backward, both',
                      'en': 'direction «{value}» is one of forward, backward, both'},
    'empty_description': {'ru': 'описание связи пусто: напиши, когда и что писать',
                          'en': 'the link description is empty: say when and what to write'},
    'long_description': {'ru': 'описание связи длиннее {limit} символов', 'en': 'the link description is longer than '
                                                                                '{limit} characters'},
    'no_send_tool': {'ru': 'тула отправки {tool} в системе нет', 'en': 'there is no send tool {tool} in the system'},
    'no_roles': {'ru': 'модуль ролей не загружен или без нужной функции — права раздавать некому',
                 'en': 'the roles module is not loaded or lacks the function — nobody can grant rights'},
    'grant_refused': {'ru': '{source} не может писать {target}: {reason}', 'en': '{source} cannot write to {target}: '
                                                                                '{reason}'},
    'linked': {'ru': '{source} → {target}: теперь может писать ({tool})', 'en': '{source} → {target}: may write now '
                                                                              '({tool})'},
    'already': {'ru': '{source} → {target}: уже могла писать', 'en': '{source} → {target}: could write already'},
    'unlinked': {'ru': '{source} → {target}: больше не может писать', 'en': '{source} → {target}: may not write any '
                                                                          'more'},
    'still_allowed': {'ru': '{source} → {target}: связь снята, но писать всё ещё можно по другому праву',
                      'en': '{source} → {target}: the link is removed, but writing is still allowed by another right'},
    'no_guarantee': {'ru': '{source} → {target}: связь снята; итоговый запрет не гарантирован',
                     'en': '{source} → {target}: the link is removed; a final ban is not guaranteed'},
    'nothing_to_remove': {'ru': '{source} → {target}: снимать нечего ({reason})', 'en': '{source} → {target}: '
                                                                                       'nothing to remove ({reason})'},
    # --- узлы-программы ---
    'node_no_tool': {'ru': 'тула {tool} в системе нет — узел не запущен', 'en': 'there is no tool {tool} in the system '
                                                                            '— the node is not started'},
    'node_no_inputs': {'ru': 'у тула {tool} нет входа inputs — письмо программе не передать',
                       'en': 'the tool {tool} has no inputs argument — the letter cannot reach the program'},
    'node_program': {'ru': 'программа узла', 'en': 'the node program'},
    'node_stopped': {'ru': 'узел остановлен', 'en': 'the node is stopped'},
    'node_script_replaced': {'ru': 'программа узла заменена', 'en': 'the node program is replaced'},
    'node_no_output': {'ru': 'ответ программы не разобран: в ответе тула нет результата программы — письмо не отправлено',
                       'en': 'the program answer is not parsed: the tool answer has no program result — the letter is '
                             'not sent'},
    'node_refused': {'ru': 'программа не запущена: {text}', 'en': 'the program is not run: {text}'},
    'node_too_long': {'ru': 'ответ программы длиннее {limit} символов — не отправлен',
                      'en': 'the program answer is longer than {limit} characters — not sent'},
    'node_empty_output': {'ru': 'программа вернула пустой ответ — отправлять нечего',
                          'en': 'the program returned an empty answer — nothing to send'},
    # --- проекция «Каналы связи» в ленте агента-отправителя ---
    'channels_header': {'ru': 'Каналы связи:', 'en': 'Communication channels:'},
    'channels_line': {'ru': '— {target}: {description}', 'en': '— {target}: {description}'},
    'channels_line_interroom': {'ru': '— {target} (другая комната, пиши через {tool}): {description}',
                                'en': '— {target} (another room, write with {tool}): {description}'},
}


def language():
    found, value = state.CTX.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    return value if found and isinstance(value, str) and value in BANK['refused'] else DEFAULT_LANGUAGE


def text(_key, **values):
    """Строка банка на языке системы с подстановкой."""
    bank = BANK[_key]
    template = bank.get(language()) or bank[DEFAULT_LANGUAGE]
    return template.format(**values) if values else template


def all_languages(_key):
    """Все варианты строки банка — распознать своё сообщение, написанное при другом языке системы."""
    return tuple(BANK[_key].values())


def refusal(_key, **values):
    """Честный отказ тула — текстом ответа, по вине вызвавшего."""
    return text('refused', reason=text(_key, **values))
