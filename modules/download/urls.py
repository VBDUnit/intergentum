# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Адрес как строка (RFC 3986 в объёме, нужном качалке): разбор `схема://сервер/путь?запрос`, разрешение адреса
переадресации относительно текущего, раскрытие процентных последовательностей, имя файла из последнего сегмента пути.

Своё, а не `urllib.parse`: в коде модуля пакет `urllib` — дверь наружу целиком (линтер `rules_imports`, мир только
актами), а разбор строки — чистая работа. Подключаться к серверу и проверять, есть ли он, — дело акта `net`."""

SCHEMES = ('http', 'https')
#: Символы, недопустимые в имени файла на Windows, и разделители путей: имя от сервера — чужие данные.
_BAD_NAME_CHARS = frozenset('<>:"/\\|?*')
#: Предел длины имени файла — NAME_MAX файловых систем (255).
NAME_MAX = 255


def split(url):
    """`(схема, сервер, путь, запрос)`: схема — в нижнем регистре; путь — с ведущим `/` (пустой → `/`); фрагмент
    `#…` отброшен (серверу его не шлют). Не адрес вида `схема://сервер…` — `ValueError`."""
    if not isinstance(url, str):
        raise ValueError('address must be a string')
    head, sep, rest = url.partition('://')
    if not sep or not head:
        raise ValueError(f'no scheme in address: {url!r}')
    scheme = head.lower()
    rest = rest.split('#', 1)[0]
    cut = len(rest)
    for mark in '/?':
        index = rest.find(mark)
        if index != -1:
            cut = min(cut, index)
    authority, tail = rest[:cut], rest[cut:]
    path, _, query = tail.partition('?')
    return scheme, authority, path or '/', query


def is_web(url):
    """Адрес `http(s)://сервер…` с непустым сервером и без пробелов и управляющих символов."""
    try:
        scheme, authority, _, _ = split(url)
    except ValueError:
        return False
    host = authority.rpartition('@')[2]
    return (scheme in SCHEMES and bool(host) and not host.startswith(':')
            and not any(char.isspace() or ord(char) < 32 for char in url))


DEFAULT_PORTS = {'http': 80, 'https': 443}


def host_port(url):
    """`(хост в нижнем регистре без скобок IPv6, порт)`: порт не назван — по схеме. Не адрес — `ValueError`."""
    scheme, authority, _, _ = split(url)
    hostport = authority.rpartition('@')[2]
    if hostport.startswith('['):
        host, _, rest = hostport[1:].partition(']')
        port = rest[1:] if rest.startswith(':') else ''
    else:
        host, _, port = hostport.partition(':')
    port = int(port) if port.isdigit() else DEFAULT_PORTS.get(scheme)
    return host.lower().rstrip('.'), port


def origin(url):
    """Происхождение (схема, хост, порт) — «тот же сайт до байта» по правилам браузера."""
    host, port = host_port(url)
    return split(url)[0], host, port


def is_ip(host):
    return ':' in host or host.replace('.', '').isdigit()


def site(url):
    """«Сайт» для `Sec-Fetch-Site`: схема и два последних имени хоста (`news.example.com` → `example.com`); адрес IP —
    он сам. Приближение без списка публичных суффиксов: `a.co.uk` и `b.co.uk` сочтутся одним сайтом — ошибка только в
    сторону «тот же сайт», вреда сайту нет."""
    host, _ = host_port(url)
    tail = host if is_ip(host) else '.'.join(host.split('.')[-2:])
    return split(url)[0], tail


def _directory(path):
    return path[:path.rfind('/') + 1]


def _remove_dots(path):
    """Удаление сегментов `.` и `..` (RFC 3986 §5.2.4)."""
    out = []
    segments = path.split('/')
    for index, segment in enumerate(segments):
        last = index == len(segments) - 1
        if segment == '.':
            if last:
                out.append('')
            continue
        if segment == '..':
            if len(out) > 1:
                out.pop()
            if last:
                out.append('')
            continue
        out.append(segment)
    joined = '/'.join(out)
    return joined if joined.startswith('/') else '/' + joined


def has_scheme(reference):
    """Ссылка абсолютная — начинается со схемы (`буква [буквы цифры + - .]*:`) до первого `/`, `?`, `#` (§3.1)."""
    head = reference.partition(':')
    if not head[1] or not head[0] or any(mark in head[0] for mark in '/?#'):
        return False
    return head[0][0].isascii() and head[0][0].isalpha() and all(
        char.isascii() and (char.isalnum() or char in '+-.') for char in head[0])


def resolve(base, reference):
    """Адрес переадресации (`Location`) относительно текущего (RFC 3986 §5.2.2): абсолютный — как есть; `//сервер…`
    — схема текущего; `/путь` — сервер текущего; `?запрос` — путь текущего; прочее — от папки пути текущего."""
    reference = reference.strip()
    if has_scheme(reference):
        return reference
    scheme, authority, path, query = split(base)
    if reference.startswith('//'):
        return f'{scheme}:{reference}'
    reference = reference.split('#', 1)[0]
    if not reference:
        return f'{scheme}://{authority}{path}' + (f'?{query}' if query else '')
    if reference.startswith('?'):
        return f'{scheme}://{authority}{path}{reference}'
    target, _, new_query = reference.partition('?')
    merged = target if target.startswith('/') else _directory(path) + target
    return f'{scheme}://{authority}{_remove_dots(merged)}' + (f'?{new_query}' if new_query else '')


def _hex(pair):
    return len(pair) == 2 and all(char in '0123456789abcdefABCDEF' for char in pair)


def unquote(text):
    """Процентные последовательности → символы (байты собираются и читаются как UTF-8; битые — заменой)."""
    if '%' not in text:
        return text
    out = bytearray()
    index = 0
    while index < len(text):
        char = text[index]
        if char == '%' and _hex(text[index + 1:index + 3]):
            out.append(int(text[index + 1:index + 3], 16))
            index += 3
            continue
        out.extend(char.encode('utf-8'))
        index += 1
    return out.decode('utf-8', 'replace')


def clean_name(name):
    """Имя файла от сервера → безопасное имя одной компоненты пути: без папок, управляющих и запрещённых символов,
    без хвостовых точек и пробелов; пустое, `.` и `..` — `None`."""
    if not isinstance(name, str):
        return None
    name = name.replace('\\', '/').rsplit('/', 1)[-1]
    name = ''.join('_' if char in _BAD_NAME_CHARS or ord(char) < 32 else char for char in name)
    name = name.strip().rstrip('. ')
    if name in ('', '.', '..'):
        return None
    if len(name.encode('utf-8')) > NAME_MAX:
        stem, dot, extension = name.rpartition('.')
        extension = dot + extension if dot and len(extension) <= 16 else ''
        stem = name[:len(name) - len(extension)] if extension else name
        while len((stem + extension).encode('utf-8')) > NAME_MAX:
            stem = stem[:-1]
        name = stem + extension
    return name


def name_from(url):
    """Имя файла по последнему сегменту пути адреса (раскрыто) или `None`."""
    try:
        _, _, path, _ = split(url)
    except ValueError:
        return None
    return clean_name(unquote(path.rsplit('/', 1)[-1]))


def extension_of(url):
    """Расширение последнего сегмента пути (буквы и цифры, до 8 символов, в нижнем регистре) или `None`."""
    name = name_from(url)
    if not name or '.' not in name:
        return None
    extension = name.rsplit('.', 1)[1].lower()
    return extension if 0 < len(extension) <= 8 and extension.isalnum() and extension.isascii() else None
