# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Прокси HTTP (RFC 9110 §9.3.6, §11.7; соглашение окружения `HTTPS_PROXY` / `HTTP_PROXY` / `NO_PROXY`): какой прокси
у запроса, строка туннеля `CONNECT`, поле `Proxy-Authorization: Basic` (RFC 7617).

Окружение либа не читает — его словарь передаёт вызывающий (тело акта). Разбор адреса прокси — тоже у вызывающего:
сюда приходят готовые хост и порт. Правила окружения — как у stdlib (`urllib.request.getproxies_environment`,
`proxy_bypass_environment`): имя в нижнем регистре сильнее верхнего; `HTTP_PROXY` верхним регистром не действует при
`REQUEST_METHOD` в окружении (CGI-процесс получает его из заголовка `Proxy:` клиента — дыра «httpoxy»); `NO_PROXY` —
список имён через запятую, `*` — всё напрямую, имя действует и на поддомены, точка в начале не значит ничего."""
import base64

from .head import build_fields


def choose(argument, setting):
    """Выбор вызывающего: аргумент акта сильнее настройки; `None` — не задан. → строка прокси, `''` — без прокси,
    `None` — смотреть окружение."""
    if argument is not None:
        return argument
    return setting or None


def environment_proxy(scheme, environ):
    """Прокси для схемы по окружению (строка как задана) или `None`."""
    found = {}
    cgi = 'REQUEST_METHOD' in environ
    for name, value in environ.items():
        lowered = name.lower()
        if not value or not lowered.endswith('_proxy'):
            continue
        if cgi and name == 'HTTP_PROXY':
            continue
        key = lowered[:-len('_proxy')]
        if key not in found or name == lowered:      # нижний регистр сильнее
            found[key] = value
    return found.get(scheme)


def bypass_list(environ):
    """Значение `NO_PROXY` (нижний регистр сильнее) или `''`."""
    return environ.get('no_proxy') or environ.get('NO_PROXY') or ''


def bypass(host, port, no_proxy):
    """Хост в списке `NO_PROXY` — напрямую."""
    no_proxy = no_proxy.strip()
    if no_proxy == '*':
        return True
    host = host.lower()
    with_port = f'{host}:{port}'
    for name in no_proxy.split(','):
        name = name.strip().lstrip('.').lower()
        if not name:
            continue
        if name in (host, with_port) or host.endswith('.' + name) or with_port.endswith('.' + name):
            return True
    return False


def basic_authorization(user, password):
    """Значение поля `Proxy-Authorization` схемы Basic (RFC 7617: «имя:пароль» в UTF-8, base64)."""
    if ':' in user:
        raise ValueError('имя пользователя прокси не может содержать двоеточие (RFC 7617 §2)')
    return 'Basic ' + base64.b64encode(f'{user}:{password}'.encode('utf-8')).decode('ascii')


def connect_request(host, port, authorization=None):
    """Голова запроса туннеля `CONNECT хост:порт` (RFC 9110 §9.3.6)."""
    authority = f'[{host}]:{port}' if ':' in host else f'{host}:{port}'
    fields = [('Host', authority)]
    if authorization:
        fields.append(('Proxy-Authorization', authorization))
    return f'CONNECT {authority} HTTP/1.1\r\n'.encode('ascii') + build_fields(fields) + b'\r\n'
