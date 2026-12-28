# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Явная выдача из процесса Python. Подтверждение каждой порции идёт по каналу запуска."""

#: Одно окно канала — до 1 МиБ. Приёмник проверяет размер независимо от процесса.
WINDOW = 1 << 20


def _is_binary(value):
    return isinstance(value, (bytes, bytearray, memoryview)) or hasattr(type(value), '__bytes__')


def publisher(ask, sfs):
    def send(header, data=b'', final=True):
        reply = ask(('output', header, data, final))
        if reply[0] != 'ok':
            raise ValueError(reply[2])

    def file_part(path):
        if not isinstance(path, str):
            raise TypeError('file must be a path string')
        remaining = sfs.stat(path)['size']
        name = path.replace('\\', '/').rsplit('/', 1)[-1]
        header = (True, 'file', name, None, remaining)
        with sfs.open(path, 'rb') as source:
            while remaining:
                data = source.read(min(WINDOW, remaining))
                if not data:
                    raise ValueError('file ended before the expected size')
                send(header, data, False)
                header = None
                remaining -= len(data)
            if source.read(1):
                raise ValueError('file grew during output')
        send(header)

    def publish_result(*args, **kwargs):
        if 'attachment' in kwargs or 'file' in kwargs:
            if args or len(kwargs) != 1:
                raise TypeError('use attachment= or file= alone, without other arguments')
            if 'file' in kwargs:
                return file_part(kwargs['file'])
            index = kwargs['attachment']
            if type(index) is not int or index < 0:
                raise TypeError('attachment must be the zero-based index of a selected input')
            return send((True, 'attachment', index, None, None))
        sep = kwargs.pop('sep', ' ')
        end = kwargs.pop('end', '\n')
        if type(sep) is not str or type(end) is not str:
            raise TypeError('sep and end must be strings')
        named = bool(kwargs)
        if named and (len(args) != 1 or kwargs.keys() - {'id_tail', 'extension'}):
            raise TypeError('id_tail and extension require one binary argument')
        if not all(type(value) is str for value in kwargs.values()):
            raise TypeError('id_tail and extension must be strings')
        first = True

        def part(data, kind, tail=None, extension=None):
            nonlocal first
            header = (first, kind, tail, extension, len(data))
            for pos in range(0, max(1, len(data)), WINDOW):
                send(header, data[pos:pos + WINDOW], pos + WINDOW >= len(data))
                header = None
            first = False

        def text(value):
            part(value.encode('utf-8', 'replace'), 'text')

        if not any(_is_binary(value) for value in args):
            if named:
                raise TypeError('id_tail and extension require one binary argument')
            return text(sep.join(str(value) for value in args) + end)
        for i, value in enumerate(args):
            if i and sep:
                text(sep)
            if _is_binary(value):
                part(bytes(value), 'bytes', kwargs.get('id_tail'), kwargs.get('extension', 'bin'))
            else:
                text(str(value))
        if end:
            text(end)

    return publish_result
