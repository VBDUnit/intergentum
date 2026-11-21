# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты модуля MCP для агентов (ответы и ошибки аватаров) на языке системы: глобальная переменная `kernel_language`;
нет языка в банке — английский. Тексты описаний тулов MCP не переводятся: у MCP-сервера один язык, и он его."""
from modules.mcp_tools import state

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'

BANK = {
    'effective_limits': {'ru': 'Таймаут {timeout} с (0 — без срока), порог текстового вывода {output} КиБ.',
                         'en': 'Timeout {timeout} s (0 means no timeout), inline output threshold {output} KiB.'},
    'output_attachment': {'ru': 'Полный текст ответа ({size} байт) во вложении {name}. Читайте его порциями.',
                          'en': 'The full response text ({size} bytes) is attached as {name}. Read it in parts.'},
    'skill_list_unavailable': {'ru': 'Список тулов пока недоступен.', 'en': 'The tool list is currently unavailable.'},
    'skill_bad_schema': {'ru': 'Не удалось разобрать схему аргументов.', 'en': 'The argument schema could not be read.'},
    'skill_not_registered': {'ru': 'Регистрация тула не состоялась. Подробности в оповещениях.',
                             'en': 'Tool registration failed. See notifications for details.'},
    'skill_tool_constraints': {'ru': 'Право на этот тул не выдаётся. Подробности указаны рядом с аргументами.',
                               'en': 'Permission to use this tool is withheld. See the argument details.'},
    'skill_required': {'ru': 'Обязательный аргумент', 'en': 'Required argument'},
    'skill_missing_constraint': {'ru': 'Введите ограничение для обязательного аргумента.',
                                 'en': 'Enter a constraint for this required argument.'},
    'skill_bad_constraint': {'ru': 'Неверное дерево утверждений — {reason}',
                             'en': 'Invalid assertion tree — {reason}'},
    'tool_description': {'ru': 'Тул {tool} MCP-сервера {server}.', 'en': 'Tool {tool} of the MCP server {server}.'},
    'argument_description': {'ru': 'Аргумент {argument} тула MCP.', 'en': 'Argument {argument} of the MCP tool.'},
    'server_down': {'ru': 'сервер MCP {server} упал: {reason}', 'en': 'MCP server {server} is down: {reason}'},
    'server_not_liftable': {'ru': 'сервер MCP {server} недоступен, поднять его модуль не может: {reason}',
                            'en': 'MCP server {server} is unavailable and cannot be started by the module: {reason}'},
    'server_start_failed': {'ru': 'сервер MCP {server} не поднялся: {reason}',
                            'en': 'MCP server {server} failed to start: {reason}'},
    'oauth_login': {'ru': 'сервер MCP {server} требует входа (401). Передайте человеку ссылку — пусть откроет её в '
                          'браузере и войдёт, затем повторите вызов: {url}',
                    'en': 'MCP server {server} needs a sign-in (401). Give a person this link to open in a browser and '
                          'sign in, then repeat the call: {url}'},
    'oauth_failed': {'ru': 'сервер MCP {server} требует входа (401), вход OAuth не удался: {reason}',
                     'en': 'MCP server {server} needs a sign-in (401), the OAuth sign-in failed: {reason}'},
    'oauth_slow': {'ru': 'сервер авторизации не ответил вовремя', 'en': 'the authorization server did not answer in time'},
    'status_ready': {'ru': 'работает, тулов: {count}', 'en': 'running, tools: {count}'},
    'status_starting': {'ru': 'поднимается', 'en': 'starting'},
    'status_failed': {'ru': 'не работает: {reason}', 'en': 'not running: {reason}'},
    'status_down': {'ru': 'не запущен', 'en': 'not started'},
    'status_off': {'ru': 'выключен здесь', 'en': 'switched off here'},
    'status_off_config': {'ru': 'выключен в своём конфиге', 'en': 'disabled in its own config'},
    'status_login': {'ru': 'нужен вход (ссылка — в оповещениях)', 'en': 'sign-in needed (the link is in notifications)'},
    'status_gone': {'ru': 'нет в конфигах', 'en': 'not in the configs'},
    'import_found': {'ru': 'найдено, выключено', 'en': 'found, off'},
    'import_found_servers': {'ru': 'найдено, выключено — серверы: {servers}', 'en': 'found, off — servers: {servers}'},
    'import_connected_list': {'ru': 'подключено серверов: {count} — {servers}', 'en': 'servers connected: {count} — {servers}'},
    'import_more': {'ru': 'ещё {count}', 'en': '{count} more'},
    'import_connected': {'ru': 'подключено серверов: {count}', 'en': 'servers connected: {count}'},
    'import_error': {'ru': 'ошибка: {reason}', 'en': 'error: {reason}'},
    'stderr': {'ru': 'последнее, что сервер написал в stderr:\n{tail}',
               'en': 'the last the server wrote to stderr:\n{tail}'},
    'tool_gone': {'ru': 'тул {tool} больше не предоставляется сервером MCP {server}',
                  'en': 'tool {tool} is no longer provided by the MCP server {server}'},
    'remote_error': {'ru': 'Сервер MCP ответил ошибкой {code}: {message}',
                     'en': 'The MCP server answered with error {code}: {message}'},
    'tool_error': {'ru': 'Тул MCP сообщил об ошибке:', 'en': 'The MCP tool reported an error:'},
    'bad_arguments': {'ru': 'Аргументы не подходят под схему тула MCP: {issues}',
                      'en': 'The arguments do not match the MCP tool schema: {issues}'},
    'encoding_refused': {'ru': 'аргумент {argument}: сервер ждёт кодировку {encoding}, модуль отдаёт только base64',
                         'en': 'argument {argument}: the server expects the {encoding} encoding, the module sends base64 only'},
    'one_chunk': {'ru': 'аргумент {argument}: нужно ровно одно вложение, передано {count}',
                  'en': 'argument {argument}: exactly one attachment is needed, {count} given'},
    'binary_out_too_big': {'ru': 'аргумент {argument}: вложение {size} байт превышает лимит MCP-транспорта {limit} байт; '
                                 'сервер локальный — сохрани файлом и передай путь',
                           'en': 'argument {argument}: the attachment of {size} bytes exceeds the MCP transport limit of '
                                 '{limit} bytes; for a local server save it as a file and pass the path'},
    'structured_invalid': {'ru': '(структура ответа не по схеме сервера: {issues})',
                           'en': '(the answer structure does not match the server schema: {issues})'},
    'empty_result': {'ru': 'Тул MCP ничего не вернул.', 'en': 'The MCP tool returned nothing.'},
    'binary_dropped': {'ru': '[бинарный ответ {size} байт отброшен: сверх лимита {limit} байт]',
                       'en': '[binary answer of {size} bytes dropped: over the {limit} bytes limit]'},
    'unknown_block': {'ru': '[блок ответа MCP вида {kind}: {raw}]', 'en': '[MCP answer block of kind {kind}: {raw}]'},
    'resource_link': {'ru': 'ссылка на ресурс: {uri}', 'en': 'resource link: {uri}'},
    'progress': {'ru': 'Прогресс: {progress}{total}{message}', 'en': 'Progress: {progress}{total}{message}'},
    'sampling_refused': {'ru': 'запрос к модели отклонён: {reason}', 'en': 'model request refused: {reason}'},
    'call_timeout': {'ru': 'сервер MCP {server} не ответил за {seconds} с', 'en': 'MCP server {server} did not answer in {seconds} s'},
    'aborted_by_restore': {'ru': 'Вызов MCP-тула {tool} сервера {server} прерван восстановлением из снимка: внешний '
                                 'сервер мог успеть выполнить действие, автоповтор небезопасен. Проверь состояние и '
                                 'повтори при нужде.',
                           'en': 'The call of MCP tool {tool} of server {server} was interrupted by a snapshot restore: '
                                 'the external server may have done the action already, an automatic retry is unsafe. '
                                 'Check the state and repeat if needed.'},
}


def language():
    found, value = state.CTX.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    return value if found and isinstance(value, str) and value in BANK['server_down'] else DEFAULT_LANGUAGE


def text(_key, **values):
    """Строка банка на языке системы с подстановкой."""
    bank = BANK[_key]
    template = bank.get(language()) or bank[DEFAULT_LANGUAGE]
    return template.format(**values) if values else template


def both(_key, **values):
    """Словарь языков `{ru, en}` для описаний регистрации."""
    return {language: template.format(**values) for language, template in BANK[_key].items()}
