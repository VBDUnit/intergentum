# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Авторизация OAuth 2.1 для HTTP-серверов MCP (спека MCP «Authorization», версии 2025-03-26…2025-11-25) — без
ввода-вывода: адреса метаданных, разбор ответов, PKCE, ссылки и формы. Запросы шлёт и ответы получает вызывающий.

Порядок клиента. Сервер ответил `401` с заголовком `WWW-Authenticate: Bearer resource_metadata="…"` → метаданные
защищённого ресурса (RFC 9728; адрес из заголовка, иначе «известные» адреса `resource_candidates`) → сервер
авторизации из их `authorization_servers` → его метаданные (RFC 8414, затем OpenID Connect Discovery —
`metadata_candidates`) → клиент: заданный человеком или динамическая регистрация (RFC 7591, `registration_request`)
→ ссылка входа с PKCE S256 и индикатором ресурса (RFC 8707, `authorization_url`) → человек входит, сервер
авторизации возвращает браузер на наш адрес с `code` и `state` (`parse_callback`) → обмен кода на токены
(`code_request`) → запросы с `Authorization: Bearer`; токен истёк — обновление (`refresh_request`).

Формы и ссылки кодируются здесь (процент-кодирование RFC 3986): чужой протокол — граница, JSON и base64 законны.
"""
import base64
import hashlib
import json

from .errors import McpWireError
from .urls import split

#: Пути «известных» адресов (RFC 9728 §3, RFC 8414 §3, OpenID Connect Discovery §4).
PROTECTED_RESOURCE = '/.well-known/oauth-protected-resource'
AUTHORIZATION_SERVER = '/.well-known/oauth-authorization-server'
OPENID_CONFIGURATION = '/.well-known/openid-configuration'
#: Метод PKCE, который требует спека MCP.
S256 = 'S256'
#: Символы, которые процент-кодирование оставляет как есть (RFC 3986 §2.3 «unreserved»).
_UNRESERVED = frozenset(b'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~')
_HEX = '0123456789ABCDEF'


class OAuthError(McpWireError):
    """Сервер авторизации ответил не по протоколу или отказал: `error` — код OAuth (`invalid_grant` и т. п.)."""

    def __init__(self, reason, error=None):
        self.error = error
        self.reason = reason
        super().__init__(reason)


# --- процент-кодирование ---

def quote(text):
    out = []
    for byte in text.encode('utf-8'):
        out.append(chr(byte) if byte in _UNRESERVED else '%' + _HEX[byte >> 4] + _HEX[byte & 15])
    return ''.join(out)


def unquote(text, plus=True):
    raw = text.replace('+', ' ') if plus else text
    out = bytearray()
    index = 0
    while index < len(raw):
        char = raw[index]
        if char == '%' and index + 2 < len(raw) and _is_hex(raw[index + 1:index + 3]):
            out.append(int(raw[index + 1:index + 3], 16))
            index += 3
            continue
        out += char.encode('utf-8')
        index += 1
    return out.decode('utf-8', errors='replace')


def _is_hex(pair):
    return len(pair) == 2 and all(char in '0123456789abcdefABCDEF' for char in pair)


def encode_form(fields):
    """Пары или словарь → `a=1&b=2` (тело `application/x-www-form-urlencoded` и строка запроса). `None` — пропуск."""
    items = fields.items() if isinstance(fields, dict) else fields
    return '&'.join(f'{quote(name)}={quote(str(value))}' for name, value in items if value is not None)


def decode_form(text):
    """`a=1&b=2` → словарь (повтор имени — последнее значение)."""
    out = {}
    for part in text.split('&'):
        if not part:
            continue
        name, _, value = part.partition('=')
        out[unquote(name)] = unquote(value)
    return out


# --- WWW-Authenticate ---

def parse_challenge(header):
    """`WWW-Authenticate` → параметры вызова схемы Bearer (`resource_metadata`, `scope`, `error`, …) словарём; не
    Bearer или нет заголовка — пустой словарь."""
    if not isinstance(header, str):
        return {}
    text = header.strip()
    if text[:6].lower() != 'bearer':
        return {}
    text = text[6:]
    params = {}
    index = 0
    while index < len(text):
        while index < len(text) and text[index] in ' ,\t':
            index += 1
        start = index
        while index < len(text) and text[index] not in '= ,\t':
            index += 1
        name = text[start:index].lower()
        if index >= len(text) or text[index] != '=':
            continue
        index += 1
        if index < len(text) and text[index] == '"':
            index += 1
            value = []
            while index < len(text) and text[index] != '"':
                if text[index] == '\\' and index + 1 < len(text):
                    index += 1
                value.append(text[index])
                index += 1
            index += 1
            params[name] = ''.join(value)
        else:
            start = index
            while index < len(text) and text[index] not in ' ,\t':
                index += 1
            params[name] = text[start:index]
    return params


# --- адреса метаданных ---

def _path_of(url):
    path = split(url)[2].partition('?')[0].partition('#')[0]
    return '' if path == '/' else path.rstrip('/')


def _origin(url):
    scheme, host, _ = split(url)
    return scheme + host


def resource_candidates(server_url, challenge_url=None):
    """Адреса метаданных защищённого ресурса по порядку: из заголовка вызова, затем «известный» адрес с путём
    сервера и без пути (RFC 9728 §3.1; спека MCP 2025-06-18+)."""
    out = [challenge_url] if challenge_url else []
    path = _path_of(server_url)
    origin = _origin(server_url)
    if path:
        out.append(origin + PROTECTED_RESOURCE + path)
    out.append(origin + PROTECTED_RESOURCE)
    return list(dict.fromkeys(out))


def metadata_candidates(issuer):
    """Адреса метаданных сервера авторизации по порядку (спека MCP 2025-11-25 «Authorization Server Metadata
    Discovery»): RFC 8414 с путём, OpenID Connect с путём вставкой и дописыванием; у адреса без пути — RFC 8414 и
    OpenID Connect."""
    path = _path_of(issuer)
    origin = _origin(issuer)
    if path:
        out = [origin + AUTHORIZATION_SERVER + path, origin + OPENID_CONFIGURATION + path,
               origin + path + OPENID_CONFIGURATION]
    else:
        out = [origin + AUTHORIZATION_SERVER, origin + OPENID_CONFIGURATION]
    return out


def canonical_resource(server_url):
    """Каноничный адрес ресурса для индикатора `resource` (RFC 8707; спека MCP): схема и хост строчными, без
    фрагмента и без завершающей косой черты."""
    head, sep, rest = server_url.partition('://')
    scheme, host, path = split(head.lower() + sep + rest if sep else server_url)
    path = path.partition('#')[0]
    if path == '/':
        path = ''
    return scheme.lower() + host.lower() + path.rstrip('/')


# --- разбор ответов ---

def parse_json_object(body, what):
    try:
        value = json.loads(body.decode('utf-8') if isinstance(body, (bytes, bytearray)) else body)
    except (UnicodeDecodeError, ValueError):
        raise OAuthError(f'{what}: ответ не JSON') from None
    if not isinstance(value, dict):
        raise OAuthError(f'{what}: ответ не объект JSON')
    return value


def resource_metadata(body, server_url):
    """Метаданные защищённого ресурса → кортеж адресов серверов авторизации. Поле `resource` обязано совпасть с
    адресом сервера (RFC 9728 §3.3: иначе метаданные чужие)."""
    data = parse_json_object(body, 'метаданные ресурса')
    resource = data.get('resource')
    if isinstance(resource, str) and canonical_resource(resource) != canonical_resource(server_url):
        raise OAuthError(f'метаданные ресурса описывают другой ресурс ({resource})')
    servers = data.get('authorization_servers')
    if not isinstance(servers, list) or not servers or not all(isinstance(item, str) and item for item in servers):
        raise OAuthError('в метаданных ресурса нет серверов авторизации')
    scopes = data.get('scopes_supported')
    return tuple(servers), tuple(item for item in scopes if isinstance(item, str)) if isinstance(scopes, list) else ()


def server_metadata(body):
    """Метаданные сервера авторизации → словарь с обязательными адресами входа и обмена; PKCE S256 обязателен."""
    data = parse_json_object(body, 'метаданные сервера авторизации')
    for field in ('authorization_endpoint', 'token_endpoint'):
        if not isinstance(data.get(field), str) or not data[field]:
            raise OAuthError(f'в метаданных сервера авторизации нет {field}')
    methods = data.get('code_challenge_methods_supported')
    if isinstance(methods, list) and S256 not in methods:
        raise OAuthError('сервер авторизации не поддерживает PKCE S256')
    return data


def token_response(body):
    """Ответ точки обмена → словарь токенов (`access_token`, опционально `refresh_token`, `expires_in`, `scope`);
    ошибка OAuth — `OAuthError` с кодом."""
    data = parse_json_object(body, 'ответ точки обмена')
    if 'error' in data:
        error = data.get('error') if isinstance(data.get('error'), str) else 'error'
        text = data.get('error_description') if isinstance(data.get('error_description'), str) else ''
        raise OAuthError(f'сервер авторизации отказал: {error}' + (f' ({text})' if text else ''), error)
    token = data.get('access_token')
    if not isinstance(token, str) or not token:
        raise OAuthError('в ответе точки обмена нет access_token')
    kind = data.get('token_type')
    if isinstance(kind, str) and kind.lower() != 'bearer':
        raise OAuthError(f'тип токена {kind!r} не поддержан (нужен Bearer)')
    out = {'access_token': token}
    for field in ('refresh_token', 'scope'):
        if isinstance(data.get(field), str) and data[field]:
            out[field] = data[field]
    return out


def registration_response(body):
    """Ответ динамической регистрации (RFC 7591 §3.2.1) → `client_id`, опционально `client_secret` и способ
    предъявления секрета."""
    data = parse_json_object(body, 'ответ регистрации клиента')
    if 'error' in data:
        raise OAuthError(f'регистрация клиента отклонена: {data.get("error")}', data.get('error'))
    client_id = data.get('client_id')
    if not isinstance(client_id, str) or not client_id:
        raise OAuthError('в ответе регистрации нет client_id')
    out = {'client_id': client_id}
    if isinstance(data.get('client_secret'), str) and data['client_secret']:
        out['client_secret'] = data['client_secret']
    method = data.get('token_endpoint_auth_method')
    out['auth_method'] = method if isinstance(method, str) else ('client_secret_basic' if 'client_secret' in out
                                                                  else 'none')
    return out


# --- запросы ---

def pkce_challenge(verifier):
    """PKCE (RFC 7636 §4.2): `BASE64URL(SHA256(verifier))` без выравнивания."""
    digest = hashlib.sha256(verifier.encode('ascii')).digest()
    return base64.urlsafe_b64encode(digest).decode('ascii').rstrip('=')


def registration_request(client_name, redirect_uri, scope=None):
    """Тело динамической регистрации публичного клиента (RFC 7591 §2): код авторизации и обновление, без секрета."""
    data = {'client_name': client_name, 'redirect_uris': [redirect_uri],
            'grant_types': ['authorization_code', 'refresh_token'], 'response_types': ['code'],
            'token_endpoint_auth_method': 'none'}
    if scope:
        data['scope'] = scope
    return json.dumps(data).encode('utf-8')


def authorization_url(endpoint, client_id, redirect_uri, challenge, state, resource, scope=None):
    """Ссылка входа (OAuth 2.1 §4.1.1 с PKCE и индикатором ресурса)."""
    query = encode_form((('response_type', 'code'), ('client_id', client_id), ('redirect_uri', redirect_uri),
                         ('code_challenge', challenge), ('code_challenge_method', S256), ('state', state),
                         ('resource', resource), ('scope', scope or None)))
    return endpoint + ('&' if '?' in endpoint else '?') + query


def parse_callback(target):
    """Путь с запросом, на который вернулся браузер → (путь, параметры)."""
    path, _, query = target.partition('?')
    return path, decode_form(query.partition('#')[0])


def _client_fields(client, fields, headers):
    method = client.get('auth_method', 'none')
    secret = client.get('client_secret')
    if secret and method == 'client_secret_basic':
        pair = f'{quote(client["client_id"])}:{quote(secret)}'.encode('utf-8')
        headers['Authorization'] = 'Basic ' + base64.b64encode(pair).decode('ascii')
    else:
        fields.append(('client_id', client['client_id']))
        if secret:
            fields.append(('client_secret', secret))
    return fields


def code_request(client, code, redirect_uri, verifier, resource):
    """Обмен кода → (заголовки, тело формы)."""
    headers = {'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'}
    fields = _client_fields(client, [('grant_type', 'authorization_code'), ('code', code),
                                     ('redirect_uri', redirect_uri), ('code_verifier', verifier),
                                     ('resource', resource)], headers)
    return headers, encode_form(fields).encode('ascii')


def refresh_request(client, refresh_token, resource):
    """Обновление токена → (заголовки, тело формы)."""
    headers = {'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'}
    fields = _client_fields(client, [('grant_type', 'refresh_token'), ('refresh_token', refresh_token),
                                     ('resource', resource)], headers)
    return headers, encode_form(fields).encode('ascii')
