# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ответ HTTP/1.1 (RFC 9112 §4, §6.3): сборка головы ответа — для сервера; разбор головы входящего ответа и способ
передачи его тела — для клиента.

Битый ответ — `ProtocolError` (`ConnectionError`): для клиента собеседник, приславший мусор, — сбой соединения."""
import dataclasses

from .errors import ProtocolError
from .head import FieldError, build_fields, parse_fields, parse_length, split_lines, tokens


@dataclasses.dataclass(frozen=True, slots=True)
class Response:
    """Разобранная голова ответа: версия, код, текст кода, заголовки — словарь (имена в нижнем регистре, повторы
    склеены), сырые пары — как пришли."""

    version: str
    status: int
    reason: str
    headers: dict
    raw_headers: tuple


def build_response_head(status, headers, *, reason_text=''):
    """Голова ответа: строка статуса, поля, пустая строка; поля — по правилам `build_fields` (`ValueError`)."""
    if isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 999:
        raise ValueError(f'код ответа — целое 100…999, получено {status!r}')
    # RFC 9112 §4: пробел после кода обязателен и при пустом тексте.
    return f'HTTP/1.1 {status} {reason_text}\r\n'.encode('latin-1') + build_fields(headers) + b'\r\n'


def parse_response_head(head, *, max_line, max_headers):
    """Голова ответа без завершающей пустой строки → `Response`; битая или больше потолков — `ProtocolError`."""
    lines = split_lines(head)
    if not lines:
        raise ProtocolError('пустой ответ')
    start = lines[0]
    if len(start) > max_line:
        raise ProtocolError(f'строка статуса длиннее {max_line} байт')
    version, _space, rest = start.partition(b' ')
    code, _space, reason = rest.partition(b' ')
    if version not in (b'HTTP/1.1', b'HTTP/1.0') or len(code) != 3 or not code.isdigit():
        raise ProtocolError(f'битая строка статуса: {start[:80]!r}')
    fields = lines[1:]
    if sum(len(line) + 2 for line in fields) > max_headers:
        raise ProtocolError(f'заголовки ответа больше {max_headers} байт')
    try:
        headers, raw = parse_fields(fields)
    except FieldError as error:
        raise ProtocolError(f'битый заголовок ответа: {error}') from None
    return Response(version.decode('ascii'), int(code), reason.decode('latin-1'), headers, raw)


def response_body_framing(method, response):
    """Как читать тело ответа (RFC 9112 §6.3): `('none', None)` / `('length', n)` / `('chunked', None)` /
    `('close', None)` — до закрытия соединения. `method` — метод запроса (у ответа на `HEAD` тела нет)."""
    status = response.status
    if method == 'HEAD' or 100 <= status < 200 or status in (204, 304):
        return 'none', None
    if method == 'CONNECT' and 200 <= status < 300:
        return 'none', None                          # дальше — туннель, не тело
    transfer = response.headers.get('transfer-encoding')
    if transfer is not None:
        # Кодирования передачи, кроме chunked, клиент не запрашивает (RFC 9112 §7: серверу их слать нельзя без `TE`):
        # отдать их байты как тело — подменить данные.
        if tokens(transfer) != ['chunked']:
            raise ProtocolError(f'кодирование передачи {transfer!r} не поддержано')
        return 'chunked', None
    length = response.headers.get('content-length')
    if length is not None:
        try:
            return 'length', parse_length(length)
        except FieldError as error:
            raise ProtocolError(str(error)) from None
    return 'close', None
