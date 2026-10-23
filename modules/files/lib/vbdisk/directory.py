# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
Слой директорий поверх Fat32.

Директория — это цепочка кластеров с 32-байтовыми записями. Здесь:
  - чтение всех записей (через dirent.parse_directory);
  - добавление записи (короткая 8.3 либо LFN + короткий алиас) в свободные слоты,
    с ростом цепочки при нехватке места;
  - удаление (пометка слотов 0xE5);
  - поиск по имени (регистронезависимо, как в FAT).

Синхронизацию обеспечивает вызывающий (FileSystem под RW-локом диска).
"""

from . import dirent as D
from . import fatconst as C
from .errors import FSCorruptionError


class Directory:
    def __init__(self, fs, start_cluster: int):
        self.fs = fs                    # Fat32
        self.start = start_cluster

    # --- низкоуровневое чтение/запись всей директории ---

    def _clusters(self) -> list:
        return list(self.fs.follow_chain(self.start))

    def _read_all(self) -> bytearray:
        data = bytearray()
        for c in self._clusters():
            data += self.fs.read_cluster(c)
        return data

    def _write_all(self, data: bytearray) -> None:
        """Записать буфер обратно в цепочку, дорастив её кластерами при нужде.
        Директории не сжимаем (стандартная практика FAT)."""
        cs = self.fs.geom.cluster_size
        if len(data) % cs:
            data += b"\x00" * (cs - (len(data) % cs))
        need = len(data) // cs
        chain = self._clusters()
        # дорастить цепочку
        while len(chain) < need:
            newc = self.fs.alloc_cluster()          # помечен EOC
            self.fs.set_fat(chain[-1], newc)        # связать
            self.fs.zero_cluster(newc)
            chain.append(newc)
        for idx, c in enumerate(chain):
            self.fs.write_cluster(c, data[idx * cs:(idx + 1) * cs])

    # --- чтение записей ---

    def entries(self):
        """Все живые записи (включая '.', '..', метку тома)."""
        return D.parse_directory(self._read_all())

    def list_visible(self):
        """Записи без '.', '..' и метки тома — для listdir."""
        out = []
        for e in self.entries():
            if e.name in (".", ".."):
                continue
            if e.is_volume_label:
                continue
            out.append(e)
        return out

    def find(self, name: str):
        """Найти запись по имени (регистронезависимо). Метку тома пропускаем."""
        up = name.upper()
        for e in self.entries():
            if e.is_volume_label:
                continue
            if e.name.upper() == up:
                return e
        return None

    # --- добавление ---

    def _existing_short_names(self) -> set:
        return {e.short11 for e in self.entries()}

    def add(self, name: str, attr: int, first_cluster: int, size: int,
            date_word=None, time_word=None, **stamp):
        """Добавить запись. Возвращает 11-байтовое короткое имя. date_word/time_word —
        создание; stamp — crt_tenth/wrt_date/wrt_time/acc_date (см. dirent)."""
        if self.find(name) is not None:
            raise FileExistsError("already exists: %r" % name)

        short = D.is_valid_83(name)
        if short is not None:
            lfn_entries = []
            short11 = short
        else:
            short11 = D.make_short_name(name, self._existing_short_names())
            csum = D.lfn_checksum(short11)
            lfn_entries = D.encode_lfn_entries(name, csum)

        short_entry = D.encode_short_entry(short11, attr, first_cluster, size,
                                           date_word, time_word, **stamp)
        slots = list(lfn_entries) + [short_entry]
        self._place_slots(slots)
        return short11

    def _place_slots(self, slots: list) -> None:
        """Найти свободный прогон нужной длины (или дорастить) и записать слоты."""
        count = len(slots)
        data = self._read_all()
        n_slots = len(data) // C.DIR_ENTRY_SIZE

        # ищем прогон из count свободных слотов (0x00 или 0xE5)
        run_start = None
        run_len = 0
        found_at = None
        for i in range(n_slots):
            b = data[i * C.DIR_ENTRY_SIZE]
            free = (b == D.DIR_FREE or b == D.DIR_DELETED)
            if free:
                if run_start is None:
                    run_start = i
                run_len += 1
                if run_len >= count:
                    found_at = run_start
                    break
            else:
                run_start = None
                run_len = 0

        blob = b"".join(slots)
        if found_at is not None:
            off = found_at * C.DIR_ENTRY_SIZE
            data[off:off + len(blob)] = blob
            self._write_all(data)
        else:
            # места нет — дописываем в конец (перед этим убираем финальный 0x00-хвост
            # не нужно: _write_all допишет кластер). Просто добавляем в конец данных,
            # сохранив терминатор после.
            # находим позицию первого DIR_FREE (конца) или конец буфера
            end = len(data)
            for i in range(n_slots):
                if data[i * C.DIR_ENTRY_SIZE] == D.DIR_FREE:
                    end = i * C.DIR_ENTRY_SIZE
                    break
            new = bytearray(data[:end])
            new += blob
            new += b"\x00" * C.DIR_ENTRY_SIZE  # терминатор
            self._write_all(new)

    # --- удаление ---

    def remove(self, entry) -> None:
        """Пометить слоты записи (LFN + короткая) как удалённые (0xE5)."""
        data = self._read_all()
        for k in range(entry.slot_count):
            off = (entry.slot_index + k) * C.DIR_ENTRY_SIZE
            if off < len(data):
                data[off] = D.DIR_DELETED
        self._write_all(data)

    def is_empty(self) -> bool:
        """Директория пуста (только '.' и '..')?"""
        return len(self.list_visible()) == 0
