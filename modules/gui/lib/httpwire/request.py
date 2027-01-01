# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Запрос HTTP/1.1 (RFC 9112 §3, §6): разбор головы входящего запроса и способ передачи его тела — для сервера;
сборка головы исходящего запроса — для клиента.

Разбор строгий: всё, что RFC разрешает отвергнуть ради безопасности (одновременно `Transfer-Encoding` и
`Content-Length` — классика «контрабанды запросов»), отвергается кодом 400."""
import dataclasses

from .errors import RequestError
from .head import CONTROL, TCHAR, FieldError, build_fields, parse_fields, parse_length, split_lines, tokens

_VERSIONS = (b'HTTP/1.1', b'HTTP/1.0')


@dataclasses.dataclass(frozen=True, slots=True)
class Request:
    """Разобранная голова запроса: метод, цель (путь с query-строкой как пришла), версия, заголовки — словарь (имена
    в нижнем регистре, повторы склеены), сырые пары — как пришли."""

    method: str
    target: str
    version: str
    headers: dict
    raw_headers: tuple


def parse_request_head(head, *, max_line, max_headers):
    """Голова запроса без завершающей пустой строки → `Request`; нарушение — `RequestError` с кодом ответа.
    `max_line` — потолок строки запроса (414), `max_headers` — потолок полей заголовков в байтах (431)."""
    lines = split_lines(head)
    if not lines:
        raise RequestError(400, 'пустой запрос')
    start = lines[0]
    if len(start) > max_line:
        raise RequestError(414, f'строка запроса длиннее {max_line} байт')
    parts = start.split(b' ')
    if len(parts) != 3 or not all(parts):
        raise RequestError(400, 'строка запроса — «метод цель версия» через одиночные пробелы')
    method, target, version = parts
    if not set(method) <= TCHAR:
        raise RequestError(400, 'метод — не токен')
    if set(target) & (CONTROL | {32}):
        raise RequestError(400, 'управляющий символ в цели запроса')
    if version not in _VERSIONS:
        if version.startswith(b'HTTP/') and len(version) == 8 and version[5:6].isdigit() and version[7:8].isdigit():
            raise RequestError(505, f'версия {version.decode("ascii", "replace")} не поддержана')
        raise RequestError(400, 'битая версия протокола')
    fields = lines[1:]
    if sum(len(line) + 2 for line in fields) > max_headers:
        raise RequestError(431, f'заголовки больше {max_headers} байт')
    try:
        headers, raw = parse_fields(fields)
    except FieldError as error:
        raise RequestError(400, str(error)) from None
    return Request(method.decode('ascii'), target.decode('latin-1'), version.decode('ascii'), headers, raw)


def request_body_framing(request):
    """Как читать тело запроса (RFC 9112 §6): `('length', n)` / `('chunked', None)` / `('none', None)`."""
    transfer = request.headers.get('transfer-encoding')
    length = request.headers.get('content-length')
    if transfer is not None:
        if length is not None:
            raise RequestError(400, 'одновременно Transfer-Encoding и Content-Length')
        if request.version == 'HTTP/1.0':
            raise RequestError(400, 'Transfer-Encoding в HTTP/1.0')
        codings = tokens(transfer)
        if codings != ['chunked']:
            raise RequestError(501, f'кодирование передачи {transfer!r} не поддержано')
        return 'chunked', None
    if length is not None:
        try:
            return 'length', parse_length(length)
        except FieldError as error:
            raise RequestError(400, str(error)) from None
    return 'none', None


def build_request_head(method, target, headers):
    """Голова исходящего запроса: строка запроса, поля, пустая строка. Метод — токен, в цели нет пробелов и
    управляющих байтов; поля — по правилам `build_fields`; нарушение — `ValueError`."""
    encoded_method = str(method).encode('ascii', 'replace')
    if not encoded_method or not set(encoded_method) <= TCHAR:
        raise ValueError(f'метод {method!r} — не токен')
    encoded_target = str(target).encode('latin-1', 'replace')
    if not encoded_target or set(encoded_target) & (CONTROL | {32}):
        raise ValueError(f'цель запроса {target!r}: пусто, пробел или управляющий символ')
    return encoded_method + b' ' + encoded_target + b' HTTP/1.1\r\n' + build_fields(headers) + b'\r\n'
