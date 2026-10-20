# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Записи-результаты встроенных актов (041_builtin) — именованные кортежи, объявленные ядром (вердикт архитектора по
S-15 второго ревью): одна форма на каталог, поля по имени, без словарей со строковыми ключами и позиционных кортежей.

Граница типов акта (арх 041 §4) замкнута: наследники кортежа за неё не проходят — кроме записей из `RECORDS` ниже,
которые граница клонирует с сохранением вида. Тело возвращает запись, ядро читает поля по имени; новая запись —
строка здесь и строка в каталоге 041_builtin.
"""
import collections

#: Уровни приоритета `proc.priority` — одни на все ОС; объявлены в слое процессов, здесь — переиздание для актов.
from sync.processes import (PRIORITY_ABOVE_NORMAL, PRIORITY_BELOW_NORMAL, PRIORITY_HIGH, PRIORITY_IDLE,
                            PRIORITY_LEVELS, PRIORITY_NORMAL)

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
#: `sys.machine.passport`: паспорт текущей машины (ОС, её релиз и версия, архитектура, число ядер) и его хеш —
#: sha256 полей по порядку (концепт 090 «Паспорт машины»; ТЗ 1.15ж, пакет 6.1).
MachinePassport = collections.namedtuple('MachinePassport', 'system release version machine cpu_count hash')
#: `sys.memory.info`: ОЗУ машины без файла подкачки, байт; `None` — ОС не отдаёт.
MemoryInfo = collections.namedtuple('MemoryInfo', 'total available')
#: `block.stat`: отпечаток целостности файла — размер и время изменения в наносекундах.
FileStamp = collections.namedtuple('FileStamp', 'size mtime_ns')
#: `proc.spawn`: талоны процесса и трёх его потоков (ТЗ 1.11б §2.6) и pid процесса (перечень дочерних миров, 1.15б).
ProcessHandles = collections.namedtuple('ProcessHandles', 'process stdin stdout stderr pid', defaults=(None,))
#: `sys.process.list`: процесс машины — pid и имя всегда, жетон старта, родитель и путь — по запросу и по возможности.
ProcessInfo = collections.namedtuple('ProcessInfo', 'pid name start parent path command_line', defaults=(None,))

#: `fs.file.link_info`: имя без разыменования ссылок — вид имени (`LINK_KIND_*`) и число имён файла.
LinkInfo = collections.namedtuple('LinkInfo', 'kind links')
LINK_KIND_FILE = 'file'
LINK_KIND_DIR = 'dir'
LINK_KIND_SYMLINK = 'link'
LINK_KIND_OTHER = 'other'

#: Все записи, которые граница типов пропускает и клонирует как записи (замкнутый перечень).
RECORDS = frozenset((FileInfo, DirEntry, DriveInfo, LocalTime, PlatformInfo, MemoryInfo, FileStamp, ProcessHandles,
                     ProcessInfo, MachinePassport, LinkInfo))
