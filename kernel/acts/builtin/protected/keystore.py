# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Хранилища ключей ОС для главного ключа защищённых настроек (ТЗ `TZ_kernel_protected_settings` §2.4, решение
архитектора 24.10: все три ОС) — тела приватных актов `protected.keystore.*`.

- Windows — DPAPI учётной записи: `protect(data) → blob`, `unprotect(blob) → data` (`crypt32`). Блоб лежит в файле
  ключа; скопированный на другую машину или другому пользователю, он не раскрывается.
- macOS — связка ключей пользователя: `store` / `load` / `remove` по паре «служба, учётная запись»
  (`Security.framework`, функции `SecKeychain*GenericPassword` — их сигнатуры проще словарей `SecItem*`, а в связке
  ключей они дают тот же элемент).
- Linux — Secret Service по сессионной шине D-Bus (своя разметка — `kernel/lib/dbus.py`): `store` / `load` /
  `remove` по атрибутам элемента; алгоритм сеанса `plain` — секрет идёт по локальному сокету шины, как у всех
  клиентов службы без шифрования сеанса.

Недоступность хранилища (нет шины, нет службы, связка заперта и просит человека, чужая ОС) — `ActRefusedRuntimeError`
с причиной: ядро уходит на запасной путь файлом. Единственное место ядра, где `ctypes` и сокет шины легальны."""
import os
import socket
import sys

from kernel.acts.errors import ActRefusedRuntimeError, ActRefusedTypeError
from kernel.lib import dbus

#: Срок разговора с шиной: каждый шаг (подключение, вызов) — секунды на локальном сокете; 9 с — с запасом на
#: загруженную машину, вечного ожидания нет.
BUS_TIMEOUT = 9.0
SECRETS_SERVICE = 'org.freedesktop.secrets'
SECRETS_PATH = '/org/freedesktop/secrets'
DEFAULT_COLLECTION = '/org/freedesktop/secrets/aliases/default'
SERVICE_INTERFACE = 'org.freedesktop.Secret.Service'
COLLECTION_INTERFACE = 'org.freedesktop.Secret.Collection'
ITEM_INTERFACE = 'org.freedesktop.Secret.Item'
NO_PROMPT = '/'
CONTENT_TYPE = 'application/octet-stream'
#: Коды связки ключей macOS (`SecBase.h`).
ERR_SEC_ITEM_NOT_FOUND = -25300
ERR_SEC_DUPLICATE_ITEM = -25299
#: DPAPI без окон: ключ создаётся и раскрывается без вопроса человеку.
CRYPTPROTECT_UI_FORBIDDEN = 0x1


def _unavailable(reason):
    return ActRefusedRuntimeError(f'хранилище ключей ОС недоступно: {reason}')


def _check_bytes(data):
    if not isinstance(data, bytes):
        raise ActRefusedTypeError(f'данные — bytes, получено {type(data).__name__}')
    return data


# --- Windows: DPAPI ---

def _dpapi(data, protect):
    if sys.platform != 'win32':
        raise _unavailable('DPAPI есть только в Windows')
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_char))]
    source = ctypes.create_string_buffer(data, len(data))
    given = Blob(len(data), ctypes.cast(source, ctypes.POINTER(ctypes.c_char)))
    result = Blob()
    crypt32 = ctypes.windll.crypt32
    call = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if not call(ctypes.byref(given), None, None, None, None, CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(result)):
        raise _unavailable(f'DPAPI отказал (код {ctypes.GetLastError()})')
    try:
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(result.pbData)


def dpapi_protect(data):
    return _dpapi(_check_bytes(data), True)


def dpapi_unprotect(blob):
    return _dpapi(_check_bytes(blob), False)


# --- macOS: связка ключей ---

def _security():
    if sys.platform != 'darwin':
        raise _unavailable('связка ключей есть только в macOS')
    import ctypes
    security = ctypes.cdll.LoadLibrary('/System/Library/Frameworks/Security.framework/Security')
    core = ctypes.cdll.LoadLibrary('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
    return ctypes, security, core


def _find(ctypes, security, service, account):
    length = ctypes.c_uint32()
    data = ctypes.c_void_p()
    item = ctypes.c_void_p()
    status = security.SecKeychainFindGenericPassword(None, len(service), service, len(account), account,
                                                     ctypes.byref(length), ctypes.byref(data), ctypes.byref(item))
    if status == ERR_SEC_ITEM_NOT_FOUND:
        return None, None
    if status != 0:
        raise _unavailable(f'связка ключей: поиск — код {status}')
    try:
        return ctypes.string_at(data, length.value), item
    finally:
        security.SecKeychainItemFreeContent(None, data)


def keychain_store(service, account, data):
    ctypes, security, core = _security()
    service, account, data = service.encode('utf-8'), account.encode('utf-8'), _check_bytes(data)
    status = security.SecKeychainAddGenericPassword(None, len(service), service, len(account), account, len(data),
                                                    data, None)
    if status == ERR_SEC_DUPLICATE_ITEM:
        _old, item = _find(ctypes, security, service, account)
        try:
            status = security.SecKeychainItemModifyAttributesAndData(item, None, len(data), data)
        finally:
            core.CFRelease(item)
    if status != 0:
        raise _unavailable(f'связка ключей: запись — код {status}')
    return None


def keychain_load(service, account):
    ctypes, security, core = _security()
    value, item = _find(ctypes, security, service.encode('utf-8'), account.encode('utf-8'))
    if item is not None:
        core.CFRelease(item)
    return value


def keychain_remove(service, account):
    ctypes, security, core = _security()
    _value, item = _find(ctypes, security, service.encode('utf-8'), account.encode('utf-8'))
    if item is None:
        return False
    try:
        status = security.SecKeychainItemDelete(item)
    finally:
        core.CFRelease(item)
    if status != 0:
        raise _unavailable(f'связка ключей: удаление — код {status}')
    return True


# --- Linux: Secret Service по D-Bus ---

def _bus_address():
    address = os.environ.get('DBUS_SESSION_BUS_ADDRESS')
    if not address:
        runtime = os.environ.get('XDG_RUNTIME_DIR')
        if runtime and os.path.exists(os.path.join(runtime, 'bus')):
            return os.path.join(runtime, 'bus'), False
        raise _unavailable('нет сессионной шины D-Bus (DBUS_SESSION_BUS_ADDRESS не задан)')
    for entry in address.split(';'):
        transport, _sep, options = entry.partition(':')
        if transport != 'unix':
            continue
        values = dict(item.partition('=')[::2] for item in options.split(',') if '=' in item)
        if 'path' in values:
            return values['path'], False
        if 'abstract' in values:
            return values['abstract'], True
    raise _unavailable(f'адрес шины без пути сокета Unix: {address}')


class _Bus:
    """Соединение с сессионной шиной: авторизация `EXTERNAL`, `Hello`, вызовы методов с ожиданием ответа."""

    def __init__(self):
        if not hasattr(socket, 'AF_UNIX'):
            raise _unavailable('нет сокетов Unix')
        path, abstract = _bus_address()
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(BUS_TIMEOUT)
        self.buffer = b''
        self.serial = 0
        try:
            self.sock.connect('\0' + path if abstract else path)
            self.sock.sendall(b'\0' + dbus.auth_external(os.getuid()))
            line = self._line()
            if not line.startswith(b'OK '):
                raise _unavailable(f'шина отказала в авторизации: {line[:80]!r}')
            self.sock.sendall(b'BEGIN\r\n')
            self.call('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus', 'Hello')
        except OSError as error:
            self.sock.close()
            raise _unavailable(f'шина D-Bus: {error}') from None
        except BaseException:
            self.sock.close()
            raise

    def close(self):
        self.sock.close()

    def _line(self):
        while b'\r\n' not in self.buffer:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise _unavailable('шина закрыла соединение при авторизации')
            self.buffer += chunk
        line, _sep, self.buffer = self.buffer.partition(b'\r\n')
        return line

    def _message(self):
        while True:
            parsed = dbus.parse_message(self.buffer)
            if parsed is not None:
                message, used = parsed
                self.buffer = self.buffer[used:]
                return message
            chunk = self.sock.recv(65536)
            if not chunk:
                raise _unavailable('шина закрыла соединение')
            self.buffer += chunk

    def call(self, destination, path, interface, member, signature='', body=()):
        self.serial += 1
        serial = self.serial
        self.sock.sendall(dbus.method_call(serial, destination=destination, path=path, interface=interface,
                                           member=member, signature=signature, body=body))
        while True:
            message = self._message()
            if message.reply_serial != serial or message.type not in (dbus.METHOD_RETURN, dbus.ERROR):
                continue                                 # сигналы и чужие ответы — не наш разговор
            if message.type == dbus.ERROR:
                text = message.body[0] if message.body and isinstance(message.body[0], str) else ''
                raise _unavailable(f'{member}: {message.error_name} {text}'.strip())
            return message.body


def _secrets(operation, *args):
    bus = _Bus()
    try:
        _output, session = bus.call(SECRETS_SERVICE, SECRETS_PATH, SERVICE_INTERFACE, 'OpenSession', 'sv',
                                    ['plain', ('s', '')])
        return operation(bus, session, *args)
    finally:
        bus.close()


def _search(bus, attributes):
    unlocked, locked = bus.call(SECRETS_SERVICE, SECRETS_PATH, SERVICE_INTERFACE, 'SearchItems', 'a{ss}',
                                [attributes])
    if locked:
        opened, prompt = bus.call(SECRETS_SERVICE, SECRETS_PATH, SERVICE_INTERFACE, 'Unlock', 'ao', [locked])
        if prompt != NO_PROMPT:
            raise _unavailable('связка заперта и просит человека отпереть её')
        unlocked = list(unlocked) + list(opened)
    return list(unlocked)


def _store(bus, session, label, attributes, data):
    properties = {f'{ITEM_INTERFACE}.Label': ('s', label), f'{ITEM_INTERFACE}.Attributes': ('a{ss}', attributes)}
    _item, prompt = bus.call(SECRETS_SERVICE, DEFAULT_COLLECTION, COLLECTION_INTERFACE, 'CreateItem',
                             'a{sv}(oayays)b', [properties, (session, b'', data, CONTENT_TYPE), True])
    if prompt != NO_PROMPT:
        raise _unavailable('связка по умолчанию просит человека подтвердить запись')
    return None


def _load(bus, session, attributes):
    items = _search(bus, attributes)
    if not items:
        return None
    [secrets] = bus.call(SECRETS_SERVICE, SECRETS_PATH, SERVICE_INTERFACE, 'GetSecrets', 'aoo', [items[:1], session])
    secret = secrets.get(items[0])
    return bytes(secret[2]) if secret is not None else None


def _remove(bus, session, attributes):
    removed = False
    for item in _search(bus, attributes):
        [prompt] = bus.call(SECRETS_SERVICE, item, ITEM_INTERFACE, 'Delete')
        if prompt != NO_PROMPT:
            raise _unavailable('связка просит человека подтвердить удаление')
        removed = True
    return removed


def _check_attributes(attributes):
    if not isinstance(attributes, dict) or not attributes or not all(
            isinstance(key, str) and isinstance(value, str) for key, value in attributes.items()):
        raise ActRefusedTypeError('атрибуты элемента — непустой словарь строк')
    return attributes


def secret_service_store(label, attributes, data):
    if not isinstance(label, str):
        raise ActRefusedTypeError('подпись элемента — строка')
    return _secrets(_store, label, _check_attributes(attributes), _check_bytes(data))


def secret_service_load(attributes):
    return _secrets(_load, _check_attributes(attributes))


def secret_service_remove(attributes):
    return _secrets(_remove, _check_attributes(attributes))
