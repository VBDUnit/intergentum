# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Нагрузка модуля `net` (ТЗ модуля net §8, «Soak») — только под `--slow`: тысячи запросов `net` ↔ `net` через пул
(соединения переиспользуются, дескрипторов не прибавляется, пул не пухнет), сотни потоков ответа, чехарда TCP и
веб-сокетов (открыть-закрыть — без утечек), простой сервера с живыми keep-alive-соединениями почти не стоит процессора.

Дескрипторы считаются по `/proc/self/fd` (Linux); где его нет — эти проверки пропускаются, остальные идут. Пороги — с
запасом над замером 23.10 на машине разработки (тысяча запросов — несколько секунд; простой — прибавка в пределах
шума)."""
import asyncio
import unittest

from tests._support import world
from tests.stand.net._support import Client, NetStandCase, free_port

REQUESTS = 1000
PARALLEL = 8
STREAMS = 200
CHURN = 300
#: Дескрипторов сверх исходного после нагрузки: пул (до 8 на хост) + принятые сервером keep-alive + шум оснастки.
FD_SLACK = 40
#: Потолок времени на тысячу запросов, с.
REQUESTS_CEILING = 60.0
#: Простой сервера: длительность замеров, с, и потолок прибавки доли процессора над базой (кванты 0,5 с — копейки).
IDLE_SECONDS = 30.0
IDLE_CPU_SHARE = 0.02
PROC_FD = '/proc/self/fd'


def open_descriptors():
    return len(world.listdir(PROC_FD)) if world.isdir(PROC_FD) else None


class NetSoakTest(NetStandCase):
    async def echo_server(self):
        listener = await self.listen()

        async def handler(item):
            await self.send(item['session'], 200, {'Content-Type': 'text/plain'}, item['path'].encode() * 8)
        task = await self.serve(listener, handler)
        self.addAsyncCleanup(self._cancel, task)
        return f'http://127.0.0.1:{self.port}'

    @staticmethod
    async def _cancel(task):
        task.cancel()

    @staticmethod
    def websockets(status):
        return sum(count for key, count in status['open'].items() if key.startswith('ws.'))

    def assert_descriptors(self, before, what):
        after = open_descriptors()
        if before is not None and after is not None:
            self.assertLessEqual(after - before, FD_SLACK, f'{what}: дескрипторов было {before}, стало {after}')

    async def test_thousand_requests_reuse_the_pool(self):
        base = await self.echo_server()
        await self.act('net.http_client.request', 'GET', base + '/warm')
        before = open_descriptors()
        started = world.monotonic()

        async def worker(index):
            for number in range(index, REQUESTS, PARALLEL):
                result = await self.act('net.http_client.request', 'GET', f'{base}/r{number}')
                assert result['status'] == 200 and result['body'] == f'/r{number}'.encode() * 8, number
        await asyncio.gather(*(worker(index) for index in range(PARALLEL)))
        elapsed = world.monotonic() - started
        self.assertLess(elapsed, REQUESTS_CEILING)
        status = await self.act('net.status.read', module='net')
        self.assertLessEqual(status['pool_idle'], 8, 'пул не пухнет сверх потолка на хост')
        self.assertEqual(status['open'].get('http_client.response', 0), 0, 'открытых ответов не осталось')
        self.assertLessEqual(status['connections'], 2 * PARALLEL, 'сервер держит не больше соединений, чем клиентов')
        self.assert_descriptors(before, 'тысяча запросов')
        self.assert_no_warnings(self.kernel)

    async def test_hundreds_of_streams(self):
        base = await self.echo_server()
        before = open_descriptors()
        for number in range(STREAMS):
            begin = await self.act('net.http_client.stream.begin', 'GET', f'{base}/s{number}')
            body = b''
            while True:
                piece = await self.act('net.http_client.stream.next', begin['talon'])
                body += piece['data']
                if piece['done']:
                    break
            await self.act('net.http_client.stream.finish', begin['talon'])
            self.assertEqual(body, f'/s{number}'.encode() * 8)
        status = await self.act('net.status.read', module='net')
        self.assertEqual(status['open'].get('http_client.response', 0), 0)
        self.assert_descriptors(before, 'потоки ответа')

    async def test_tcp_and_websocket_churn(self):
        tcp = await self.act('net.tcp.listen', self.port)
        iterator = await self.act('net.tcp.accept.begin', tcp)

        async def accept_and_close():
            while True:
                item = await self.act('net.tcp.accept.next', iterator)
                if item.get('done'):
                    return
                await self.act('net.tcp.close', item['connection'])
        acceptor = asyncio.get_running_loop().create_task(accept_and_close())
        before = open_descriptors()
        for _ in range(CHURN):
            connection = await self.act('net.tcp.connect', '127.0.0.1', self.port)
            await self.act('net.tcp.close', connection)
        await self.act('net.tcp.close', tcp)
        await asyncio.wait_for(acceptor, 30)
        self.port = http_port = free_port()
        listener = await self.listen()

        async def upgrade(item):
            ws = await self.act('net.http_server.upgrade_ws', item['session'])
            await self.act('net.ws.close', ws)
        task = await self.serve(listener, upgrade)
        for _ in range(CHURN // 3):
            ws = await self.act('net.ws.connect', f'ws://127.0.0.1:{http_port}/ws')
            await self.act('net.ws.close', ws)
        stop = world.monotonic() + 30
        while self.websockets(await self.act('net.status.read', module='net')) and world.monotonic() < stop:
            await asyncio.sleep(0.1)                          # серверная сторона дочитывает кадры закрытия
        task.cancel()
        self.assertEqual(self.websockets(await self.act('net.status.read', module='net')), 0, 'веб-сокеты разошлись')
        self.assert_descriptors(before, 'чехарда TCP и веб-сокетов')

    async def test_idle_server_costs_almost_nothing(self):
        """Прибавка процессора от простаивающего сервера (слушатель, ждущий `accept.next`, четыре молчащих соединения)
        над базой — тем же ядром без них. Отладочный режим цикла unittest снимает стек на каждый колбэк и сам ест
        половину ядра процессора: на время замера он выключен."""
        loop = asyncio.get_running_loop()
        debug = loop.get_debug()
        loop.set_debug(False)
        self.addCleanup(loop.set_debug, debug)
        base = await self.cpu_share()
        await self.echo_server()
        clients = [await Client.connect(self.port) for _ in range(4)]     # живые соединения без запросов
        loaded = await self.cpu_share()
        for client in clients:
            client.close()
        self.assertLess(loaded - base, IDLE_CPU_SHARE,
                        f'простой сервера: база {base:.1%}, с сервером {loaded:.1%} процессора')

    @staticmethod
    async def cpu_share():
        cpu = world.process_time()
        await asyncio.sleep(IDLE_SECONDS / 2)
        return (world.process_time() - cpu) / (IDLE_SECONDS / 2)


if __name__ == '__main__':
    unittest.main()
