# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Процесс без ядра. Читает команды до EOF и возвращает по одному ответу на кадр."""
import os
import sys

from kernel.transport.protocol import KIND_OBJECT
from modules.hardware.protocol import READ_CHUNK, READY, native_protocol

from modules.hardware.lib import system_info
from modules.hardware.lib.system_info._common import result
from modules.hardware.lib.system_info.fields import valid_names


def _answer(request):
    if (not isinstance(request, tuple) or len(request) != 3 or request[0] != 'request'
            or type(request[1]) is not int):
        raise ValueError('invalid system information request')
    _, sequence, operation = request
    if valid_names(operation):
        value = system_info.collect(operation)
    elif not isinstance(operation, str) or operation not in system_info.__all__:
        value = result('unsupported', issues=({'field': None, 'reason': 'operation'},))
    else:
        value = getattr(system_info, operation)()
    return 'result', sequence, value


def _send(protocol, descriptor, value):
    data, _holds = protocol.encode_object(value)
    remaining = memoryview(data)
    while remaining:
        size = os.write(descriptor, remaining)
        if size <= 0:
            raise BrokenPipeError('system information pipe closed while writing')
        remaining = remaining[size:]


def main():
    output = os.dup(sys.stdout.fileno())
    try:
        if sys.platform == 'win32':
            import msvcrt
            msvcrt.setmode(output, os.O_BINARY)
        with open(os.devnull, 'wb') as quiet:
            os.dup2(quiet.fileno(), sys.stdout.fileno())
            os.dup2(quiet.fileno(), sys.stderr.fileno())
        protocol = native_protocol()
        decoder = protocol.decoder()
        _send(protocol, output, READY)
        while chunk := sys.stdin.buffer.read1(READ_CHUNK):
            for unit in decoder.feed(chunk):
                if unit.kind != KIND_OBJECT:
                    raise ValueError('expected an object frame')
                _send(protocol, output, _answer(unit.value))
        decoder.finish()
    finally:
        os.close(output)


if __name__ == '__main__':
    main()
