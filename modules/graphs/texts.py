# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты ответов, отказов и проекции «Каналы связи» на двух языках (навык `tools` §9а: банк и язык системы). Язык —
глобальная `kernel_language`; нет языка в банке — английский."""
from modules.graphs import state

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'

BANK = {
    'refused': {'ru': 'отказ: {reason}', 'en': 'refused: {reason}'},
    'graph_started': {'ru': 'граф запущен в своей комнате {room}; его ответ придёт отдельным сообщением, когда граф '
                            'закончит работу — ждать и опрашивать не нужно',
                      'en': 'the graph is started in its own room {room}; its answer will come as a separate message when '
                            'the graph finishes — no need to wait or poll'},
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
    'node_no_inputs': {'ru': 'у тула {tool} нет входа {argument} — письмо программе не передать',
                       'en': 'the tool {tool} has no {argument} argument — the letter cannot reach the program'},
    'node_bad_choice': {'ru': '{name} «{value}» — одно из: {known}', 'en': '{name} «{value}» is one of: {known}'},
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
    # --- граф ---
    'graph_bad_yaml': {'ru': 'описание графа — не YAML: {error}', 'en': 'the graph description is not YAML: {error}'},
    'graph_no_nodes': {'ru': 'в описании нет списка nodes', 'en': 'the description has no nodes list'},
    'graph_too_few_nodes': {'ru': 'в графе меньше {minimum} узлов. Граф — это несколько участников, которые передают '
                                  'работу друг другу по связям (пишущий → проверяющий → правящий). Одна задача — '
                                  'подагент (create_agent); один скрипт — тул исполнения кода (run_python), а не граф',
                            'en': 'the graph has fewer than {minimum} nodes. A graph is several participants passing work '
                                  'to each other over links (writer → reviewer → fixer). One task is a sub-agent '
                                  '(create_agent); one script is a code tool (run_python), not a graph'},
    'graph_no_agents': {'ru': 'в графе нет ни одного агента. Граф нужен, чтобы агенты обменивались работой (узлы-'
                              'программы им помогают: считают, фильтруют, проверяют); цепочку одних скриптов запускай '
                              'тулом исполнения кода (run_python), а не графом',
                        'en': 'the graph has no agent. A graph is for agents exchanging work (program nodes help them: '
                              'count, filter, check); run a chain of scripts alone with a code tool (run_python), not a '
                              'graph'},
    'graph_bad_links': {'ru': 'links — список связей', 'en': 'links is a list of links'},
    'graph_too_many_nodes': {'ru': 'узлов больше {limit}', 'en': 'more than {limit} nodes'},
    'graph_too_many_links': {'ru': 'связей больше {limit}', 'en': 'more than {limit} links'},
    'graph_node_without_name': {'ru': 'у узла нет имени (name)', 'en': 'a node has no name'},
    'graph_duplicate_name': {'ru': 'имя «{name}» встречается дважды', 'en': 'the name «{name}» occurs twice'},
    'graph_unknown_node': {'ru': 'узел «{name}»: вида «{kind}» нет; есть: {known}',
                           'en': 'node «{name}»: there is no kind «{kind}»; known: {known}'},
    'graph_agent_empty': {'ru': 'агенту «{name}» нужна роль (role) или промпт (prompt)',
                          'en': 'the agent «{name}» needs a role or a prompt'},
    'graph_bad_link': {'ru': 'связь {link}: between — два имени', 'en': 'link {link}: between is two names'},
    'graph_link_without_description': {'ru': 'связь {link}: нет description — когда и что писать',
                                       'en': 'link {link}: no description — when and what to write'},
    'graph_unknown_end': {'ru': 'в связях — неизвестное имя «{name}»', 'en': 'the links name an unknown «{name}»'},
    'graph_not_text': {'ru': 'описание графа — текст YAML', 'en': 'the graph description is YAML text'},
    'graph_too_long': {'ru': 'описание графа длиннее {limit} символов', 'en': 'the graph description is longer than '
                                                                            '{limit} characters'},
    'graph_bad_additional_roles': {'ru': 'агент «{name}»: additional_roles — список имён ролей',
                                   'en': 'agent «{name}»: additional_roles is a list of role names'},
    'graph_bad_direction': {'ru': 'связь {link}: direction «{value}» — одно из forward, backward, both',
                            'en': 'link {link}: direction «{value}» is one of forward, backward, both'},
    'graph_self_link': {'ru': 'связь узла «{name}» с самим собой', 'en': 'a link of the node «{name}» to itself'},
    'graph_node_not_started': {'ru': 'узел «{name}» не запустился: {reason}', 'en': 'the node «{name}» did not start: '
                                                                                  '{reason}'},
    'graph_node_gone': {'ru': 'узел «{name}» исчез во время создания', 'en': 'the node «{name}» vanished during '
                                                                            'creation'},
    'graph_failed': {'ru': 'граф не создан: {reason}', 'en': 'the graph is not created: {reason}'},
    'graph_created': {'ru': 'граф создан: узлов {count}', 'en': 'the graph is created: {count} nodes'},
    'graph_nobody_to_forward': {'ru': 'письмо графу некому передать: у графа нет исходящих связей',
                                'en': 'nobody to pass the letter to: the graph has no outgoing links'},
    # --- разовые записки агентам о новой и снятой связи (notes.py) ---
    'note_can_write': {'ru': 'Теперь ты можешь писать {target} с помощью тула {tool}.',
                       'en': 'Now you can write to {target} with the tool {tool}.'},
    'note_can_be_written': {'ru': 'Теперь {source} может тебе писать.', 'en': 'Now {source} can write to you.'},
    'note_dialog_start': {'ru': 'Теперь вы с {other} можете общаться (тул {tool}). Начни разговор ты — напиши {other} '
                                'первым.',
                          'en': 'Now you and {other} can talk (the tool {tool}). You start the conversation — write to '
                                '{other} first.'},
    'note_dialog_wait': {'ru': 'Теперь вы с {other} можете общаться (тул {tool}). Разговор начнёт {other} — первым ему '
                               'не пиши, отвечай на его сообщения.',
                         'en': 'Now you and {other} can talk (the tool {tool}). {other} will start the conversation — '
                               'do not write first, answer their messages.'},
    'note_no_more_write': {'ru': 'Ты больше не можешь писать {target}.', 'en': 'You can no longer write to {target}.'},
    'note_no_more_written': {'ru': '{source} больше не может писать тебе.',
                             'en': '{source} can no longer write to you.'},
    'note_no_more_dialog': {'ru': 'Ты больше не можешь общаться с {other}.',
                            'en': 'You can no longer talk to {other}.'},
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
