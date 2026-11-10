# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подставной модуль `net` стенда модуля search: асинхронный акт `net.http_client.request` с паспортом канона net §10
(`method, url, headers, body, timeout, connect_timeout, proxy, wire` → `{status, headers, body}`, заголовки — секретный
аргумент, переадресации не проходит) поверх «сети» в памяти (`web.py`). Нет страницы — `ConnectionRefusedError`
(ответ мира).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.acts import ASYNC, ActArgument

ACT = 'net.http_client.request'
_ARGUMENTS = (ActArgument('method', kind='str'), ActArgument('url', kind='str'), ActArgument('headers', secret=True),
              ActArgument('body'), ActArgument('timeout', kind='float'), ActArgument('connect_timeout', kind='float'),
              ActArgument('proxy', kind='str'), ActArgument('wire', kind='str'))


async def request(method, url, headers=None, body=None, timeout=None, connect_timeout=None, proxy=None, wire=None):
    from modules.net import web
    web.REQUESTS.append((method, url, dict(headers or {})))
    web.WIRES.append(wire)
    answer = web.PAGES.get(url.split('?', 1)[0])
    if answer is None:
        raise ConnectionRefusedError(f'no page at {url}')
    return {'status': answer['status'], 'headers': dict(answer['headers']), 'body': answer['body']}


def init(ctx):
    from modules.net import web
    web.reset()
    ctx.kernel_register_act_atomic(ACT, request, ('network', 'external'), _ARGUMENTS, ASYNC,
                                   'HTTP request over the in-memory web of the search stand')
    return None


def unload(ctx):
    from modules.net import web
    ctx.kernel_delete_act_atomic(ACT)
    web.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return None
