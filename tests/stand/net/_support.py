# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля `net` (ТЗ модуля net §8): настоящее ядро с менеджером тулов, настоящий модуль `modules/net`,
загруженный явной дверью из набора одного модуля (копия папки — одна на процесс тестов). Внешний мир — настоящий
localhost: клиент — сокеты asyncio в оснастке стенда (стенду внешний мир разрешён, `general-coding` §13.6).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio
import os
import shutil
import socket
import ssl
import tempfile

from tests._support.frames import as_module
from tests.base import ROOT
from tests._support.fixtures import forget_foreign_packages
from tests.contract.kernel.tools_manager._support import A, ToolsAsyncContractCase

__all__ = ('NetStandCase', 'A', 'as_module', 'MODULE', 'free_port', 'Client', 'TLS_CERT', 'TLS_KEY')

MODULE = 'net'
SOURCE_DIR = os.path.join(ROOT, 'modules', MODULE)
#: Самоподписанная пара для `localhost` / `127.0.0.1` (EC P-256, срок 100 лет): stdlib сертификатов не выпускает,
#: пара выпущена `openssl req -x509` один раз и лежит в оснастке. Ключ — только для стенда, секретом не является.
FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures')
TLS_CERT = os.path.join(FIXTURES, 'localhost_cert.pem')
TLS_KEY = os.path.join(FIXTURES, 'localhost_key.pem')
#: Срок ожиданий клиента стенда: localhost отвечает за миллисекунды, 10 с — запас на нагруженную машину CI.
CLIENT_DEADLINE = 10.0
_SET = []


def module_set():
    """Папка набора с копией модуля `net` — одна на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-net-')
        atexit.register(shutil.rmtree, folder, True)
        shutil.copytree(SOURCE_DIR, os.path.join(folder, MODULE), ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SET.append(folder)
    return _SET[0]


def free_port():
    """Свободный порт localhost (ОС выдаёт по bind на 0; гонка с чужим процессом теоретически возможна)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


def port_is_free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(('127.0.0.1', port))
        except OSError:
            return False
    return True


class Client:
    """Сырой клиент на сокете: запрос байтами, ответ — читать до конца головы и тела (по длине / chunked / закрытию)."""

    def __init__(self, reader, writer):
        self.reader = reader
        self.writer = writer

    @classmethod
    async def connect(cls, port, tls=False):
        """`tls` — доверять только паре стенда и проверять имя `localhost`."""
        options = {}
        if tls:
            options = {'ssl': ssl.create_default_context(cafile=TLS_CERT), 'server_hostname': 'localhost'}
        reader, writer = await asyncio.wait_for(asyncio.open_connection('127.0.0.1', port, **options),
                                                CLIENT_DEADLINE)
        return cls(reader, writer)

    async def send(self, data):
        self.writer.write(data)
        await self.writer.drain()

    async def head(self):
        """Голова ответа: `(код, заголовки)`; соединение закрыто — `None`."""
        raw = await asyncio.wait_for(self.reader.readuntil(b'\r\n\r\n'), CLIENT_DEADLINE)
        lines = raw.decode('latin-1').split('\r\n')
        status = int(lines[0].split(' ')[1])
        headers = {}
        for line in lines[1:]:
            if line:
                name, _, value = line.partition(':')
                headers[name.strip().lower()] = value.strip()
        return status, headers

    async def body(self, headers):
        if 'content-length' in headers:
            return await asyncio.wait_for(self.reader.readexactly(int(headers['content-length'])), CLIENT_DEADLINE)
        if headers.get('transfer-encoding') == 'chunked':
            out = b''
            while True:
                size = int((await asyncio.wait_for(self.reader.readline(), CLIENT_DEADLINE)).strip(), 16)
                if size == 0:
                    await asyncio.wait_for(self.reader.readline(), CLIENT_DEADLINE)
                    return out
                out += await asyncio.wait_for(self.reader.readexactly(size), CLIENT_DEADLINE)
                await asyncio.wait_for(self.reader.readline(), CLIENT_DEADLINE)
        return await asyncio.wait_for(self.reader.read(), CLIENT_DEADLINE)

    async def response(self):
        status, headers = await self.head()
        return status, headers, await self.body(headers)

    async def closed(self):
        """Сервер закрыл соединение: чтение отдаёт конец (или сброс)."""
        try:
            data = await asyncio.wait_for(self.reader.read(1), CLIENT_DEADLINE)
        except ConnectionError:
            return True
        return data == b''

    def close(self):
        self.writer.close()


def write_settings(overrides):
    """`settings.toml` копии модуля: стоковый текст с заменой значений `{(секция, ключ): значение}` — перед каждым
    ядром (копия одна на процесс, правки прошлого теста не переживают следующий)."""
    with open(os.path.join(SOURCE_DIR, 'settings.toml'), encoding='utf-8') as stream:
        lines = stream.read().splitlines()
    section = None
    left = dict(overrides)
    for index, line in enumerate(lines):
        if line.startswith('['):
            section = line.strip('[]')
        key = line.partition(' = ')[0]
        if (section, key) in left:
            value = left.pop((section, key))
            lines[index] = f'{key} = ' + (f'"{value}"' if isinstance(value, str) else str(value))
    if left:
        raise KeyError(f'нет таких настроек net: {sorted(left)}')
    with open(os.path.join(module_set(), MODULE, 'settings.toml'), 'w', encoding='utf-8') as stream:
        stream.write('\n'.join(lines) + '\n')


class NetStandCase(ToolsAsyncContractCase):
    #: Правки настроек `net` этого класса тестов: `{(секция, ключ): значение}`.
    OVERRIDES = {}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        write_settings(self.OVERRIDES)
        self.kernel = self.make_tools_kernel()
        forget_foreign_packages(module_set())
        self.kernel.modules.kernel_load_modules_non_atomic(module_set(), {MODULE: {'critical': True}})
        # Штатная выгрузка в конце: `net` закрывает слушатели, соединения и пул (иначе сокеты ждут сборщика).
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async, 0)
        self.room_id, self.root = self.room(self.kernel)
        self.port = free_port()

    async def act(self, name, *args, module='consumer'):
        """Позвать акт `net` от имени модуля-потребителя (кадр модуля — идентичность и владелец)."""
        with as_module(module):
            return (await self.kernel.acts.kernel_get_act_atomic(name).run_async(*args)).value

    async def listen(self, *args, module='consumer'):
        return await self.act('net.http_server.listen', self.port, *args, module=module)

    async def serve(self, listener, handler, module='consumer'):
        """Цикл потребителя: `accept.next` → `handler(элемент)`; конец — `{done}`. Возвращает задачу цикла."""
        iterator = await self.act('net.http_server.accept.begin', listener, module=module)

        async def loop():
            while True:
                item = await self.act('net.http_server.accept.next', iterator, module=module)
                if item.get('done'):
                    return
                await handler(item)
        return asyncio.get_running_loop().create_task(loop())

    async def send(self, session, status=None, headers=None, body=b'', more=False, timeout=None, module='consumer'):
        return await self.act('net.http_server.send', session, status, headers, body, more, timeout, module=module)
