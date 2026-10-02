# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Записи-результаты встроенных актов (041_builtin) — именованные кортежи, объявленные ядром (вердикт архитектора по
S-15 второго ревью): одна форма на каталог, поля по имени, без словарей со строковыми ключами и позиционных кортежей.

Граница типов акта (арх 041 §4) замкнута: наследники кортежа за неё не проходят — кроме записей из `RECORDS` ниже,
которые граница клонирует с сохранением вида. Тело возвращает запись, ядро читает поля по имени; новая запись —
строка здесь и строка в каталоге 041_builtin.
"""
import collections

#: `fs.file.info`: размер, время изменения и создания (`datetime` с поясом), признаки, права.
FileInfo = collections.namedtuple('FileInfo', 'size modified created is_dir is_file mode')
#: `fs.dir.list`: элемент перечня папки.
DirEntry = collections.namedtuple('DirEntry', 'name is_dir is_file size')
#: `fs.drive.list`: носитель и его объём в байтах.
DriveInfo = collections.namedtuple('DriveInfo', 'path total used free')
#: `sys.time.local`: местное время по полям; `utc_offset` — секунды.
LocalTime = collections.namedtuple('LocalTime', 'year month day hour minute second microsecond utc_offset')
#: `sys.platform`: система, релиз, машина, версия python.
PlatformInfo = collections.namedtuple('PlatformInfo', 'system release machine python')
#: `sys.memory.info`: ОЗУ машины без файла подкачки, байт; `None` — ОС не отдаёт.
MemoryInfo = collections.namedtuple('MemoryInfo', 'total available')
#: `block.stat`: отпечаток целостности файла — размер и время изменения в наносекундах.
FileStamp = collections.namedtuple('FileStamp', 'size mtime_ns')
#: `proc.spawn`: талоны процесса и трёх его потоков (ТЗ 1.11б §2.6).
ProcessHandles = collections.namedtuple('ProcessHandles', 'process stdin stdout stderr')
#: `stdio.self`: талоны собственных потоков процесса.
StdioHandles = collections.namedtuple('StdioHandles', 'stdin stdout stderr')

#: Все записи, которые граница типов пропускает и клонирует как записи (замкнутый перечень).
RECORDS = frozenset((FileInfo, DirEntry, DriveInfo, LocalTime, PlatformInfo, MemoryInfo, FileStamp, ProcessHandles,
                     StdioHandles))
