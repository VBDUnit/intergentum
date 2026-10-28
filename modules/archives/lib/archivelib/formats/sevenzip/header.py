# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.sevenzip.header — разбор заголовка 7z.

Заголовок — вложенные секции по идентификаторам свойств (primitives.PID):
  StreamsInfo = PackInfo (где лежат сжатые потоки) + UnpackInfo (папки — графы
  кодеров) + SubStreamsInfo (как папка делится на члены);
  FilesInfo = имена, пустые и «анти» файлы, времена, атрибуты.

Папка — граф кодеров со связями (выход одного — вход другого: LZMA→BCJ, четыре
входа BCJ2). Глубина графа заряжается через descend: длинная цепочка или петля
гибнет на экспоненте глубины. Поля заголовка оплачиваются в ByteReader; здесь —
единица на структурные единицы (папка, кодер, член).
"""

from .primitives import ByteReader, PID
from ...exceptions import CorruptArchive, UnsupportedFeature
from ..dostime import filetime_to_unix


class Coder:
    """Один кодер в folder: id метода + свойства + число входов/выходов."""
    __slots__ = ("method_id", "num_in", "num_out", "props")

    def __init__(self, method_id, num_in, num_out, props):
        self.method_id = method_id
        self.num_in = num_in
        self.num_out = num_out
        self.props = props


class Folder:
    """Граф кодеров (DAG). Хранит кодеры, bindpairs (связи вход↔выход), индексы
    packed-потоков, и размеры выходов кодеров."""
    __slots__ = ("coders", "bindpairs", "packed_indices", "unpack_sizes",
                 "num_unpack_substreams", "substream_sizes", "substream_crcs",
                 "crc")

    def __init__(self):
        self.coders = []
        self.bindpairs = []            # список (in_index, out_index)
        self.packed_indices = []
        self.unpack_sizes = []         # размер выхода каждого out-потока кодеров
        self.num_unpack_substreams = 1
        self.substream_sizes = []
        self.substream_crcs = []
        self.crc = None

    def total_out_streams(self):
        return sum(c.num_out for c in self.coders)

    def total_in_streams(self):
        return sum(c.num_in for c in self.coders)

    def main_unpack_size(self):
        """Итоговый размер распакованного folder = выход того out-потока, который
        не является входом ни одного bindpair (финальный выход графа)."""
        bound_outs = {out for (_in, out) in self.bindpairs}
        for i in range(len(self.unpack_sizes) - 1, -1, -1):
            if i not in bound_outs:
                return self.unpack_sizes[i]
        return self.unpack_sizes[-1] if self.unpack_sizes else 0


class StreamsInfo:
    __slots__ = ("pack_pos", "pack_sizes", "folders")

    def __init__(self):
        self.pack_pos = 0
        self.pack_sizes = []
        self.folders = []


class FileEntry:
    __slots__ = ("name", "has_stream", "is_empty_file", "is_dir", "size",
                 "crc", "attributes", "mtime")

    def __init__(self):
        self.name = ""
        self.has_stream = True
        self.is_empty_file = False
        self.is_dir = False
        self.size = 0
        self.crc = None
        self.attributes = 0
        self.mtime = 0


def parse_header(buf, creature):
    """Разобрать распакованный заголовок 7z. Возвращает (StreamsInfo|None,
    [FileEntry]). buf — байты заголовка (уже расшифрованного/распакованного)."""
    r = ByteReader(buf, creature)
    pid = r.read_byte()
    if pid != PID.HEADER:
        # ENCODED_HEADER обрабатывает вызывающий (это сжатый заголовок)
        raise CorruptArchive("7z: Header (0x01) expected, got {0:#x}".format(pid))

    streams = None
    files = []
    while True:
        pid = r.read_byte()
        if pid == PID.END:
            break
        if pid == PID.ARCHIVE_PROPERTIES:
            _skip_archive_properties(r)
        elif pid == PID.ADDITIONAL_STREAMS_INFO:
            # редко; разберём как streams info и проигнорируем
            _parse_streams_info(r, creature)
        elif pid == PID.MAIN_STREAMS_INFO:
            streams = _parse_streams_info(r, creature)
        elif pid == PID.FILES_INFO:
            files = _parse_files_info(r, creature)
        else:
            raise CorruptArchive("7z: unknown header section {0:#x}".format(pid))
    return streams, files


def _skip_archive_properties(r):
    while True:
        ptype = r.read_byte()
        if ptype == PID.END:
            break
        size = r.read_number()
        r.read_bytes(size)


def _parse_streams_info(r, creature):
    si = StreamsInfo()
    pid = r.read_byte()
    if pid == PID.PACK_INFO:
        _parse_pack_info(r, si, creature)
        pid = r.read_byte()
    if pid == PID.UNPACK_INFO:
        _parse_unpack_info(r, si, creature)
        pid = r.read_byte()
    if pid == PID.SUBSTREAMS_INFO:
        _parse_substreams_info(r, si, creature)
        pid = r.read_byte()
    if pid != PID.END:
        raise CorruptArchive("7z: StreamsInfo not terminated by END")
    # если SubStreamsInfo не было — каждый folder = один член
    for f in si.folders:
        if not f.substream_sizes:
            f.num_unpack_substreams = 1
            f.substream_sizes = [f.main_unpack_size()]
            f.substream_crcs = [f.crc]
    return si


def _parse_pack_info(r, si, creature):
    si.pack_pos = r.read_number()
    num_pack = r.read_number()
    creature.stress_field(num_pack, "7z-num-pack")
    pid = r.read_byte()
    if pid == PID.SIZE:
        si.pack_sizes = [r.read_number() for _ in range(num_pack)]
        pid = r.read_byte()
    if pid == PID.CRC:
        _read_digests(r, num_pack)
        pid = r.read_byte()
    if pid != PID.END:
        raise CorruptArchive("7z: PackInfo not terminated by END")


def _parse_unpack_info(r, si, creature):
    pid = r.read_byte()
    if pid != PID.FOLDER:
        raise CorruptArchive("7z: UnpackInfo without Folder")
    num_folders = r.read_number()
    creature.stress_field(num_folders, "7z-num-folders")
    external = r.read_byte()
    if external != 0:
        raise UnsupportedFeature("7z: external folder definitions are not supported")
    for _ in range(num_folders):
        creature.stress(1, "7z-folder")            # пол-в-единицу на folder
        si.folders.append(_parse_folder(r, creature))

    pid = r.read_byte()
    if pid != PID.CODERS_UNPACK_SIZE:
        raise CorruptArchive("7z: CodersUnpackSize missing")
    for folder in si.folders:
        n = folder.total_out_streams()
        folder.unpack_sizes = [r.read_number() for _ in range(n)]

    pid = r.read_byte()
    if pid == PID.CRC:
        defined, crcs = _read_digests(r, len(si.folders))
        for i, folder in enumerate(si.folders):
            if defined[i]:
                folder.crc = crcs[i]
        pid = r.read_byte()
    if pid != PID.END:
        raise CorruptArchive("7z: UnpackInfo not terminated by END")


def _parse_folder(r, creature):
    folder = Folder()
    num_coders = r.read_number()
    if num_coders == 0:
        raise CorruptArchive("7z: folder without coders")
    # не кап, а формула. Честный folder — 1-4 кодера (LZMA[+BCJ], BCJ2=4).
    # Тяжело-честное ~8. Квадрат превышения: до 8 даром, 100 кусается, 10^6 убивает.
    if num_coders > 8:
        over = num_coders - 8
        creature.stress(over * over, "7z-coders-excess")

    total_in = 0
    total_out = 0
    for _ in range(num_coders):
        # каждый кодер углубляет граф: descend/ascend вокруг цепочки
        creature.descend("7z-coder")
        flags = r.read_byte()
        id_size = flags & 0x0F
        is_complex = bool(flags & 0x10)
        has_attrs = bool(flags & 0x20)
        method_id = r.read_bytes(id_size)
        if is_complex:
            num_in = r.read_number()
            num_out = r.read_number()
        else:
            num_in = num_out = 1
        props = b""
        if has_attrs:
            prop_size = r.read_number()
            props = r.read_bytes(prop_size)
        folder.coders.append(Coder(method_id, num_in, num_out, props))
        total_in += num_in
        total_out += num_out

    num_bindpairs = total_out - 1
    for _ in range(num_bindpairs):
        in_index = r.read_number()
        out_index = r.read_number()
        folder.bindpairs.append((in_index, out_index))

    num_packed = total_in - num_bindpairs
    if num_packed == 1:
        # единственный packed-вход — найти вход, не участвующий в bindpairs
        bound_ins = {i for (i, _o) in folder.bindpairs}
        for i in range(total_in):
            if i not in bound_ins:
                folder.packed_indices.append(i)
                break
    else:
        folder.packed_indices = [r.read_number() for _ in range(num_packed)]

    # снять глубину, набранную кодерами графа
    for _ in range(num_coders):
        creature.ascend()
    return folder


def _parse_substreams_info(r, si, creature):
    pid = r.read_byte()
    num_unpack = []
    if pid == PID.NUM_UNPACK_STREAM:
        for folder in si.folders:
            folder.num_unpack_substreams = r.read_number()
            num_unpack.append(folder.num_unpack_substreams)
        pid = r.read_byte()
    else:
        for folder in si.folders:
            folder.num_unpack_substreams = 1
            num_unpack.append(1)

    # размеры подпотоков (SIZE): для каждого folder все, кроме последнего, явны;
    # последний = остаток main_unpack_size
    if pid == PID.SIZE:
        for folder in si.folders:
            n = folder.num_unpack_substreams
            if n == 0:
                folder.substream_sizes = []
                continue
            sizes = []
            total = 0
            for _ in range(n - 1):
                s = r.read_number()
                sizes.append(s)
                total += s
            sizes.append(folder.main_unpack_size() - total)
            folder.substream_sizes = sizes
        pid = r.read_byte()
    else:
        for folder in si.folders:
            folder.substream_sizes = [folder.main_unpack_size()]

    # CRC подпотоков
    num_digests = 0
    for folder in si.folders:
        if folder.num_unpack_substreams != 1 or folder.crc is None:
            num_digests += folder.num_unpack_substreams
    if pid == PID.CRC:
        defined, crcs = _read_digests(r, num_digests)
        _assign_substream_crcs(si, defined, crcs)
        pid = r.read_byte()
    if pid != PID.END:
        raise CorruptArchive("7z: SubStreamsInfo not terminated by END")


def _assign_substream_crcs(si, defined, crcs):
    di = 0
    for folder in si.folders:
        if folder.num_unpack_substreams == 1 and folder.crc is not None:
            folder.substream_crcs = [folder.crc]
        else:
            lst = []
            for _ in range(folder.num_unpack_substreams):
                lst.append(crcs[di] if defined[di] else None)
                di += 1
            folder.substream_crcs = lst


def _parse_files_info(r, creature):
    num_files = r.read_number()
    # num_files — REAL_UINT64 из заголовка (вход врага). Списки на
    # num_files элементов материализуются ДО единого распакованного байта, поэтому
    # платим авансом: серотонин по числу членов + кортизол по памяти под объекты
    # (FileEntry ~ сотня байт). Заявленное только повышает страх.
    creature.stress_field(num_files, "7z-num-files")
    creature.charge(num_files * 64, "7z-files-list")
    files = [FileEntry() for _ in range(num_files)]

    empty_streams = [False] * num_files
    empty_files = []
    names = None
    attributes = None
    mtimes = None

    while True:
        prop_type = r.read_byte()
        if prop_type == PID.END:
            break
        size = r.read_number()
        end_pos = r._pos + size          # используем для skip неизвестных
        if prop_type == PID.EMPTY_STREAM:
            empty_streams = r.read_bit_vector(num_files)
        elif prop_type == PID.EMPTY_FILE:
            num_empty = sum(1 for e in empty_streams if e)
            empty_files = r.read_bit_vector(num_empty)
        elif prop_type == PID.NAMES:
            external = r.read_byte()
            if external != 0:
                raise UnsupportedFeature("7z: external names are not supported")
            names = _read_names(r, num_files, size - 1, creature)
        elif prop_type == PID.WIN_ATTRIBUTES:
            attributes = _read_attributes(r, num_files)
        elif prop_type == PID.MTIME:
            mtimes = _read_times(r, num_files)
        else:
            r.read_bytes(size)           # пропустить неизвестное/времена
        # выравнивание на конец секции (на случай недочитанного)
        if r._pos != end_pos:
            r._pos = end_pos

    # разложить признаки пустых потоков/файлов на директории/пустые файлы
    empty_idx = 0
    for i, f in enumerate(files):
        f.has_stream = not empty_streams[i]
        if names:
            f.name = names[i]
        if attributes:
            f.attributes = attributes[i]
        if mtimes:
            f.mtime = mtimes[i]
        if not f.has_stream:
            is_empty_file = (empty_files[empty_idx]
                             if empty_idx < len(empty_files) else False)
            empty_idx += 1
            f.is_empty_file = is_empty_file
            f.is_dir = not is_empty_file
    creature.release(num_files * 64)
    return files


def _read_names(r, num_files, byte_len, creature):
    raw = r.read_bytes(byte_len)
    # имена — UTF-16LE, разделённые нулём
    names = []
    cur = bytearray()
    i = 0
    while i + 1 < len(raw) and len(names) < num_files:
        ch = raw[i:i + 2]
        if ch == b"\x00\x00":
            names.append(cur.decode("utf-16-le", "surrogatepass"))
            cur = bytearray()
        else:
            cur += ch
        i += 2
    while len(names) < num_files:
        names.append("")
    # 7z хранит пути с '\\' в качестве разделителя на Windows — приводим к '/'
    return [n.replace("\\", "/") for n in names]


def _read_times(r, num_files):
    """Времена файлов: вектор «задано», байт external, FILETIME по 8 байт."""
    defined = r.read_bool_vector_or_all(num_files)
    external = r.read_byte()
    if external != 0:
        raise UnsupportedFeature("7z: external times are not supported")
    times = []
    for i in range(num_files):
        times.append(filetime_to_unix(r.read_uint64()) if defined[i] else 0)
    return times


def _read_attributes(r, num_files):
    defined = r.read_bool_vector_or_all(num_files)
    external = r.read_byte()
    if external != 0:
        raise UnsupportedFeature("7z: external attributes are not supported")
    attrs = []
    for i in range(num_files):
        attrs.append(r.read_uint32() if defined[i] else 0)
    return attrs


def _read_digests(r, count):
    """Читать блок CRC: вектор «определено» + сами 4-байтные CRC. Возвращает
    (defined:list[bool], crcs:list[int|None])."""
    defined = r.read_bool_vector_or_all(count)
    crcs = []
    for i in range(count):
        if defined[i]:
            crcs.append(r.read_uint32())
        else:
            crcs.append(None)
    return defined, crcs
