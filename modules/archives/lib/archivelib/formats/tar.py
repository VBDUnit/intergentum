# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.tar — чтение tar (ustar, PAX, GNU).

tar — череда 512-байтных блоков: заголовок члена, затем данные, выровненные
вверх до 512. Конец — два нулевых блока. Длинные имена — GNU 'L' и PAX 'x'/'g'.

Защита:
  * разбор каждого заголовка — единица плюс упорство: 10 млн фиктивных членов
    выжгут серотонин до материализации списка;
  * чтение данных члена — серотонин по объёму выданного;
  * заявленный размер — повод бояться, но читается ровно столько, сколько есть
    в потоке: враньё в size не покупает терпимости.
"""

from .base import Archive, MemberStream, Entry
from ..safety import MemberKind, link_target_escapes
from ..exceptions import CorruptArchive, MemberNotFound
from ..veg import KIB_SHIFT

_BLOCK = 512
_NUL = b"\x00"


# типы записей tar (typeflag)
_TYPE_MAP = {
    b"0": MemberKind.FILE, b"\x00": MemberKind.FILE,
    b"5": MemberKind.DIR,
    b"1": MemberKind.HARDLINK,
    b"2": MemberKind.SYMLINK,
    b"3": MemberKind.DEVICE, b"4": MemberKind.DEVICE,   # char/block
    b"6": MemberKind.FIFO,
}
# 'L'/'K' — GNU long name/link; 'x'/'g' — pax extended header (обрабатываем особо)


def _round_up(n, block=_BLOCK):
    return (n + block - 1) // block * block


def _parse_octal(field, creature, what):
    """tar-числа — восьмеричные ASCII с нулём/пробелом на конце. Поле
    фиксированной ширины (не длиннее 12 байт) само ограничивает число, поэтому
    разбор стоит единицу; длинные значения приходят через PAX и платят там."""
    creature.stress(1, "tar-octal:" + what)
    s = field.split(_NUL, 1)[0].strip()
    if not s:
        return 0
    try:
        return int(s, 8)
    except ValueError:
        # GNU base-256 расширение: старший бит первого байта = 1
        if field and field[0] & 0x80:
            val = 0
            for b in field:
                val = (val << 8) | (b & 0xFF if val or b != 0x80 else 0)
            return val
        raise CorruptArchive("tar: non-numeric header field {0!r}".format(what))


class _TarMemberStream(MemberStream):
    """Поток данных одного tar-члена. Данные лежат подряд в исходном потоке от
    известного смещения; читаем порциями, заряжая серотонин за объём."""

    def __init__(self, entry, creature, stream, data_offset, data_size):
        super().__init__(entry, creature)
        self._stream = stream
        self._pos = 0
        self._offset = data_offset
        self._size = data_size

    def _read_chunk(self, size):
        remaining = self._size - self._pos
        if remaining <= 0:
            return b""
        want = min(size, remaining)
        # произведённые на выход байты — работа: единица за кусок (частота) и
        # единица за КиБ (объём); упорство копится в организме через stress().
        self._creature.stress(1, "tar-read-chunk")
        self._creature.stress(want >> KIB_SHIFT, "tar-read-bytes")
        self._stream.seek(self._offset + self._pos)
        data = self._stream.read(want)
        if len(data) < want:
            raise CorruptArchive(
                "tar: stream truncated in member {0!r} (expected {1}, got {2})".format(
                    self._entry.name, want, len(data)))
        self._pos += len(data)
        return data


class TarArchive(Archive):
    """Ридер tar. Один последовательный проход строит список членов с их
    смещениями; open_member отдаёт ленивый поток от смещения."""

    _FORMAT = "tar"

    def _scan_entries(self):
        entries = []
        stream = self._stream
        stream.seek(0)
        pos = 0
        pending_longname = None       # GNU 'L': имя следующего члена
        pending_longlink = None       # GNU 'K': цель ссылки следующего члена
        pending_pax = {}              # pax 'x': переопределения для следующего члена
        empty_blocks = 0

        while True:
            stream.seek(pos)
            header = stream.read(_BLOCK)
            if len(header) < _BLOCK:
                if len(header) == 0:
                    break            # чистый конец потока
                raise CorruptArchive("tar: incomplete header block")

            # разбор заголовка — процесс со страхом: пол-в-единицу + упорство
            self._creature.stress(1, "tar-header")

            if header == _NUL * _BLOCK:
                empty_blocks += 1
                pos += _BLOCK
                if empty_blocks >= 2:
                    break            # два нулевых блока = конец архива
                continue
            empty_blocks = 0

            name = self._decode_str(header[0:100])
            mode_size = self._parse_size(header)
            typeflag = header[156:157]
            prefix = self._decode_str(header[345:500])

            data_offset = pos + _BLOCK

            # --- служебные псевдо-члены: GNU long name, pax headers ---
            if typeflag == b"L":                      # GNU long name
                raw = self._read_raw(data_offset, mode_size)
                pending_longname = raw.split(_NUL, 1)[0].decode(
                    "utf-8", "surrogateescape")
                pos = data_offset + _round_up(mode_size)
                continue
            if typeflag == b"K":                      # GNU long link target
                raw = self._read_raw(data_offset, mode_size)
                pending_longlink = raw.split(_NUL, 1)[0].decode(
                    "utf-8", "surrogateescape")
                pos = data_offset + _round_up(mode_size)
                continue
            if typeflag in (b"x", b"g"):              # pax extended header
                raw = self._read_raw(data_offset, mode_size)
                pending_pax = self._parse_pax(raw)
                pos = data_offset + _round_up(mode_size)
                continue

            # --- обычный член ---
            full_name = name
            if prefix:
                full_name = prefix + "/" + name
            if pending_longname is not None:
                full_name = pending_longname
                pending_longname = None
            if "path" in pending_pax:
                full_name = pending_pax["path"]
            size = mode_size
            if "size" in pending_pax:
                size = int(pending_pax["size"])
            link = self._decode_str(header[157:257])
            if pending_longlink is not None:
                link = pending_longlink
                pending_longlink = None
            if "linkpath" in pending_pax:
                link = pending_pax["linkpath"]
            pending_pax = {}

            kind = _TYPE_MAP.get(typeflag, MemberKind.FILE)
            is_dir = (kind == MemberKind.DIR) or full_name.endswith("/")
            mtime = self._parse_mtime(header)
            if kind in (MemberKind.SYMLINK, MemberKind.HARDLINK):
                # ссылки не создаются, но цель видна до распаковки
                link_target = link
                suspicious = link_target_escapes(link, full_name)
            else:
                link_target = None
                suspicious = False
            has_data = kind == MemberKind.FILE and not is_dir
            entry = Entry(name=full_name.rstrip("/") if is_dir else full_name,
                          size_hint=size, is_dir=is_dir, kind=kind, mtime=mtime,
                          link_target=link_target, link_suspicious=suspicious,
                          packed_size=self._member_packed(size if has_data else 0),
                          method=self._member_method() if has_data else None)
            entries.append((entry, data_offset, size))

            pos = data_offset + _round_up(size)

        # сохраним карту смещений для open_member
        self._offsets = {e.name: (off, sz) for (e, off, sz) in entries}
        return [e for (e, off, sz) in entries]

    def open_member(self, name):
        self._get_entries()
        if name not in self._offsets:
            raise MemberNotFound(name)
        entry = self._find_entry(name)
        if entry.is_dir:
            raise CorruptArchive("cannot open a directory as a stream: {0!r}".format(name))
        # факт открытия члена стоит организму
        self._creature.stress(1, "tar-open-member")
        off, sz = self._offsets[name]
        return _TarMemberStream(entry, self._creature, self._stream, off, sz)

    # ---- вспомогательные ----
    def _read_raw(self, offset, size):
        # служебный блок (GNU longname, pax) объявляет свой размер сам —
        # платим и поднимаем кортизол ДО материализации.
        self._creature.stress_field(size, "tar-raw-block")
        self._creature.charge(size, "tar-raw-buf")
        self._stream.seek(offset)
        data = self._stream.read(size)
        self._creature.release(size)
        if len(data) < size:
            raise CorruptArchive("tar: truncated extended header block")
        return data

    def _parse_size(self, header):
        return _parse_octal(header[124:136], self._creature, "size")

    def _parse_mtime(self, header):
        try:
            return _parse_octal(header[136:148], self._creature, "mtime")
        except CorruptArchive:
            return 0

    @staticmethod
    def _decode_str(field):
        return field.split(_NUL, 1)[0].decode("utf-8", "surrogateescape")

    def _parse_pax(self, raw):
        """pax расширенный заголовок: строки '<len> key=value\\n'. Заряжаем за
        длину, чтобы гигантский pax не разорил разбор."""
        result = {}
        i = 0
        data = raw.split(_NUL, 1)[0]
        while i < len(data):
            j = data.find(b" ", i)
            if j < 0:
                break
            self._creature.stress(1, "tar-pax-record")
            # парс длинного числа сам квадратичен — платим за ДЛИНУ текста
            # ДО int(). int() неделим, поэтому снаружи него стена по дешёвой
            # прикидке: число с большим числом цифр, чем у длины остатка
            # данных, заведомо не длина записи.
            self._creature.stress_field(j - i, "tar-pax-len")
            if j - i > len(str(len(data) - i)) or not data[i:j].isdigit():
                raise CorruptArchive("tar: invalid PAX record length")
            length = int(data[i:j])
            # запись обязана покрыть свой префикс «длина пробел» и не выйти за
            # данные; иначе i не продвинется или уйдёт за край
            if length <= j - i + 1 or i + length > len(data):
                raise CorruptArchive("tar: invalid PAX record length")
            record = data[i:i + length]
            self._creature.stress_field(len(record), "tar-pax-value")
            eq = record.find(b"=")
            if eq > 0:
                key = record[j - i + 1:eq].decode("utf-8", "surrogateescape")
                val = record[eq + 1:].rstrip(b"\n").decode("utf-8", "surrogateescape")
                result[key] = val
            i += length
        return result
