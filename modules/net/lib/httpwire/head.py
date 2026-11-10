# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее для голов запроса и ответа (RFC 9112 §2, §5; RFC 9110 §5): конец головы в буфере, разбор и сборка полей
заголовков, keep-alive.

Разбор полей строгий: перенос заголовка (obs-fold), пробел перед двоеточием, управляющие байты в значении — отказ.
Имена — в нижнем регистре; повторы склеены через «, » (RFC 9110 §5.3), кроме `set-cookie` — его значения через перевод
строки (RFC 9110 §5.3: склеивать `Set-Cookie` запятой нельзя — в дате куки есть запятая; перевода строки в значении поля
не бывает, разделитель однозначен). Одиночный LF вместо CRLF принимается (RFC 9112 §2.2: получатель МОЖЕТ)."""

#: tchar (RFC 9110 §5.6.2): символы имени поля и метода.
TCHAR = frozenset(b"!#$%&'*+-.^_`|~0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")
#: Управляющие байты: их не бывает в цели запроса и в значении поля (кроме горизонтальной табуляции в значении).
CONTROL = frozenset(range(0, 32)) | {127}


class FieldError(ValueError):
    """Битая строка поля заголовка; `detail` — что не так."""


def find_head_end(buffer):
    """`(конец головы, длина разделителя)` в буфере или `None`: разделитель — пустая строка (CRLF CRLF или LF LF)."""
    crlf = buffer.find(b'\r\n\r\n')
    lf = buffer.find(b'\n\n')
    found = [(index, size) for index, size in ((crlf, 4), (lf, 2)) if index >= 0]
    return min(found) if found else None


def split_lines(head):
    """Строки головы без CR; пустые строки перед стартовой пропущены (RFC 9112 §2.2)."""
    lines = [line[:-1] if line.endswith(b'\r') else line for line in head.split(b'\n')]
    while lines and not lines[0]:
        lines.pop(0)
    return lines


def parse_fields(lines):
    """Строки полей → `(словарь, сырые пары)`; битая строка — `FieldError`."""
    headers = {}
    raw = []
    for line in lines:
        if line[:1] in (b' ', b'\t'):
            raise FieldError('перенос заголовка (obs-fold) не принимается')
        name, colon, value = line.partition(b':')
        if not colon or not name or not set(name) <= TCHAR:
            raise FieldError('битая строка заголовка')
        value = value.strip(b' \t')
        if set(value) & (CONTROL - {9}):
            raise FieldError('управляющий символ в значении заголовка')
        raw.append((name.decode('ascii'), value.decode('latin-1')))
    return merge_fields(raw), tuple(raw)


def merge_fields(pairs):
    """Пары «имя → значение» → словарь: имена в нижнем регистре, повторы склеены через «, », `set-cookie` — через
    перевод строки (правило — в шапке модуля). Общий для разбора головы и для ответов, пришедших парами (h2)."""
    headers = {}
    for name, value in pairs:
        name = name.lower()
        if name in headers:
            headers[name] = headers[name] + ('\n' if name == 'set-cookie' else ', ') + value
        else:
            headers[name] = value
    return headers


def build_fields(headers):
    """Поля заголовков байтами (каждое с CRLF). `headers` — пары или словарь «имя → значение»; имя — токен, в значении
    нет CR/LF/NUL — иначе `ValueError` (иначе подставной заголовок разорвёт сообщение)."""
    pairs = headers.items() if isinstance(headers, dict) else headers
    out = []
    for name, value in pairs:
        name = str(name)
        encoded = name.encode('ascii', 'replace')
        if not encoded or not set(encoded) <= TCHAR:
            raise ValueError(f'имя заголовка {name!r} — не токен')
        raw = str(value).encode('latin-1', 'replace')
        if set(raw) & (CONTROL - {9}):
            raise ValueError(f'значение заголовка {name!r} несёт управляющий символ')
        out.append(encoded + b': ' + raw + b'\r\n')
    return b''.join(out)


def tokens(value):
    """Список токенов поля через запятую, в нижнем регистре."""
    return [token.strip().lower() for token in value.split(',') if token.strip()]


def parse_length(value):
    """Значение `Content-Length` → число; повторы одного значения через запятую допустимы (RFC 9110 §8.6), разные или
    битые — `FieldError`."""
    values = {item.strip() for item in value.split(',')}
    if len(values) != 1:
        raise FieldError('разные значения Content-Length')
    value = values.pop()
    if not value.isdigit() or len(value) > 18:          # 18 цифр — меньше 2⁶³: число без переполнения
        raise FieldError('битый Content-Length')
    return int(value)


def keep_alive(message):
    """Можно ли держать соединение после сообщения (RFC 9112 §9.3): у сообщения есть `version` и `headers`."""
    connection = tokens(message.headers.get('connection', ''))
    if message.version == 'HTTP/1.1':
        return 'close' not in connection
    return 'keep-alive' in connection
