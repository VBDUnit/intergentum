# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Однократная проверка приветствия локального источника ввода.

Внешнее действие целиком — получить первое сообщение при установлении соединения.
Не входить в сеанс и не запрашивать события. Даже при подписке на «после» наружу
должен выйти только результат проверки. Сырые ответы и причины закрытия остаются здесь.
"""
import asyncio
import os
import socket

# Единственный адрес протокола. Он не задаётся окном, настройками сети или аргументами акта.
ADDRESS = ('127.0.0.1', 41001)
# Верхние границы всей пробы на локальной петле, включая неполную голову и дробление кадров.
DEADLINE_S = 3
MAX_HEAD = 8192
MAX_MESSAGE = 8192
MAX_WIRE = MAX_HEAD + 2 * MAX_MESSAGE


async def _read(loop, sock, key):
    from modules.gui.acts.input_protocol import parse_greeting
    from modules.gui.lib import httpwire
    from modules.gui.lib.httpwire import ws

    head = bytearray()
    while True:
        part = await loop.sock_recv(sock, MAX_HEAD - len(head))
        if not part:
            return {'status': 'closed'}
        head.extend(part)
        end = httpwire.find_head_end(head)
        if end is not None:
            break
        if len(head) == MAX_HEAD:
            return {'status': 'limit'}
    size, sep = end
    response = httpwire.parse_response_head(bytes(head[:size]), max_line=MAX_HEAD, max_headers=MAX_HEAD)
    if response.version != 'HTTP/1.1' or 'sec-websocket-protocol' in response.headers:
        return {'status': 'handshake'}
    ws.check_server_response(response, key)

    remaining = MAX_WIRE - len(head)
    reader = ws.MessageReader(expect_masked=False, max_message=MAX_MESSAGE)
    part = head[size + sep:]
    while True:
        events = reader.feed(part)
        if events:
            first = events[0]
            if first[0] == 'close':
                return {'status': 'closed'}
            # Даже на ping не отражаем переданные данные. Проба ожидает только приветствие.
            result = parse_greeting(first[1]) if first[0] == 'text' else {'status': 'unexpected'}
            await loop.sock_sendall(sock, ws.build_frame(ws.OP_CLOSE, ws.close_payload(), mask_key=os.urandom(4)))
            return result
        if not remaining:
            return {'status': 'limit'}
        part = await loop.sock_recv(sock, remaining)
        if not part:
            return {'status': 'closed'}
        remaining -= len(part)


async def probe():
    """Приватный асинхронный акт без параметров. В том числе при отмене сокет закрывает владелец вызова."""
    # При обычном запуске GUI копия клиентского протокола не загружается.
    from modules.gui.lib import httpwire
    from modules.gui.lib.httpwire import ws

    loop = asyncio.get_running_loop()
    try:
        async with asyncio.timeout(DEADLINE_S):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.setblocking(False)
                await loop.sock_connect(sock, ADDRESS)
                key = ws.client_key(os.urandom(16))
                headers = [('Host', '%s:%d' % ADDRESS), *ws.client_headers(key)]
                await loop.sock_sendall(sock, httpwire.build_request_head('GET', '/', headers))
                return await _read(loop, sock, key)
    except TimeoutError:
        return {'status': 'timeout'}
    except ws.WsError as error:
        return {'status': 'limit' if error.code == ws.CLOSE_TOO_BIG else 'invalid'}
    except (httpwire.ProtocolError, ws.HandshakeError):
        return {'status': 'handshake'}
    except OSError:
        return {'status': 'unavailable'}
