# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты ответов и отказов тулов модуля на двух языках (навык `tools` §9а: тул сам ничего не переводит — банк и язык
системы). Язык — глобальная переменная `kernel_language`; нет языка в банке — английский."""
from modules.basic_tools import state

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'

BANK = {
    # --- общее ---
    'refused': {'ru': 'отказ: {reason}', 'en': 'refused: {reason}'},
    'bad_id': {'ru': 'идентификатор «{text}» не разобран: {error}', 'en': 'identifier «{text}» is not valid: {error}'},
    'no_content': {'ru': 'нужен текст и/или чанки (text and/or chunks)', 'en': 'give text and/or chunks'},
    'gone': {'ru': 'активности {target} уже нет', 'en': 'activity {target} no longer exists'},
    'outside': {'ru': '{target} вне твоей комнаты — это территория тулов _interroom',
                'en': '{target} is outside your room — that is the territory of the _interroom tools'},
    'bad_flag': {'ru': 'аргумент {name} — true или false, получено «{value}»',
                 'en': 'argument {name} is true or false, got «{value}»'},
    'bad_number': {'ru': 'аргумент {name} — число больше нуля, получено «{value}»',
                   'en': 'argument {name} is a number above zero, got «{value}»'},
    # --- доставка ---
    'delivered': {'ru': 'доставлено {target}: сообщение {message}', 'en': 'delivered to {target}: message {message}'},
    'delivered_before': {'ru': 'уже доставлено раньше (отметка в собственной ленте), повтора нет',
                         'en': 'already delivered earlier (the mark is in the own feed), not repeated'},
    'mark_delivered': {'ru': 'доставлено: {target}, сообщение {message}', 'en': 'delivered: {target}, message {message}'},
    'mark_delivered_all': {'ru': 'доставлено {count} адресатам', 'en': 'delivered to {count} recipients'},
    'delivered_all': {'ru': 'доставлено {count} адресатам: {targets}',
                      'en': 'delivered to {count} recipient(s): {targets}'},
    'nobody': {'ru': 'доставлять некому: в комнате нет других агентов', 'en': 'nobody to deliver to: no other agents in the room'},
    'cancel_delivered': {'ru': 'отмена доставлена: {targets}', 'en': 'cancellation delivered to: {targets}'},
    'not_a_wait': {'ru': '{target} — не ожидание этого модуля и не вызвавший живого ожидания в твоей комнате',
                   'en': '{target} is not a wait of this module nor the caller of a live wait in your room'},
    'no_flags': {'ru': 'хотя бы один из флагов agents или tools должен быть истинным',
                 'en': 'at least one of agents or tools must be true'},
    'parent_found': {'ru': 'ближайший живой предок: {parent} ({kind})', 'en': 'nearest live ancestor: {parent} ({kind})'},
    'receipt_size': {'ru': '; знаков: {chars}, строк: {lines}', 'en': '; characters: {chars}, lines: {lines}'},
    'receipt_whole': {'ru': '; текст «{text}»', 'en': '; text «{text}»'},
    'receipt_edges': {'ru': '; начало «{head}», конец «{tail}»', 'en': '; starts «{head}», ends «{tail}»'},
    'receipt_chunks': {'ru': '; вложений: {count}', 'en': '; attachments: {count}'},
    'letter_variants': {'ru': 'варианты ответа:', 'en': 'answer options:'},
    'no_parent': {'ru': 'у корневой активности родителя внутри комнаты нет: наружу уходит только итог',
                  'en': 'the root activity has no parent inside the room: only the final result leaves'},
    'no_parent_kind': {'ru': 'подходящего живого предка в комнате нет', 'en': 'no suitable live ancestor inside the room'},
    'no_parent_anywhere': {'ru': 'подходящего живого предка нет ни в этом мире, ни выше: ты в самом верху дерева',
                           'en': 'no suitable live ancestor in this world or above: you are at the top of the tree'},
    'caller_gone': {'ru': 'вызвавшего уже нет', 'en': 'the caller no longer exists'},
    # --- межкомнатное ---
    'delivered_local': {'ru': 'доставлено локально {target}: сообщение {message}',
                        'en': 'delivered locally to {target}: message {message}'},
    'delivered_world': {'ru': 'доставлено в мире {world}: {details}', 'en': 'delivered in world {world}: {details}'},
    'worlds_silent': {'ru': 'адресата {target} нет в ответивших мирах, а к сроку {seconds} с не ответили: {silent}',
                      'en': 'no answering world has {target}, and these did not answer within {seconds} s: {silent}'},
    'world_error': {'ru': 'мир {world} ответил ошибкой: {error}', 'en': 'world {world} answered with an error: {error}'},
    'request_refused': {'ru': 'запрос мирам отклонён ядром: {error}',
                        'en': 'the request to the worlds was refused by the kernel: {error}'},
    'delivered_all_worlds': {'ru': 'доставлено: здесь — {local}; по мирам — {worlds}',
                             'en': 'delivered: here — {local}; by worlds — {worlds}'},
    'no_other_worlds': {'ru': 'других миров нет', 'en': 'no other worlds'},
    'world_count': {'ru': '{world}: {count}', 'en': '{world}: {count}'},
    'worlds_unanswered': {'ru': 'не ответили за {seconds} с: {silent}', 'en': 'did not answer within {seconds} s: {silent}'},
    # --- фоновый запуск ---
    'started': {'ru': 'запущено: {tool}, активность {child}; результат придёт позже',
                'en': 'started: {tool}, activity {child}; the result arrives later'},
    'started_before': {'ru': 'запущено раньше: вызов {tool} уже в собственной ленте, повтора нет',
                       'en': 'started earlier: the call of {tool} is already in the own feed, not repeated'},
    'not_started': {'ru': 'вызов {tool} передан, но тул пока не запущен; ответ на вызов: {answer}',
                    'en': 'the call of {tool} is handed over, but the tool is not started yet; answer to the call: {answer}'},
    # --- ожидание ---
    'already_finished': {'ru': 'активность {target} уже завершена', 'en': 'activity {target} has already finished'},
    'not_agent': {'ru': '{target} — не агент (wait_agent ждёт агентов)', 'en': '{target} is not an agent (wait_agent waits for agents)'},
    'not_tool': {'ru': '{target} — не тул (wait_tool ждёт тулы и комнаты)', 'en': '{target} is not a tool (wait_tool waits for tools and rooms)'},
    'progress': {'ru': 'ожидание {target}: прошло {elapsed}/{total} с', 'en': 'waiting for {target}: {elapsed}/{total} s elapsed'},
    'finished': {'ru': 'завершена {target}; последнее сообщение: ', 'en': 'finished: {target}; last message: '},
    'finished_empty': {'ru': 'завершена {target}, не оставив сообщений', 'en': 'finished: {target}, leaving no messages'},
    'cancelled': {'ru': 'ожидание прервано оператором', 'en': 'the wait was cancelled by the operator'},
    'interrupted': {'ru': 'ожидание прервано: в ленте появилось новое сообщение',
                    'en': 'the wait was interrupted: a new message appeared in the feed'},
    'timed_out': {'ru': 'не дождался {target} за {seconds} с', 'en': 'timed out after {seconds} s waiting for {target}'},
    'wait_ceiling': {'ru': '{target} ещё не завершился, прошло {seconds} с — можно ждать снова',
                     'en': '{target} is still running after {seconds} s — you may wait again'},
    'unloading': {'ru': 'ожидание прервано выгрузкой модуля', 'en': 'the wait was interrupted by the module unload'},
    # --- лента ---
    'replaced': {'ru': 'сообщение {message} заменено', 'en': 'message {message} replaced'},
    'removed': {'ru': 'сообщение {message} удалено', 'en': 'message {message} removed'},
    'no_message': {'ru': 'в ленте {target} нет сообщения {message}', 'en': 'no message {message} in the feed of {target}'},
    'protected': {'ru': 'сообщение защищено: ключ {key}', 'en': 'the message is protected: key {key}'},
    'generation_changed': {'ru': 'сообщение изменилось во время правки — перечитай',
                           'en': 'the message changed while editing — re-read it'},
    'not_anywhere': {'ru': 'активности {target} нет ни в одном мире', 'en': 'activity {target} exists in no world'},
    'world_unanswered': {'ru': 'активности {target} нет здесь, а {count} мир(ов) не ответили',
                         'en': '{target} is not here, and {count} world(s) did not answer'},
    'tree_busy': {'ru': 'дерево миров занято: грант мирового лока не получен за {seconds} с',
                  'en': 'the world tree is busy: no world lock grant within {seconds} s'},
    'no_matches': {'ru': 'совпадений нет', 'en': 'no matches'},
    'matches': {'ru': 'совпадений: {count}{more}', 'en': '{count} match(es){more}'},
    'matches_more': {'ru': ' (показаны первые {limit})', 'en': ' (first {limit} shown)'},
    'bad_mode': {'ru': 'аргумент mode — plain, nocase или wildcard', 'en': 'argument mode is plain, nocase or wildcard'},
    'query_too_long': {'ru': 'запрос длиннее {limit} символов', 'en': 'the query is longer than {limit} characters'},
    # --- дерево ---
    'no_descendants': {'ru': 'живых потомков нет', 'en': 'no live descendants'},
    # --- настройки ---
    'language_accepted': {'ru': 'принято: язык «{language}» вступит после перезапуска',
                          'en': 'accepted: language «{language}» will take effect after restart'},
    'language_applied': {'ru': 'применено: язык «{language}»', 'en': 'applied: language «{language}»'},
    'config_refused': {'ru': '{name}: {reason}', 'en': '{name}: {reason}'},
    'settings_written': {'ru': 'записано; вступит после перезапуска: {pending}; применено сразу: {applied}; отклонено: {refused}',
                         'en': 'written; pending after restart: {pending}; applied now: {applied}; refused: {refused}'},
    'settings_nothing': {'ru': 'изменений нет — значения уже такие', 'en': 'nothing changed — the values are already so'},
    'settings_stale': {'ru': 'настройки изменились во время записи — повтори вызов',
                       'en': 'the settings changed while being written — repeat the call'},
    'settings_bad_changes': {'ru': 'changes — словарь YAML «ключ: значение» (ключ — как в ответе read_settings, null — '
                                   'вернуть умолчание): {error}',
                             'en': 'changes is a YAML mapping «key: value» (the key as in a read_settings answer, null '
                                   'returns the default): {error}'},
    'settings_bad_value': {'ru': '{key}: {error}', 'en': '{key}: {error}'},
    'settings_bad_operation': {'ru': 'Некорректная операция изменения поля настроек.',
                               'en': 'Invalid settings field edit.'},
    'settings_field_conflict': {'ru': 'Поле изменилось после чтения. Сохранённое значение нужно сверить с черновиком.',
                                'en': 'This field changed since it was read. Check the saved value against your draft.'},
    'settings_secret_value': {'ru': '{key} — секрет: значением настроек не задаётся, оно легло бы в ленту открытым; задай '
                                    'его тулом write_secret_setting',
                              'en': '{key} is a secret: it is not set as a settings value, it would lie in the feed in the '
                                    'open; set it with the tool write_secret_setting'},
    'settings_module_critical': {'ru': '{key}: модуль {module} критический — без него система не живёт, тулом он не '
                                       'выключается',
                                 'en': '{key}: the module {module} is critical — the system does not live without it, '
                                       'the tool does not switch it off'},
    'secret_set': {'ru': 'задан', 'en': 'set'},
    'secret_unset': {'ru': 'не задан', 'en': 'not set'},
    'secret_written': {'ru': 'записано: секрет «{field}» модуля «{target}» — действует сразу',
                       'en': 'written: secret «{field}» of module «{target}» — in effect at once'},
    'secret_erased': {'ru': 'стёрто: секрет «{field}» модуля «{target}»', 'en': 'erased: secret «{field}» of module «{target}»'},
    'secret_kernel': {'ru': 'у ядра секретных полей нет — target: имя модуля', 'en': 'the kernel has no secret fields — target: a module name'},
    'secret_bad_field': {'ru': 'field — путь поля через точку, например providers.lmstudio.token',
                         'en': 'field is the dotted path of the field, e.g. providers.lmstudio.token'},
    'none': {'ru': 'нет', 'en': 'none'},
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
    """Честный отказ тула — текст ответа, не исключение: ошибки тел критического модуля — не для отказов."""
    return text('refused', reason=text(_key, **values))
