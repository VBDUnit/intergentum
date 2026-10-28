# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.base — общий контракт читателей форматов.

Три примитива, остальное — обёртки над ними:
  1. iter_entries(recursive=) — перечислить члены (плоский список; «папка» —
     префикс с '/'; recursive — представление, а не обход дерева);
  2. open_member(name) → MemberStream — ленивый поток члена;
  3. MemberStream.chunks(size) — генератор кусков (одноразовый).
read(name) = open_member + склейка; extract* = open_member + запись на диск под
политикой безопасности.

Защита:
  * разбор структуры — единица плюс упорство на запись;
  * выданные байты — серотонин (работа): потоковая выдача не держит член
    целиком; read() держит — и платит кортизолом за каждый кусок до склейки;
  * заявленный размер (size_hint) не принимается на веру — только повод бояться.

open_member — контекстный менеджер: поток надо закрывать.
"""

from dataclasses import dataclass

from ..exceptions import MemberNotFound
from ..safety import MemberKind
from .extract import extract_member, extract_all


@dataclass(frozen=True)
class Entry:
    """Описание одного члена архива. Всё, что видно ДО распаковки данных.

    size_hint — ЗАЯВЛЕННЫЙ в заголовке размер. Не факт, не доверять: служит
    только поводом бояться (авансовый заряд), не индульгенцией. То же касается
    packed_size и crc32: это сведения из заголовка, а не проверенные факты.

    packed_size — упакованный размер члена, байт; None, если формат его не знает
    (член внутри сжатого потока tar.gz или внутри solid-группы 7z).
    method — метод сжатия строкой: "store", "deflate", "deflate64", "bzip2",
    "lzma", "lzma2", "ppmd", "xz", "zstd", "gzip", "rar3", "rar5", "rar7"; у 7z
    цепочка кодеров через «+» ("bcj+lzma2"); у члена solid-группы и у члена
    внутри сжатого потока — метод группы или потока. None — у каталогов и
    ссылок без данных.
    crc32 — CRC-32 содержимого из заголовка; None, если заголовок его не несёт
    или несёт не CRC содержимого (RAR5 с ключом подмешивания, ZIP AE-2).
    encrypted — данные члена зашифрованы.
    """
    name: str                       # имя-путь внутри архива (сырое, POSIX-слеши)
    size_hint: int                  # заявленный распакованный размер, байт
    is_dir: bool = False
    kind: str = MemberKind.FILE     # file/dir/symlink/...
    mtime: int = 0                  # unix-время модификации, если есть (иначе 0)
    link_target: str = None         # цель symlink/hardlink/junction (если kind — ссылка)
    link_suspicious: bool = False   # цель ведёт за пределы архива (симптом атаки)
    packed_size: int = None         # упакованный размер, байт (None — неизвестен)
    method: str = None              # метод сжатия строкой
    crc32: int = None               # CRC-32 содержимого из заголовка
    encrypted: bool = False         # данные зашифрованы


class MemberStream:
    """Ленивый файло-подобный поток одного члена. Байты не распакованы, пока не
    тянешь (pull-модель, backpressure бесплатно). Обязателен `with`.

    Конкретный формат наследует и реализует _read_chunk(); базовый класс даёт
    chunks(), read(), протокол контекста.
    """

    def __init__(self, entry, creature):
        self._entry = entry
        self._creature = creature
        self._closed = False
        self._opened = False

    # ---- переопределяет формат ----
    def _read_chunk(self, size):
        """Вернуть до size следующих РАСПАКОВАННЫХ байт члена, b'' на конце.
        Реализация формата заряжает организм за произведённые байты."""
        raise NotImplementedError

    def _close(self):
        """Освободить ресурсы формата (закрыть под-поток, отпустить кортизол)."""
        pass

    # ---- общий интерфейс ----
    @property
    def entry(self):
        return self._entry

    def chunks(self, size=1 << 20):
        """Генератор кусков по size байт (последний < size). ОДНОРАЗОВЫЙ (питон-
        генератор = IEnumerator: второй проход даст пусто). Дефолт 1 МиБ."""
        if size <= 0:
            raise ValueError("chunk size must be positive")
        self._ensure_open()
        while True:
            chunk = self._read_chunk(size)
            if not chunk:
                break
            yield chunk

    def read(self):
        """Склеить весь член в bytes. Член держится в памяти целиком, поэтому
        каждый кусок поднимает кортизол до того, как прирастит буфер, а итоговая
        копия — ещё раз до копирования. Кортизол отпускается на выходе: дальше
        байты принадлежат вызывающему."""
        self._ensure_open()
        cr = self._creature
        out = bytearray()
        held = 0
        try:
            for chunk in self.chunks():
                cr.charge(len(chunk), "member-read")
                held += len(chunk)
                out += chunk
            cr.charge(len(out), "member-read-copy")
            held += len(out)
            return bytes(out)
        finally:
            cr.release(held)

    def _ensure_open(self):
        if self._closed:
            raise ValueError("member stream is closed")
        self._opened = True

    def close(self):
        if not self._closed:
            self._closed = True
            self._close()

    def __enter__(self):
        self._opened = True
        return self

    def __exit__(self, *exc):
        self.close()
        return False


# имена внешнего сжатия (как их называет детектор) → суффикс формата и метод
_WRAPPER_SUFFIX = {"gzip": ".gz", "bzip2": ".bz2", "xz": ".xz"}


class Archive:
    """Базовый ридер архива. Держит организм процесса и источник VolumeStream.
    Конкретный формат реализует _scan_entries() и open_member().

    Сведения об архиве целиком — свойства, без распаковки данных:
      format            — "zip", "7z", "rar3", "rar5", "tar", "tar.gz", "cpio",
                          "ar", "gz", "bz2", "xz"…;
      is_solid          — члены упакованы общим потоком (распаковка одного
                          требует распаковки предыдущих); None — неизвестно без
                          пароля (заголовки зашифрованы);
      headers_encrypted — заголовки зашифрованы: без пароля не видно даже имён.
    """

    _FORMAT = None

    def __init__(self, stream, creature, password=None):
        self._stream = stream       # VolumeStream
        self._creature = creature   # организм процесса
        self._password = password   # пароль для шифрованных членов
        self._entries = None        # ленивый кэш разобранных членов
        self._index = None          # имя → член (первое вхождение), строится лениво
        self._closed = False
        # вложенное открытие (open_nested): байты архива живут под кортизолом
        # родителя, а сам архив стоит на уровень глубже — до закрытия
        self._nest_hold = None
        # внешнее сжатие контейнера (tar.gz и т.п.): имя кодека или None
        self._wrapper = None

    # ---- сведения об архиве целиком ----
    @property
    def format(self):
        """Имя формата; у контейнера во внешнем сжатии — с суффиксом (tar.gz)."""
        if self._wrapper is None:
            return self._FORMAT
        return self._FORMAT + _WRAPPER_SUFFIX.get(self._wrapper, "." + self._wrapper)

    @property
    def is_solid(self):
        """Члены упакованы общим потоком. Контейнер во внешнем сжатии solid:
        чтобы дойти до члена, поток разжимается с начала."""
        return self._wrapper is not None

    @property
    def headers_encrypted(self):
        """Заголовки зашифрованы (без пароля не видно имён членов)."""
        return False

    def _member_method(self):
        """Метод члена контейнера без своего сжатия: store или кодек потока."""
        return "store" if self._wrapper is None else self._wrapper

    def _member_packed(self, size):
        """Упакованный размер члена контейнера без своего сжатия."""
        return size if self._wrapper is None else None

    # ---- переопределяет формат ----
    def _scan_entries(self):
        """Разобрать структуру и вернуть список Entry. Заряжает организм на запись
        (единица плюс упорство). Вызывается один раз, лениво."""
        raise NotImplementedError

    def open_member(self, name):
        """Вернуть MemberStream для члена name. Заряжает организм за сам факт
        открытия. Формат реализует."""
        raise NotImplementedError

    # ---- общий интерфейс (три примитива + обёртки) ----
    def iter_entries(self, recursive=True):
        """Перечислить члены. recursive=False сворачивает вложенные пути в записи
        верхнего уровня-каталоги (представление, не обход дерева)."""
        entries = self._get_entries()
        self._creature.stress(1, "iter-entries")
        self._creature.stress(len(entries) >> 4, "iter-entries")
        if recursive:
            for e in entries:
                yield e
        else:
            yield from self._collapse_top_level(entries)

    def namelist(self):
        """Список имён. Каждый вызов — операция: единица и вес списка."""
        entries = self._get_entries()
        self._creature.stress(1, "namelist")
        self._creature.stress(len(entries) >> 4, "namelist")
        return [e.name for e in entries]

    def read(self, name):
        """Прочитать член целиком в bytes (обёртка над open_member)."""
        with self.open_member(name) as m:
            return m.read()

    def extract(self, name, dest, policy=None):
        """Извлечь один член name в каталог dest под safety-политикой.
        Возвращает путь записанного файла/каталога."""
        return extract_member(self, name, dest, policy)

    def extractall(self, dest, policy=None):
        """Извлечь все члены в dest под safety-политикой. Возвращает
        ExtractReport(extracted, skipped, broken, unsafe) — молча ничего не
        глотаем ни в одном режиме on_corrupt."""
        return extract_all(self, dest, policy)

    def _get_entries(self):
        if self._entries is None:
            self._entries = self._scan_entries()
        return self._entries

    def _find_entry(self, name):
        if self._index is None:
            entries = self._get_entries()
            self._creature.stress(1 + (len(entries) >> 4), "member-index")
            index = {}
            for e in entries:
                index.setdefault(e.name, e)
            self._index = index
        e = self._index.get(name)
        if e is None:
            raise MemberNotFound(name)
        return e

    @staticmethod
    def _collapse_top_level(entries):
        """Свернуть плоский список в записи верхнего уровня (для recursive=False)."""
        seen = set()
        for e in entries:
            top = e.name.split("/", 1)[0]
            if top in seen:
                continue
            seen.add(top)
            if "/" in e.name:
                # это каталог-префикс верхнего уровня
                yield Entry(name=top + "/", size_hint=0, is_dir=True,
                            kind=MemberKind.DIR)
            else:
                yield e

    @property
    def creature(self):
        return self._creature

    def close(self):
        if not self._closed:
            self._closed = True
            try:
                self._stream.close()
            except OSError:
                pass
            if self._nest_hold is not None:
                self._creature.release(self._nest_hold)
                self._creature.ascend()
                self._nest_hold = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False
