# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Поддельный модуль `net` стенда скачивания: подставной HTTP-сервер в памяти под настоящими именами актов
`net.http_client.request` и `net.http_client.stream.begin/next/finish`, с формой аргументов и результатов настоящих
(арх net §10). Затенить акты `net` нельзя — затеняются только акты ядра (`kernel_shadow_act_atomic`), поэтому стенд
грузит модуль с тем же именем (модуль скачивания требует `net` в `requires_modules`).

Что умеет «сервер» (`SERVER[адрес]` — словарь): `data` (тело), `type` (Content-Type), `headers` (ещё заголовки),
`ranges` (понимает ли Range; по умолчанию да), `status` (ответить кодом без тела), `redirect` (адрес переадресации;
код — `redirect_status`, по умолчанию 302), `head_status` (ответ на HEAD, например 405), `piece` (байт на порцию),
`hold_at` (на этой позиции порция ждёт `release()`), `fail_next` (следующий `next` после захода — обрыв
`ConnectionResetError`), `fail_at` (обрыв, когда позиция дошла до этого места; срабатывает один раз),
`wrong_start` (206 с чужим началом `Content-Range`), `need_cookie` (без этой подстроки в `Cookie` — 403); у `status`
и `redirect` — тоже `headers` (и `data` у `status`). `LOG` — запросы (метод, адрес, заголовки); `WIRES` — аргумент
`wire` каждого запроса; `HELD` — порция ждёт. Публичная `net_chrome_version` — `CHROME_VERSION`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.acts import ActArgument
from kernel.modules import FUNCTION_ATOMIC
from sync.async_floor import AsyncManualResetEvent

SERVER = {}
LOG = []
WIRES = []
CHROME_VERSION = [156]
HELD = []
GATE = []
#: Квант ожидания удержанной порции, секунды (опрос «отпустили ли»).
QUANTUM = 0.02

_REQUEST = (
    ActArgument('method', kind='str'), ActArgument('url', kind='str'), ActArgument('headers', secret=True),
    ActArgument('body'), ActArgument('timeout', kind='float'), ActArgument('connect_timeout', kind='float'),
    ActArgument('proxy', kind='str'), ActArgument('wire', kind='str'))
CATEGORIES = ('network', 'external')


def reset():
    SERVER.clear()
    LOG.clear()
    WIRES.clear()
    CHROME_VERSION[:] = [156]
    HELD.clear()
    GATE[:] = [AsyncManualResetEvent(name='fake_net.hold')]


def release():
    GATE[0].set()


def _range_start(headers):
    for name, value in (headers or {}).items():
        if name.lower() == 'range' and value.startswith('bytes=') and value.endswith('-'):
            return int(value[len('bytes='):-1])
    return None


def _header(headers, name):
    return next((value for key, value in (headers or {}).items() if key.lower() == name), '')


def _answer(method, url, headers):
    """→ (код, заголовки, тело, ресурс)."""
    LOG.append((method, url, dict(headers or {})))
    found = SERVER.get(url)
    if found is None:
        return 404, {}, b'', None
    if found.get('need_cookie') and found['need_cookie'] not in _header(headers, 'cookie'):
        return 403, {}, b'', found
    if 'redirect' in found:
        return found.get('redirect_status', 302), {'location': found['redirect'], **found.get('headers', {})}, b'', \
            found
    if method == 'HEAD' and found.get('head_status'):
        return found['head_status'], {}, b'', found
    if found.get('status'):
        out = dict(found.get('headers', {}))
        return found['status'], out, (b'' if method == 'HEAD' else found.get('data', b'')), found
    data = found.get('data', b'')
    out = {}
    if found.get('type'):
        out['content-type'] = found['type']
    out.update(found.get('headers', {}))
    if found.get('ranges', True):
        out.setdefault('accept-ranges', 'bytes')
    start = _range_start(headers)
    if start is not None and found.get('ranges', True):
        if start >= len(data):
            out['content-range'] = f'bytes */{len(data)}'
            return 416, out, b'', found
        shown = start + 1 if found.get('wrong_start') else start
        out['content-range'] = f'bytes {shown}-{len(data) - 1}/{len(data)}'
        out['content-length'] = str(len(data) - start)
        return 206, out, data[start:], found
    out['content-length'] = str(len(data))
    return 200, out, (b'' if method == 'HEAD' else data), found


async def request(method, url, headers=None, body=b'', timeout=None, connect_timeout=None, proxy=None, wire=None):
    WIRES.append(wire)
    status, out, data, _ = _answer(method, url, headers)
    return {'status': status, 'headers': out, 'body': data}


async def stream_begin(method, url, headers=None, body=b'', timeout=None, connect_timeout=None, proxy=None, wire=None,
                       *, quarantine):
    WIRES.append(wire)
    status, out, data, found = _answer(method, url, headers)
    start = _range_start(headers) if status == 206 else 0
    talon = quarantine.issue_talon({'data': data, 'pos': 0, 'start': start or 0, 'found': found or {}})
    return {'talon': talon, 'status': status, 'headers': out}


async def stream_next(talon, *, quarantine):
    stream = quarantine.by_talon(talon)
    found = stream['found']
    if found.pop('fail_next', False):
        raise ConnectionResetError('fake server: connection reset')
    absolute = stream['start'] + stream['pos']
    hold = found.get('hold_at')
    if hold is not None and absolute >= hold and not found.get('held_once'):
        found['held_once'] = True
        HELD.append(absolute)
        while not await GATE[0].try_wait_for(QUANTUM):
            pass
    fail = found.get('fail_at')
    if fail is not None and absolute >= fail:
        found.pop('fail_at')
        raise ConnectionResetError('fake server: connection reset')
    piece = found.get('piece', 4)
    chunk = stream['data'][stream['pos']:stream['pos'] + piece]
    stream['pos'] += len(chunk)
    return {'data': chunk, 'done': stream['pos'] >= len(stream['data'])}


async def stream_finish(talon, *, quarantine):
    quarantine.try_revoke_talon(talon)
    return None


ACTS = (
    ('net.http_client.request', request, _REQUEST),
    ('net.http_client.stream.begin', stream_begin, _REQUEST),
    ('net.http_client.stream.next', stream_next, (ActArgument('talon', kind='talon'),)),
    ('net.http_client.stream.finish', stream_finish, (ActArgument('talon', kind='talon'),)),
)


def net_chrome_version():
    return CHROME_VERSION[0]


def init(ctx):
    reset()
    for name, body, arguments in ACTS:
        ctx.kernel_register_act_atomic(name, body, CATEGORIES, arguments, 'async', 'fake: ' + name)
    ctx.kernel_register_public_function_atomic('net_chrome_version', net_chrome_version, 'fake: версия Chrome',
                                               FUNCTION_ATOMIC)


def unload(ctx):
    ctx.kernel_unregister_public_function_atomic('net_chrome_version')
    for name, _, _ in reversed(ACTS):
        ctx.kernel_delete_act_atomic(name)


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
