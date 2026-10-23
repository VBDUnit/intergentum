# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Конфиг одного исполнения `launch_gui` (арх gui §7): из аргументов вызова (умолчания подставило ядро из настроек) и
списка пользователей настроек. Неверное значение — текст отказа вызвавшему, не исключение (навык `tools` §15).

Конфиг — значение набора 078 (`to_state` / `from_state`): он же I-состояние тула для снимка (арх gui §7 «Снапшот-
контракт»), по нему тело поднимается заново после вливания тем же автотокеном."""
import dataclasses

from modules.gui import state
from modules.gui import texts

TRUE_WORDS = ('true', 'yes', '1', 'да')
FALSE_WORDS = ('false', 'no', '0', 'нет')
LOOPBACK = ('127.0.0.1', '::1', 'localhost')


@dataclasses.dataclass(frozen=True)
class ServerConfig:
    port: int
    bind: str
    open_browser: bool
    tls_cert: str
    tls_key: str
    #: Именованные токены: кортеж пар (имя, токен); пусто — один автотокен.
    users: tuple
    #: Автотокен (заполняет тело при старте, если пользователей нет).
    auto_token: str = ''

    @property
    def tls(self):
        return bool(self.tls_cert)

    @property
    def loopback(self):
        return self.bind in LOOPBACK

    def with_auto_token(self, token):
        return dataclasses.replace(self, auto_token=token)

    def to_state(self):
        return {'port': self.port, 'bind': self.bind, 'open_browser': self.open_browser, 'tls_cert': self.tls_cert,
                'tls_key': self.tls_key, 'users': [[name, token] for name, token in self.users],
                'auto_token': self.auto_token}

    @classmethod
    def from_state(cls, value):
        return cls(int(value['port']), value['bind'], bool(value['open_browser']), value['tls_cert'], value['tls_key'],
                   tuple((name, token) for name, token in value['users']), value['auto_token'])


def _flag(name, value):
    word = str(value).strip().casefold()
    if word in TRUE_WORDS:
        return True, None
    if word in FALSE_WORDS:
        return False, None
    return None, texts.refusal('bad_flag', name=name, value=value)


def _port(value):
    text = str(value).strip()
    if not text.isdigit() or not 1 <= int(text) <= 65535:
        return None, texts.refusal('bad_port', value=value)
    return int(text), None


def _users(value):
    """`users` — строгий YAML-список `{name, token}` (дверь ядра `kernel_parse_strict_yaml_non_atomic`)."""
    try:
        documents = state.CTX.kernel_parse_strict_yaml_non_atomic(value)
    except ValueError as error:
        return None, texts.refusal('bad_users', error=error)
    items = documents[0] if documents else None
    if not isinstance(items, list):
        return None, texts.refusal('bad_users', error='not a list')
    users = []
    for item in items:
        if not isinstance(item, dict) or not item.get('name') or not item.get('token'):
            return None, texts.refusal('bad_users', error='name and token are required')
        users.append((str(item['name']), str(item['token'])))
    if len({name for name, _ in users}) != len(users):
        return None, texts.refusal('bad_users', error='names repeat')
    return tuple(users), None


def build(port, bind, open_browser, tls_cert=None, tls_key=None, users=None):
    """Аргументы вызова → `(ServerConfig, None)` либо `(None, текст отказа)`."""
    number, refusal = _port(port)
    if refusal:
        return None, refusal
    browser, refusal = _flag('open_browser', open_browser)
    if refusal:
        return None, refusal
    cert, key = (tls_cert or '').strip(), (tls_key or '').strip()
    if bool(cert) != bool(key):
        return None, texts.refusal('tls_pair')
    if users:
        named, refusal = _users(users)
        if refusal:
            return None, refusal
    else:
        named = tuple((user.name, user.token) for user in state.SETTINGS.server.users)
    return ServerConfig(number, (bind or '').strip() or state.SETTINGS.server.bind, browser, cert, key, named), None
