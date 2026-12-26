# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дочерний процесс стенда: сторона БЕЗ ядра на нашем пакете транспорта (ТЗ 1.11б §3 п.7, §4.9).

Первым действием — перенаправление stdout в stderr (`os.dup(1)` сохраняет пайп к родителю, `os.dup2(2, 1)` отправляет
всё, что пишут «в stdout», в stderr): канал стерилен по построению. Затем `DescriptorChannel` над дескрипторами,
`NativeTransportProtocol` с контекстом стороны без ядра, `Transceiver` с живостью «всегда жив». Сообщения
возвращаются как есть; объекты — как есть, кроме команд: `{'cmd': 'print'}` — посторонний `print` (должен уйти в
stderr), `{'cmd': 'exit', 'code': N, 'last_words': S}` — выход кодом N (перед ним — S в stderr без перевода строки), `{'cmd': 'hang'}` — зависнуть, `{'cmd': 'garbage'}` — написать
мусор прямо в канал (chaos), `{'cmd': 'die_mid_unit'}` — умереть посреди записи единицы (chaos),
`{'cmd': 'big', 'size': N}` — вернуть объект с бинарным чанком стороны без ядра размером N (chaos).
Внешний мир здесь трогается напрямую: процесс без ядра сам есть внешняя среда, актов у него нет.
"""
from tests._support.chunk_records import recorded_chunk
import asyncio
import os
import sys

PROTOCOL_FD = os.dup(1)
os.dup2(2, 1)
sys.stdout = sys.stderr

from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk  # noqa: E402
from kernel.entities.identifiers import ChunkId  # noqa: E402
from kernel.serialization import format as fmt  # noqa: E402
from kernel.serialization.structural import (DetachedUnpackContext, PackModes,  # noqa: E402
                                             RECIPIENT_PROCESS_WITHOUT_KERNEL)
from kernel.transport import (DescriptorChannel, NativeTransportProtocol, Transceiver,  # noqa: E402
                              TransportClosedError)


def _protocol():
    modes = PackModes(recipient=RECIPIENT_PROCESS_WITHOUT_KERNEL, file_ref_threshold=0)
    return NativeTransportProtocol(pack_modes=modes, unpack_context=DetachedUnpackContext())


async def _serve_messages(link):
    while True:
        message = await link.pop_message_async()
        await link.send_message_async(message)


async def _serve_objects(link):
    while True:
        value = await link.pop_object_async()
        command = value.get('cmd') if isinstance(value, dict) else None
        if command == 'print':
            print('посторонний текст из воркера')
            sys.stdout.flush()
            await link.send_object_async({'printed': True})
        elif command == 'exit':
            sys.stderr.write('выхожу по команде\n' + value.get('last_words', ''))
            sys.stderr.flush()
            await link.close_async()
            os._exit(int(value['code']))
        elif command == 'hang':
            while True:
                await asyncio.sleep(3600)
        elif command == 'garbage':
            os.write(PROTOCOL_FD, b'GARBAGE IN THE CHANNEL\r\n')
        elif command == 'die_mid_unit':
            os.write(PROTOCOL_FD, fmt.START_MAGIC + fmt.pack_u32(fmt.VERSION) + fmt.pack_u16(0) + b'\x80\x80\x01' + b'\x00' * 100)
            os._exit(9)
        elif command == 'big':
            body = bytes(bytearray(range(256)) * (int(value['size']) // 256))
            # Идентификаторы рождает только ядро; у стороны без ядра идентификатор чанка — заданный.
            chunk = recorded_chunk(DetachedBinaryChunk(body, type_hint='application/octet-stream'), ChunkId('chunk_echo_0509199200_bcd_big_child'))
            await link.send_object_async({'chunk': chunk})
        else:
            await link.send_object_async(value)


async def main():
    channel = DescriptorChannel(read_fd=0, write_fd=PROTOCOL_FD)
    link = Transceiver(channel, _protocol(), alive=lambda: True, name='echo-child')
    tasks = [asyncio.ensure_future(_serve_messages(link)), asyncio.ensure_future(_serve_objects(link))]
    try:
        await asyncio.gather(*tasks)
    except TransportClosedError:
        for task in tasks:
            task.cancel()
        await link.close_async()
    return 0


if __name__ == '__main__':
    sys.exit(asyncio.run(main()))
