# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
FileSystem — публичный файловый API поверх Fat32 + Directory.

Пути в стиле '/a/b/c' (или '\\'), регистронезависимые (как FAT). '.' и '..'
разрешаются на уровне разбора пути (в '..' на диске не лазаем). Синхронизацию
берёт на себя VirtualDisk (RW-лок); здесь чистая логика ФС.

Операции: mkdir, makedirs, listdir, isdir, exists, stat, write_file, read_file,
remove, rmdir, rename.
"""

import math

from . import dirent as D
from . import fatconst as C
from .fat32 import Fat32
from .directory import Directory
from .errors import FSCorruptionError

_DOT = b"." + b" " * 10
_DOTDOT = b".." + b" " * 9


def _host_clock():
    from .host import get_host
    return get_host().now_unix()


class FileSystem:
    def __init__(self, fat: Fat32, clock=None):
        self.fat = fat
        # источник времени для меток файлов (unix-секунды UTC); по умолчанию — дверь
        self._clock = clock if clock is not None else _host_clock

    # ------------------------------------------------------------------
    #  Метки времени
    # ------------------------------------------------------------------

    def _now_stamp(self, created=None) -> dict:
        """Метки для новой/переписанной записи: изменение и доступ = сейчас; создание
        = сейчас или унаследованное от прежней записи (перезапись файла сохраняет
        время создания, как в Windows)."""
        d, t, tenth = D.fat_stamp_from_unix(self._clock())
        stamp = {"date_word": d, "time_word": t, "crt_tenth": tenth,
                 "wrt_date": d, "wrt_time": t, "acc_date": d}
        if created is not None:
            stamp["date_word"] = created.date_word
            stamp["time_word"] = created.time_word
            stamp["crt_tenth"] = created.crt_tenth
        return stamp

    # ------------------------------------------------------------------
    #  Разбор путей
    # ------------------------------------------------------------------

    @staticmethod
    def _components(path: str):
        parts = [p for p in path.replace("\\", "/").split("/") if p not in ("", ".")]
        resolved = []
        for p in parts:
            if p == "..":
                if resolved:
                    resolved.pop()
            else:
                resolved.append(p)
        return resolved

    def _root_dir(self) -> Directory:
        return Directory(self.fat, self.fat.geom.root_cluster)

    def _dir_from_entry(self, entry) -> Directory:
        c = entry.first_cluster
        if c < 2:
            c = self.fat.geom.root_cluster
        return Directory(self.fat, c)

    def _resolve_to_dir(self, comps) -> Directory:
        d = self._root_dir()
        for p in comps:
            e = d.find(p)
            if e is None:
                raise FileNotFoundError("no such path component: %r" % p)
            if not e.is_dir:
                raise NotADirectoryError("not a directory: %r" % p)
            d = self._dir_from_entry(e)
        return d

    def _resolve_parent(self, path):
        """(parent_dir, name). Для корня name=None."""
        comps = self._components(path)
        if not comps:
            return self._root_dir(), None
        parent = self._resolve_to_dir(comps[:-1])
        return parent, comps[-1]

    def _resolve_entry(self, path):
        parent, name = self._resolve_parent(path)
        if name is None:
            return None  # корень
        return parent.find(name)

    # ------------------------------------------------------------------
    #  Данные файла: чтение/запись по цепочке
    # ------------------------------------------------------------------

    def _live_budget(self, budget=None):
        """Само-вооружение (§20): вернуть переданный бюджет либо создать свежий
        лёгкий, откалиброванный под ёмкость диска. Горячий путь НИКОГДА не голый."""
        if budget is not None:
            return budget
        from .vegetative import Budget, live_limits
        g = self.fat.geom
        return Budget(live_limits(g.count_of_clusters * g.cluster_size))

    def _read_chain_data(self, start: int, size: int, budget=None) -> bytes:
        # §20/§26: слой вооружается САМ, не полагаясь на монтажную validate_tree.
        # §16: кортизол ПЕРЕД ростом буфера. §25: size — только обрезка вывода, а НЕ
        # тормоз цикла (заявленный размер не покупает терпимости); тормоз — бюджет
        # и структурный инвариант follow_chain.
        if start < 2 or size == 0:
            return b""
        budget = self._live_budget(budget)
        cs = self.fat.geom.cluster_size
        out = bytearray()
        charged = 0
        try:
            for c in self.fat.follow_chain(start):
                budget.stress(1)                 # серотонин за виток (само-вооружение)
                budget.charge(cs)                # кортизол ДО прироста живой памяти
                charged += cs
                out += self.fat.read_cluster(c)
                if len(out) >= size:
                    break
            return bytes(out[:size])
        finally:
            budget.release(charged)              # пик снят, результат отдан наружу

    def _write_chain_data(self, start: int, data: bytes, budget=None) -> None:
        # §20: не материализуем всю цепочку заранее — идём с серотонином за виток и
        # обрываемся, как только цепочка длиннее нужного (подозрительно).
        budget = self._live_budget(budget)
        cs = self.fat.geom.cluster_size
        need = max(1, math.ceil(len(data) / cs))
        clusters = []
        for c in self.fat.follow_chain(start):
            budget.stress(1)
            clusters.append(c)
            if len(clusters) > need:
                break
        if len(clusters) != need:
            raise FSCorruptionError("cluster chain length %d does not match the "
                                    "required %d" % (len(clusters), need))
        for idx, c in enumerate(clusters):
            # цепочка только что выделена под локом метаданных (поколение уже поднято)
            self.fat.write_cluster(c, data[idx * cs:(idx + 1) * cs], note_gen=False)

    def _free_entry_chain(self, entry) -> None:
        if entry.first_cluster >= 2:
            self.fat.free_chain(entry.first_cluster)

    # ------------------------------------------------------------------
    #  Директории
    # ------------------------------------------------------------------

    def isdir(self, path: str) -> bool:
        if not self._components(path):
            return True  # корень
        e = self._resolve_entry(path)
        return e is not None and e.is_dir

    def exists(self, path: str) -> bool:
        if not self._components(path):
            return True
        return self._resolve_entry(path) is not None

    def listdir(self, path: str = "/"):
        d = self._resolve_to_dir(self._components(path))
        return [e.name for e in d.list_visible()]

    def mkdir(self, path: str):
        parent, name = self._resolve_parent(path)
        if name is None:
            raise FileExistsError("the root directory already exists")
        if parent.find(name) is not None:
            raise FileExistsError("already exists: %r" % name)

        newc = self.fat.alloc_cluster()
        self.fat.zero_cluster(newc)

        # '.' -> сам новый кластер; '..' -> родитель (0, если родитель — корень)
        parent_ref = 0 if parent.start == self.fat.geom.root_cluster else parent.start
        stamp = self._now_stamp()
        dot = D.encode_short_entry(_DOT, C.ATTR_DIRECTORY, newc, 0, **stamp)
        dotdot = D.encode_short_entry(_DOTDOT, C.ATTR_DIRECTORY, parent_ref, 0, **stamp)
        cs = self.fat.geom.cluster_size
        block = bytearray(cs)
        block[0:32] = dot
        block[32:64] = dotdot
        self.fat.write_cluster(newc, block)

        parent.add(name, C.ATTR_DIRECTORY, newc, 0, **stamp)

    def makedirs(self, path: str):
        comps = self._components(path)
        cur = ""
        for p in comps:
            cur = cur + "/" + p
            if not self.exists(cur):
                self.mkdir(cur)

    def rmdir(self, path: str):
        parent, name = self._resolve_parent(path)
        if name is None:
            raise OSError("cannot remove the root directory")
        e = parent.find(name)
        if e is None:
            raise FileNotFoundError(path)
        if not e.is_dir:
            raise NotADirectoryError(path)
        d = self._dir_from_entry(e)
        if not d.is_empty():
            raise OSError("directory is not empty: %r" % path)
        self._free_entry_chain(e)
        parent.remove(e)

    # ------------------------------------------------------------------
    #  Файлы
    # ------------------------------------------------------------------

    def write_file(self, path: str, data: bytes, budget=None):
        parent, name = self._resolve_parent(path)
        if name is None:
            raise IsADirectoryError("path points to the root directory")
        existing = parent.find(name)
        if existing is not None:
            if existing.is_dir:
                raise IsADirectoryError(path)
            self._free_entry_chain(existing)
            parent.remove(existing)

        if len(data) == 0:
            first = 0
        else:
            cs = self.fat.geom.cluster_size
            n = math.ceil(len(data) / cs)
            first = self.fat.alloc_chain(n)
            self._write_chain_data(first, data, budget)

        parent.add(name, C.ATTR_ARCHIVE, first, len(data), **self._now_stamp(existing))

    def read_file(self, path: str, budget=None) -> bytes:
        e = self._resolve_entry(path)
        if e is None:
            raise FileNotFoundError(path)
        if e.is_dir:
            raise IsADirectoryError(path)
        return self._read_chain_data(e.first_cluster, e.size, budget)

    def remove(self, path: str):
        parent, name = self._resolve_parent(path)
        if name is None:
            raise IsADirectoryError("path points to the root directory")
        e = parent.find(name)
        if e is None:
            raise FileNotFoundError(path)
        if e.is_dir:
            raise IsADirectoryError(path)
        self._free_entry_chain(e)
        parent.remove(e)

    # ------------------------------------------------------------------
    #  Метаданные, переименование
    # ------------------------------------------------------------------

    def stat(self, path: str) -> dict:
        comps = self._components(path)
        if not comps:
            return {"name": "", "is_dir": True, "size": 0,
                    "first_cluster": self.fat.geom.root_cluster,
                    "mtime": None, "ctime": None, "atime": None}
        e = self._resolve_entry(path)
        if e is None:
            raise FileNotFoundError(path)
        # времена — unix-секунды UTC (float) или None, если в записи даты нет.
        # Разрешение FAT: mtime — 2 с, ctime — 10 мс, atime — день.
        return {
            "name": e.name,
            "is_dir": e.is_dir,
            "size": e.size,
            "first_cluster": e.first_cluster,
            "mtime": D.unix_from_fat(e.wrt_date, e.wrt_time),
            "ctime": D.unix_from_fat(e.date_word, e.time_word, e.crt_tenth),
            "atime": D.unix_from_fat(e.acc_date, 0),
        }

    def rename(self, src: str, dst: str):
        """Переместить/переименовать. Данные не копируются — переносится ссылка на
        первый кластер. Для директорий при смене родителя чинится '..'."""
        sp, sname = self._resolve_parent(src)
        if sname is None:
            raise OSError("cannot rename the root directory")
        se = sp.find(sname)
        if se is None:
            raise FileNotFoundError(src)

        dp, dname = self._resolve_parent(dst)
        if dname is None:
            raise OSError("invalid rename target: %r" % dst)
        if dp.find(dname) is not None:
            raise FileExistsError(dst)

        dp.add(dname, se.attr, se.first_cluster, se.size, **se.stamp())
        sp.remove(se)

        if se.is_dir and dp.start != sp.start:
            child = self._dir_from_entry(se)
            data = child._read_all()
            new_ref = 0 if dp.start == self.fat.geom.root_cluster else dp.start
            dotdot = D.encode_short_entry(_DOTDOT, C.ATTR_DIRECTORY, new_ref, 0,
                                          **self._now_stamp())
            data[32:64] = dotdot
            child._write_all(data)

    # ------------------------------------------------------------------
    #  Фазовые методы для полосатых локов (Этап 8): метаданные vs данные
    # ------------------------------------------------------------------

    def norm(self, path: str) -> str:
        """Нормализованный путь (для ключа полосы): /a/b."""
        return "/" + "/".join(self._components(path))

    def resolve_read(self, path, budget=None):
        """Фаза метаданных чтения: вернуть (список кластеров, размер) файла.
        Снятие цепочки вооружается серотонином за виток (§20)."""
        e = self._resolve_entry(path)
        if e is None:
            raise FileNotFoundError(path)
        if e.is_dir:
            raise IsADirectoryError(path)
        if e.first_cluster < 2 or e.size == 0:
            return [], 0
        budget = self._live_budget(budget)
        clusters = []
        for c in self.fat.follow_chain(e.first_cluster):
            budget.stress(1)
            clusters.append(c)
        return clusters, e.size

    def read_clusters(self, clusters, size, budget=None):
        """Фаза данных чтения: прочитать заранее снятые кластеры (кортизол ДО роста)."""
        if not clusters or size == 0:
            return b""
        budget = self._live_budget(budget)
        cs = self.fat.geom.cluster_size
        out = bytearray()
        charged = 0
        try:
            for c in clusters:
                budget.stress(1)
                budget.charge(cs)
                charged += cs
                out += self.fat.read_cluster(c)
                if len(out) >= size:
                    break
            return bytes(out[:size])
        finally:
            budget.release(charged)

    def write_meta(self, path, data_len):
        """Фаза метаданных записи: освободить старую цепочку + выделить новую +
        обновить директорную запись. Возвращает первый кластер новой цепочки."""
        parent, name = self._resolve_parent(path)
        if name is None:
            raise IsADirectoryError("path points to the root directory")
        existing = parent.find(name)
        if existing is not None:
            if existing.is_dir:
                raise IsADirectoryError(path)
            self._free_entry_chain(existing)
            parent.remove(existing)
        if data_len == 0:
            first = 0
        else:
            n = math.ceil(data_len / self.fat.geom.cluster_size)
            first = self.fat.alloc_chain(n)
        parent.add(name, C.ATTR_ARCHIVE, first, data_len, **self._now_stamp(existing))
        return first

    def write_data(self, first, data, budget=None):
        """Фаза данных записи: залить данные в уже выделенную цепочку."""
        if first >= 2 and data:
            self._write_chain_data(first, data, budget)


class LockedFileSystem:
    """Обёртка над FileSystem (Фаза A): каждая операция — под RW-локом диска:
    чтение — под read (много читателей), запись — под write (эксклюзив).
    guard(fn) — обёртка VirtualDisk: мёртвый писатель -> проверка тома ->
    VolumeSuspect (см. VirtualDisk._guarded)."""

    def __init__(self, fs: FileSystem, read_lock, write_lock, guard):
        self._fs = fs
        self._rl = read_lock      # callable -> контекст-менеджер
        self._wl = write_lock
        self._guard = guard

    def _read(self, fn, *a):
        def op():
            with self._rl():
                return fn(*a)
        return self._guard(op)

    def _write(self, fn, *a):
        def op():
            with self._wl():
                return fn(*a)
        return self._guard(op)

    # --- чтение ---
    def read_file(self, path, budget=None):
        return self._read(self._fs.read_file, path, budget)

    def listdir(self, path="/"):
        return self._read(self._fs.listdir, path)

    def exists(self, path):
        return self._read(self._fs.exists, path)

    def isdir(self, path):
        return self._read(self._fs.isdir, path)

    def stat(self, path):
        return self._read(self._fs.stat, path)

    # --- запись ---
    def write_file(self, path, data, budget=None):
        return self._write(self._fs.write_file, path, data, budget)

    def mkdir(self, path):
        return self._write(self._fs.mkdir, path)

    def makedirs(self, path):
        return self._write(self._fs.makedirs, path)

    def rmdir(self, path):
        return self._write(self._fs.rmdir, path)

    def remove(self, path):
        return self._write(self._fs.remove, path)

    def rename(self, src, dst):
        return self._write(self._fs.rename, src, dst)


# =====================================================================
#  Враждебный парсер: обход дерева под вегетативным бюджетом (§13)
# =====================================================================

def validate_tree(fat, budget) -> int:
    """Обойти дерево директорий под бюджетом (несущая поверхность §13). Кольца/
    самоссылки/бездны выжигают серотонин (экспонента вложенности); порча кластера
    -> IntegrityError/MacError; битая цепочка -> FSCorruptionError. Возвращает число
    пройденных записей. Явного visited-set НЕТ — защита эмерджентна."""
    return _walk_dir(fat, fat.geom.root_cluster, budget)


def _walk_dir(fat, cluster: int, budget) -> int:
    from .directory import Directory
    count = 0
    d = Directory(fat, cluster)
    for e in d.entries():
        budget.stress(1)                    # каждая запись — структурный шаг
        count += 1
        if e.name in (".", ".."):
            continue
        if e.is_volume_label:
            continue
        if e.is_dir:
            child = e.first_cluster if e.first_cluster >= 2 else fat.geom.root_cluster
            budget.descend()                # глубже -> дороже (экспонента выше floor)
            count += _walk_dir(fat, child, budget)
            budget.ascend()
        elif e.first_cluster >= 2:
            n = 0
            for _c in fat.follow_chain(e.first_cluster):
                budget.stress(1)            # шаг по цепочке файла
                count += 1
                n += 1
            # §25 (верь худшему заявленному): size не может превышать ёмкость цепочки.
            # Нечестно раздутый size — признак порчи/подделки записи.
            cap = n * fat.geom.cluster_size
            if e.size > cap:
                raise FSCorruptionError(
                    "entry %r lies: declared size=%d exceeds chain capacity %d"
                    % (e.name, e.size, cap))
        elif e.size > 0:
            # размер > 0, но цепочки нет (first_cluster < 2) — тоже ложь
            raise FSCorruptionError(
                "entry %r lies: size=%d with an empty chain" % (e.name, e.size))
    return count
