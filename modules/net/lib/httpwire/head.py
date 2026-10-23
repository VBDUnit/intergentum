# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стартовая строка и заголовки HTTP/1.1 (RFC 9112 §2–§5, RFC 9110 §5): разбор запроса, способ передачи его тела,
keep-alive, сборка головы ответа.

Разбор строгий: всё, что RFC разрешает отвергнуть ради безопасности (переносы заголовков, пробел перед двоеточием,
одновременно `Transfer-Encoding` и `Content-Length` — классика «контрабанды запросов»), отвергается кодом 400.
Одиночный LF вместо CRLF принимается (RFC 9112 §2.2: получатель МОЖЕТ).
"""
import dataclasses

from .errors import RequestError

#: tchar (RFC 9110 §5.6.2): символы имени поля и метода.
_TCHAR = frozenset(b"!#$%&'*+-.^_`|~0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")
#: Байты, которых не бывает в цели запроса и значении поля: управляющие, кроме горизонтальной табуляции в значении.
_CONTROL = frozenset(range(0, 32)) | {127}
_VERSIONS = (b'HTTP/1.1', b'HTTP/1.0')


@dataclasses.dataclass(frozen=True, slots=True)
class Request:
    """Разобранная голова запроса: метод, цель (путь с query-строкой как пришла), версия, заголовки — словарь (имена
    в нижнем регистре, повторы склеены через «, »), сырые пары — как пришли."""

    method: str
    target: str
    version: str
    headers: dict
    raw_headers: tuple


def find_head_end(buffer):
    """`(конец головы, длина разделителя)` в буфере или `None`: разделитель — пустая строка (CRLF CRLF или LF LF)."""
    crlf = buffer.find(b'\r\n\r\n')
    lf = buffer.find(b'\n\n')
    found = [(index, size) for index, size in ((crlf, 4), (lf, 2)) if index >= 0]
    return min(found) if found else None


def parse_request_head(head, *, max_line, max_headers):
    """Голова запроса без завершающей пустой строки → `Request`; нарушение — `RequestError` с кодом ответа.
    `max_line` — потолок строки запроса (414), `max_headers` — потолок полей заголовков в байтах (431)."""
    lines = head.split(b'\n')
    lines = [line[:-1] if line.endswith(b'\r') else line for line in lines]
    while lines and not lines[0]:
        lines.pop(0)                                 # RFC 9112 §2.2: пустые строки перед запросом пропускаются
    if not lines:
        raise RequestError(400, 'пустой запрос')
    start = lines[0]
    if len(start) > max_line:
        raise RequestError(414, f'строка запроса длиннее {max_line} байт')
    parts = start.split(b' ')
    if len(parts) != 3 or not all(parts):
        raise RequestError(400, 'строка запроса — «метод цель версия» через одиночные пробелы')
    method, target, version = parts
    if not set(method) <= _TCHAR:
        raise RequestError(400, 'метод — не токен')
    if set(target) & (_CONTROL | {32}):
        raise RequestError(400, 'управляющий символ в цели запроса')
    if version not in _VERSIONS:
        if version.startswith(b'HTTP/') and len(version) == 8 and version[5:6].isdigit() and version[7:8].isdigit():
            raise RequestError(505, f'версия {version.decode("ascii", "replace")} не поддержана')
        raise RequestError(400, 'битая версия протокола')
    fields = lines[1:]
    if sum(len(line) + 2 for line in fields) > max_headers:
        raise RequestError(431, f'заголовки больше {max_headers} байт')
    headers = {}
    raw = []
    for line in fields:
        if line[:1] in (b' ', b'\t'):
            raise RequestError(400, 'перенос заголовка (obs-fold) не принимается')
        name, colon, value = line.partition(b':')
        if not colon or not name or not set(name) <= _TCHAR:
            raise RequestError(400, 'битая строка заголовка')
        value = value.strip(b' \t')
        if set(value) & (_CONTROL - {9}):
            raise RequestError(400, 'управляющий символ в значении заголовка')
        text_name = name.decode('ascii').lower()
        text_value = value.decode('latin-1')
        raw.append((name.decode('ascii'), text_value))
        if text_name in headers:
            separator = '\n' if text_name == 'set-cookie' else ', '
            headers[text_name] = headers[text_name] + separator + text_value
        else:
            headers[text_name] = text_value
    return Request(method.decode('ascii'), target.decode('latin-1'), version.decode('ascii'), headers, tuple(raw))


def _tokens(value):
    return [token.strip().lower() for token in value.split(',') if token.strip()]


def request_body_framing(request):
    """Как читать тело запроса (RFC 9112 §6): `('length', n)` / `('chunked', None)` / `('none', None)`."""
    transfer = request.headers.get('transfer-encoding')
    length = request.headers.get('content-length')
    if transfer is not None:
        if length is not None:
            raise RequestError(400, 'одновременно Transfer-Encoding и Content-Length')
        if request.version == 'HTTP/1.0':
            raise RequestError(400, 'Transfer-Encoding в HTTP/1.0')
        codings = _tokens(transfer)
        if codings != ['chunked']:
            raise RequestError(501, f'кодирование передачи {transfer!r} не поддержано')
        return 'chunked', None
    if length is not None:
        values = {item.strip() for item in length.split(',')}
        if len(values) != 1:
            raise RequestError(400, 'разные значения Content-Length')
        value = values.pop()
        if not value.isdigit() or len(value) > 18:          # 18 цифр — меньше 2⁶³: число без переполнения
            raise RequestError(400, 'битый Content-Length')
        return 'length', int(value)
    return 'none', None


def keep_alive(request):
    """Можно ли держать соединение после ответа (RFC 9112 §9.3)."""
    connection = _tokens(request.headers.get('connection', ''))
    if request.version == 'HTTP/1.1':
        return 'close' not in connection
    return 'keep-alive' in connection


def build_response_head(status, headers, *, reason_text=''):
    """Голова ответа: строка статуса, поля, пустая строка. `headers` — пары или словарь «имя → значение»; имя —
    токен, в значении нет CR/LF/NUL — иначе `ValueError` (иначе подставной заголовок разорвёт ответ)."""
    if isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 999:
        raise ValueError(f'код ответа — целое 100…999, получено {status!r}')
    pairs = headers.items() if isinstance(headers, dict) else headers
    # RFC 9112 §4: пробел после кода обязателен и при пустом тексте.
    out = [f'HTTP/1.1 {status} {reason_text}'.encode('latin-1')]
    for name, value in pairs:
        name = str(name)
        value = str(value)
        encoded = name.encode('ascii', 'replace')
        if not encoded or not set(encoded) <= _TCHAR:
            raise ValueError(f'имя заголовка {name!r} — не токен')
        raw = value.encode('latin-1', 'replace')
        if set(raw) & (_CONTROL - {9}):
            raise ValueError(f'значение заголовка {name!r} несёт управляющий символ')
        out.append(encoded + b': ' + raw)
    return b'\r\n'.join(out) + b'\r\n\r\n'
