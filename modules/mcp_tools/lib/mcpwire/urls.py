# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Адреса HTTP для транспортов MCP: начало адреса (схема и хост) и склейка ссылки с базой (RFC 3986 §5.2, без
`..`-нормализации — серверы MCP отдают в событии `endpoint` абсолютный путь или полный адрес). Строковые операции,
мира не трогают."""
from .errors import McpWireError

SCHEMES = ('http://', 'https://')


def split(url):
    """Адрес → (схема с `://`, хост с портом, путь с запросом); путь пуст — `/`."""
    for scheme in SCHEMES:
        if url.startswith(scheme):
            rest = url[len(scheme):]
            cut = min((index for index in (rest.find('/'), rest.find('?'), rest.find('#')) if index >= 0),
                      default=len(rest))
            host, path = rest[:cut], rest[cut:]
            if not host:
                raise McpWireError(f'в адресе {url!r} нет хоста')
            if path.startswith('?'):
                path = '/' + path
            return scheme, host, path or '/'
    raise McpWireError(f'адрес — http:// или https://, получено {url!r}')


def origin(url):
    scheme, host, _ = split(url)
    return scheme + host


def join(base, reference):
    """Ссылка относительно базы: полный адрес — как есть; `//хост…` — со схемой базы; `/путь` — от хоста базы;
    иначе — от папки пути базы."""
    reference = reference.strip()
    if reference.startswith(SCHEMES):
        split(reference)
        return reference
    scheme, host, path = split(base)
    if reference.startswith('//'):
        return scheme + reference[2:]
    if reference.startswith('/'):
        return scheme + host + reference
    if reference.startswith('?'):
        return scheme + host + path.split('?', 1)[0] + reference
    folder = path.split('?', 1)[0]
    folder = folder[:folder.rfind('/') + 1] or '/'
    return scheme + host + folder + reference
