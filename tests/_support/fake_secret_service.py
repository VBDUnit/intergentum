# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настоящая сессионная шина и поддельная служба секретов для тестов хранилища ключей Linux (ТЗ
`TZ_kernel_protected_settings` §3): `dbus-daemon` — эталонная реализация шины, он сам отвергает неправильно размеченные
сообщения, поэтому разговор клиента и службы через него проверяет разметку `kernel/lib/dbus.py` не только сама с собой.
Служба — минимальное подмножество `org.freedesktop.Secret.*` (сеанс `plain`, элементы в памяти).

> **Оснастка — не образец: копировать код из tests/ в ядро и модули запрещено.**"""
import os
import shutil
import socket
import subprocess
import tempfile
import threading

from kernel.lib import dbus

SERVICE = 'org.freedesktop.secrets'
ROOT = '/org/freedesktop/secrets'
DEFAULT_COLLECTION = '/org/freedesktop/secrets/aliases/default'
SESSION = '/org/freedesktop/secrets/session/s1'
ITEM_PREFIX = '/org/freedesktop/secrets/collection/login/i'
CONFIG = '''<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <listen>unix:path={path}</listen>
  <auth>EXTERNAL</auth>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>
'''


def available():
    return shutil.which('dbus-daemon') is not None and hasattr(socket, 'AF_UNIX') and hasattr(os, 'getuid')


class Bus:
    """`dbus-daemon` в своей временной папке: `address` — для `DBUS_SESSION_BUS_ADDRESS`."""

    def __init__(self):
        self.folder = tempfile.mkdtemp(prefix='fake-bus-')
        self.path = os.path.join(self.folder, 'bus')
        config = os.path.join(self.folder, 'bus.conf')
        with open(config, 'w', encoding='utf-8') as handle:
            handle.write(CONFIG.format(path=self.path))
        self.process = subprocess.Popen(['dbus-daemon', f'--config-file={config}', '--nofork', '--print-address=1'],
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.address = self.process.stdout.readline().decode('ascii').strip()
        if not self.address:
            self.close()
            raise RuntimeError('dbus-daemon не поднялся')

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(9)
            except subprocess.TimeoutExpired:
                self.process.kill()
        for stream in (self.process.stdout, self.process.stderr):
            if stream is not None:
                stream.close()
        shutil.rmtree(self.folder, ignore_errors=True)


class Connection:
    def __init__(self, path):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(9)
        self.sock.connect(path)
        self.sock.sendall(b'\0' + dbus.auth_external(os.getuid()))
        self.buffer = b''
        while b'\r\n' not in self.buffer:
            self.buffer += self.sock.recv(4096)
        line, _sep, self.buffer = self.buffer.partition(b'\r\n')
        assert line.startswith(b'OK '), line
        self.sock.sendall(b'BEGIN\r\n')
        self.serial = 0
        self.name = self.call('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus', 'Hello')[0]

    def next_serial(self):
        self.serial += 1
        return self.serial

    def receive(self):
        while True:
            parsed = dbus.parse_message(self.buffer)
            if parsed is not None:
                message, used = parsed
                self.buffer = self.buffer[used:]
                return message
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError('шина закрыла соединение')
            self.buffer += chunk

    def call(self, destination, path, interface, member, signature='', body=()):
        serial = self.next_serial()
        self.sock.sendall(dbus.method_call(serial, destination=destination, path=path, interface=interface,
                                           member=member, signature=signature, body=body))
        while True:
            message = self.receive()
            if message.reply_serial == serial:
                if message.type == dbus.ERROR:
                    raise RuntimeError(f'{message.error_name}: {message.body}')
                return message.body

    def close(self):
        self.sock.close()


class FakeSecretService:
    """Служба секретов в потоке: `items` — путь элемента → (атрибуты, секрет); `locked` — элементы запертой связки
    (`Unlock` отвечает приглашением человеку); `calls` — имена вызванных методов."""

    def __init__(self, bus):
        self.connection = Connection(bus.path)
        [reply] = self.connection.call('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus',
                                       'RequestName', 'su', [SERVICE, 0])
        assert reply == 1, f'имя службы не получено: {reply}'
        self.items = {}
        self.locked = set()
        self.calls = []
        self.counter = 0
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self._serve, name='fake-secret-service', daemon=True)
        self.connection.sock.settimeout(0.2)
        self.thread.start()

    def close(self):
        self.stopping.set()
        self.thread.join(9)
        self.connection.close()

    def _reply(self, message, signature='', body=()):
        self.connection.sock.sendall(dbus.method_return(self.connection.next_serial(), reply_serial=message.serial,
                                                        destination=message.sender, signature=signature, body=body))

    def _error(self, message, name, text):
        self.connection.sock.sendall(dbus.error_message(self.connection.next_serial(), reply_serial=message.serial,
                                                        destination=message.sender, name=name, text=text))

    def _match(self, attributes):
        return [path for path, (item, _secret) in sorted(self.items.items())
                if all(item.get(key) == value for key, value in attributes.items())]

    def _serve(self):
        while not self.stopping.is_set():
            try:
                message = self.connection.receive()
            except (socket.timeout, TimeoutError):
                continue
            except OSError:
                return
            if message.type != dbus.METHOD_CALL:
                continue
            self.calls.append(message.member)
            self._handle(message)

    def _handle(self, message):
        member, body = message.member, message.body
        if member == 'OpenSession':
            return self._reply(message, 'vo', [('s', ''), SESSION])
        if member == 'CreateItem' and message.path == DEFAULT_COLLECTION:
            properties, (_session, _parameters, secret, _content_type), replace = body
            attributes = properties['org.freedesktop.Secret.Item.Attributes'][1]
            existing = self._match(attributes)
            if existing and replace:
                path = existing[0]
            else:
                self.counter += 1
                path = f'{ITEM_PREFIX}{self.counter}'
            self.items[path] = (dict(attributes), bytes(secret))
            return self._reply(message, 'oo', [path, '/'])
        if member == 'SearchItems':
            found = self._match(body[0])
            return self._reply(message, 'aoao', [[p for p in found if p not in self.locked],
                                                 [p for p in found if p in self.locked]])
        if member == 'Unlock':
            if any(path in self.locked for path in body[0]):
                return self._reply(message, 'aoo', [[], '/org/freedesktop/secrets/prompt/p1'])
            return self._reply(message, 'aoo', [body[0], '/'])
        if member == 'GetSecrets':
            secrets = {path: (SESSION, b'', self.items[path][1], 'application/octet-stream')
                       for path in body[0] if path in self.items}
            return self._reply(message, 'a{o(oayays)}', [secrets])
        if member == 'Delete' and message.path in self.items:
            del self.items[message.path]
            return self._reply(message, 'o', ['/'])
        return self._error(message, 'org.freedesktop.DBus.Error.UnknownMethod', f'нет метода {member}')
