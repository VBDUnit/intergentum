# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Поимённый белый список «мимо актов» (концепт и арх 041, правило 1; ТЗ 1.15ж, пакет 6.3; вердикты 1.5, 8.3).

Каждая строка — файл и функция (полное имя внутри файла: `Класс.метод`; `<module>` — импорты уровня файла; `*` —
файл целиком, только поставщик мира слоя примитивов), никогда категория. Список — единственный источник для правила
линтера `outside_world_outside_acts` и правила слоя `sync_world_outside_provider` и для реестра
`docs_ru/dev/registries/OUTSIDE_WORLD_WHITELIST.md`. Контрольная сумма `CHECKSUM` пересчитывается руками при любой
правке строк (`python -c "from tools.lint.outside_world_whitelist import checksum; print(checksum())"`): строка без
пересчёта — красный тест `tests/lint/test_outside_world_whitelist.py`. Правка списка — по вердикту архитектора.
"""
import hashlib

#: (файл, функция, зачем мимо актов, основание).
WHITELIST = (
    ('kernel/bootlog.py', 'BootLogger._write_direct', 'прямая запись boot-лога до старта актов', 'вердикт A-02'),
    ('kernel/stderr.py', '_open_sink', 'собственная копия stderr процесса для писателя', '040; 080'),
    ('kernel/stderr.py', 'StderrWriter._write', 'запись дубля ERROR/CRITICAL мимо актов', '040; 080'),
    ('kernel/serialization/structural/detached.py', 'FileBody._fingerprint',
     'отпечаток файла тела у стороны без ядра (воркер) до и после чтения', '041 п.1; записка структурной сериализации §3.7'),
    ('kernel/serialization/structural/detached.py', 'FileBody._read',
     'чтение файла тела стороной без ядра (воркер пула)', '041 п.1; записка структурной сериализации §3.7'),
    ('kernel/transport/channel.py', 'DescriptorChannel.close_async', 'канал байт стороны без ядра: закрыть дескриптор',
     '075 §1'),
    ('kernel/transport/channel.py', 'DescriptorChannel.close_write_async',
     'канал байт стороны без ядра: закрыть дескриптор записи', '075 §1'),
    ('kernel/transport/channel.py', '_read_step', 'канал байт стороны без ядра: чтение дескриптора', '075 §1'),
    ('kernel/transport/channel.py', '_write_all', 'канал байт стороны без ядра: запись в дескриптор', '075 §1'),
    ('kernel/transport/pipe_wait.py', '<module>', 'ожидание данных в трубе: select / PeekNamedPipe по платформе',
     '075 §2; вердикт 3.3'),
    ('kernel/transport/pipe_wait.py', 'wait_readable', 'ожидание данных в трубе квантами — ядро и сторона без ядра',
     '075 §2; вердикт 3.3'),
    ('kernel/workers/executor.py', 'WorkerExecutor.__init__', 'исполнитель воркера — процесс без ядра: pid родителя',
     '045'),
    ('kernel/workers/executor.py', 'WorkerExecutor._parent_alive', 'исполнитель воркера: жив ли родитель', '045'),
    ('kernel/workers/executor.py', 'mark_progress', 'метка хода в stderr воркера', '045; ТЗ 1.11г'),
    ('kernel/workers/executor.py', 'bind_to_parent_death',
     'воркер просит ОС убить его вместе с родителем (prctl PR_SET_PDEATHSIG)', 'ТЗ 1.15ж, пакет 6.22; вердикт 4.2'),
    ('kernel/workers/executor.py', '_orphan_exit', 'выход воркера-сироты без финализации', 'ТЗ 1.15ж, пакет 6.22'),
    ('sync/os_world.py', '*', 'поставщик мира слоя примитивов на ОС', '006 «Мир — поставщиком»'),
    ('sync/processes.py', '*', 'ответы ОС о процессах для поставщика мира', '006 «Мир — поставщиком»'),
    ('sync/shared_memory.py', 'LockFile.open', 'файл замков сегмента — субстрат межпроцессного примитива',
     '006 «Межпроцессный этаж»'),
    ('sync/shared_memory.py', 'LockFile.unlink', 'файл замков сегмента — субстрат межпроцессного примитива',
     '006 «Межпроцессный этаж»'),
)

#: sha256 строк «файл::функция» по порядку списка — пересчитывается руками (см. шапку).
CHECKSUM = '77673dff19e949d3ffd1ac52f5c118544d89c1e5ca2db606f5fd55fdaa71b5b4'


def checksum(rows=WHITELIST):
    text = '\n'.join(f'{path}::{function}' for path, function, _why, _source in rows)
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def allowed(path, function):
    """Пропускает ли список нарушение в файле `path` внутри функции `function` (`<module>` — уровень файла)."""
    return any(row_path == path and row_function in (function, '*') for row_path, row_function, _w, _s in WHITELIST)


def whole_files():
    return tuple(path for path, function, _w, _s in WHITELIST if function == '*')
