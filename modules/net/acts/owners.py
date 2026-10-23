# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обёртки актов `net` (навык `acts` §9): внутренняя среда до и после тела — владелец ресурса из контекста действия,
числа настроек модуля, оповещения оператору. Внешнего мира и карантина обёртки не трогают; тело зовётся ровно раз.

Владелец (арх net §10 «Владение ресурсами»): ближайший кадр с активностью — исполнение тула вызывающего; кадра с
активностью нет (задача модуля, обработчик) — модуль вызывающего (кадр акта)."""
from kernel.action_context import FRAME_ACT
from kernel.acts.errors import ActRefusedTypeError
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from modules.net import state
from modules.net.acts.server.bodies import TlsConfigError

#: Не чаще раза в столько секунд — оповещение о давлении на потолок соединений одного слушателя (это сигнал, не поток).
LIMIT_NOTICE_INTERVAL = 10.0


def owner():
    """`(модуль, id активности текстом | None)` вызывающего акт."""
    module = None
    activity = None
    for frame in reversed(state.CTX.kernel_get_action_context_atomic()):
        if module is None and frame.kind == FRAME_ACT:
            module = frame.module
        if activity is None and frame.activity is not None:
            activity = frame.activity.value
    return module, activity


def fill(args, count, act):
    """Позиционные аргументы акта, добитые `None` до полного паспорта (необязательные — в хвосте)."""
    if len(args) > count:
        raise ActRefusedTypeError(f'{act}: аргументов {len(args)}, паспорт — {count}')
    return tuple(args) + (None,) * (count - len(args))


async def listen_wrapper(*args, call_body, raise_external_touched):
    args = fill(args, 8, 'net.http_server.listen')
    module, activity = owner()
    settings = state.SETTINGS
    try:
        return await call_body(*args, settings.server_numbers(), settings.server.default_bind, module, activity)
    except TlsConfigError as error:
        state.CTX.kernel_notify_atomic(SEVERITY_ERROR, 'net.tls_config_error',
                                       f'слушатель на порту {args[0]}: {error}')
        raise
    except OSError as error:
        state.CTX.kernel_notify_atomic(SEVERITY_ERROR, 'net.port_bind_failed',
                                       f'порт {args[0]} ({args[1] or settings.server.default_bind}) занять не удалось: '
                                       f'{type(error).__name__}: {error.strerror or error}')
        raise


async def accept_next_wrapper(*args, call_body, raise_external_touched):
    try:
        result = await call_body(*args)
    except ConnectionAbortedError as error:
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'net.listener_died', str(error))
        raise
    notices = result.pop('_notices', None)
    if notices and notices['limit_hits']:
        _limit_notice(notices)
    return result


def _limit_notice(notices):
    key = (notices['address'], notices['port'])
    now = state.CTX.kernel_get_coarse_time_atomic().monotonic
    _found, last = state.LIMIT_NOTICES.try_get(key)
    if last is not None and now - last < LIMIT_NOTICE_INTERVAL:
        return
    state.LIMIT_NOTICES.set(key, now)
    state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'net.connection_limit',
                                   f'слушатель {key[0]}:{key[1]}: отвергнуто входящих сверх потолка — '
                                   f'{notices["limit_hits"]}')


async def request_wrapper(*args, call_body, raise_external_touched):
    """`net.http_client.request`: числа клиента и строка прокси настроек (ресурс не переживает акт — владельца нет)."""
    args = fill(args, 7, 'net.http_client.request')
    settings = state.SETTINGS
    return await call_body(*args, settings.client_numbers(), settings.client.proxy)


async def stream_begin_wrapper(*args, call_body, raise_external_touched):
    """`net.http_client.stream.begin`: числа клиента, строка прокси, владелец открытого ответа."""
    args = fill(args, 7, 'net.http_client.stream.begin')
    module, activity = owner()
    settings = state.SETTINGS
    return await call_body(*args, settings.client_numbers(), settings.client.proxy, module, activity)


async def tcp_connect_wrapper(*args, call_body, raise_external_touched):
    """`net.tcp.connect`: числа клиента (срок по умолчанию) и владелец соединения."""
    args = fill(args, 4, 'net.tcp.connect')
    module, activity = owner()
    return await call_body(*args, state.SETTINGS.client_numbers(), module, activity)


async def tcp_listen_wrapper(*args, call_body, raise_external_touched):
    """`net.tcp.listen`: числа сервера, адрес по умолчанию, владелец; порт не занят — оповещение оператору."""
    args = fill(args, 4, 'net.tcp.listen')
    module, activity = owner()
    settings = state.SETTINGS
    try:
        return await call_body(*args, settings.server_numbers(), settings.server.default_bind, module, activity)
    except OSError as error:
        state.CTX.kernel_notify_atomic(SEVERITY_ERROR, 'net.port_bind_failed',
                                       f'порт TCP {args[0]} ({args[1] or settings.server.default_bind}) занять не '
                                       f'удалось: {type(error).__name__}: {error.strerror or error}')
        raise


async def ws_connect_wrapper(*args, call_body, raise_external_touched):
    """`net.ws.connect`: числа клиента, строка прокси настроек, владелец веб-сокета."""
    args = fill(args, 4, 'net.ws.connect')
    module, activity = owner()
    settings = state.SETTINGS
    return await call_body(*args, settings.client_numbers(), settings.client.proxy, module, activity)


async def upgrade_ws_wrapper(*args, call_body, raise_external_touched):
    """`net.http_server.upgrade_ws`: числа сервера (потолок сообщения); владелец — у слушателя сессии."""
    args = fill(args, 2, 'net.http_server.upgrade_ws')
    return await call_body(*args, state.SETTINGS.server_numbers())
