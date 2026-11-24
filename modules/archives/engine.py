# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Работа с библиотекой archivelib — в процессах-воркерах пула (эффекторы модуля `pool_only`, арх §9: «кодеки и
анализаторы оглавления исполняются в пуле, асинхронно»: разбор чужого архива изолирован от процесса системы).

Ядра здесь нет. Вход — чанк стороны без ядра: архив открывается поверх его чтения окнами (`ChunkFile`), целиком в
память не поднимается — в воркере синхронная попытка чтения удаётся всегда. Выход — простые значения и байты; чанки
собирают сеансы эффекторов. Защита от бомб, матрёшек и флуда — вегетативка библиотеки (концепт): своих порогов нет.

Ожидаемый отказ (не архив, нужен или не подошёл пароль, битые данные, выгорание вегетативки, возможность не
поддержана) — `Refusal` с кодом: анализаторы отдают код в структуре, тулы пишут агенту слова по коду."""
import posixpath

from modules.archives.lib import archivelib as al

#: Коды отказов (`Refusal.code`, поле `error` анализаторов): тексты агенту — по ним в `texts`.
NOT_ARCHIVE, PASSWORD, BAD_PASSWORD, BROKEN, HEAVY, UNSUPPORTED, NO_MEMBER = (
    'not_archive', 'password', 'bad_password', 'broken', 'heavy', 'unsupported', 'no_member')
#: Сколько первых байт члена нужно, чтобы узнать в нём архив (tar — сигнатура на 257-м байте).
NESTED_HEAD = 512
#: Окно чтения чанка и кусок выдачи члена.
WINDOW = 1 << 20
#: Глубина обхода членов (арх §11): только верхний уровень, рекурсивно по папкам, ещё и внутрь вложенных архивов.
TOP_ONLY, RECURSIVE, INTO_ARCHIVES = 'top_only', 'recursive', 'recursive_into_archives'
DEPTHS = (TOP_ONLY, RECURSIVE, INTO_ARCHIVES)
#: Форматы записи библиотеки (`archivelib.create`).
WRITE_FORMATS = ('zip', 'tar', 'tar.gz', 'tar.bz2', 'tar.xz', 'gz', 'bz2', 'xz')


class Refusal(Exception):
    """Ожидаемый отказ: код (`NOT_ARCHIVE` …) и подробность для агента."""

    def __init__(self, code, detail=''):
        super().__init__(code, detail)
        self.code = code
        self.detail = detail


def refusal_of(error):
    """Исключение библиотеки → отказ с кодом; чужое исключение — не отказ (`None`): это поломка."""
    if isinstance(error, al.BadPassword):
        return Refusal(BAD_PASSWORD, str(error))
    if isinstance(error, al.PasswordRequired):
        return Refusal(PASSWORD, str(error))
    if isinstance(error, al.VegetativePanic):
        return Refusal(HEAVY)                       # механизм защиты агенту не называется (арх §7а, §13)
    if isinstance(error, al.MemberNotFound):
        return Refusal(NO_MEMBER, str(error))
    if isinstance(error, al.UnsupportedFeature):
        return Refusal(UNSUPPORTED, str(error))
    if isinstance(error, al.CorruptArchive):
        return Refusal(BROKEN, str(error))
    return None


class ChunkFile:
    """Файлоподобный объект над чанком (`read`, `seek`, `tell`, `close`): библиотека читает архив окнами."""

    def __init__(self, chunk):
        self._chunk = chunk
        self._size = chunk.size
        self._position = 0
        # Имя — одиночному gz/bz2/xz без имени в заголовке: член называется по имени файла без расширения сжатия.
        # Идентификатор не рождаем (в воркере генератора нет): имя — только если он уже есть.
        self.name = chunk.visible_name if getattr(chunk, 'identifier_generated', False) else None

    def read(self, size=-1):
        left = self._size - self._position
        size = left if size is None or size < 0 else min(size, left)
        if size <= 0:
            return b''
        data = self._chunk.try_read(self._position, size)
        if data is None:
            raise OSError(f'the body of {self._chunk.diagnostic_name} is not readable synchronously here')
        self._position += size
        return bytes(data)

    def seek(self, offset, whence=0):
        base = (0, self._position, self._size)[whence]
        self._position = max(0, base + offset)
        return self._position

    def tell(self):
        return self._position

    def seekable(self):
        return True

    def close(self):
        pass


def open_chunk(chunk, password=None, *, creature=None):
    """Открыть архив из чанка; отказ — `Refusal`."""
    try:
        return al.open(ChunkFile(chunk), password=password or None, creature=creature)
    except al.ArchiveError as error:
        found = refusal_of(error)
        if found is None:
            raise
        if found.code == UNSUPPORTED and 'unrecognized' in found.detail:
            raise Refusal(NOT_ARCHIVE) from error
        raise found from error


def guarded(work, *args):
    """Исполнить работу над архивом; исключения библиотеки — отказом с кодом."""
    try:
        return work(*args)
    except al.ArchiveError as error:
        found = refusal_of(error)
        if found is None:
            raise
        raise found from error


def about(archive):
    """Сведения об архиве целиком, без распаковки: формат, solid, зашифрованы ли заголовки."""
    return {'format': archive.format, 'is_solid': archive.is_solid,
            'headers_encrypted': bool(archive.headers_encrypted)}


def _record(entry, path, depth):
    name = path + entry.name
    return {'name': name, 'size': entry.size_hint, 'packed': entry.packed_size, 'kind': entry.kind,
            'is_dir': bool(entry.is_dir or entry.kind == al.MemberKind.DIR), 'mtime': entry.mtime,
            'method': entry.method, 'crc32': entry.crc32, 'encrypted': bool(entry.encrypted),
            'link_target': entry.link_target, 'link_suspicious': bool(entry.link_suspicious), 'depth': depth,
            'archive': path}


def _head_of_member(archive, name):
    with archive.open_member(name) as member:
        for piece in member.chunks(NESTED_HEAD):
            return piece
    return b''


def members(archive, depth=RECURSIVE, password=None):
    """Все члены архива плоским списком словарей (`_record`). `TOP_ONLY` — только верхний уровень путей;
    `INTO_ARCHIVES` — и члены вложенных архивов (матрёшка под тем же организмом, имя — `внешний/путь!/внутренний`)."""
    if depth not in DEPTHS:
        raise ValueError(f'depth is one of {", ".join(DEPTHS)}, got {depth!r}')
    found = []
    _walk(archive, '', 0, depth, password, found)
    return found


def _walk(archive, path, level, depth, password, found):
    entries = list(archive.iter_entries(recursive=depth != TOP_ONLY))
    for entry in entries:
        found.append(_record(entry, path, level))
    if depth != INTO_ARCHIVES:
        return
    for entry in entries:
        if entry.is_dir or entry.kind != al.MemberKind.FILE or entry.encrypted:
            continue
        if al.sniff(_head_of_member(archive, entry.name)) is None:
            continue
        with al.open_nested(archive, entry.name, password=password or None) as inner:
            _walk(inner, path + entry.name + '!/', level + 1, depth, password, found)


INTEGRITY_OUTCOMES = ('ok', 'broken', 'password', 'bad_password', 'unsupported')


def integrity_files(archive):
    return [entry for entry in archive.iter_entries() if not entry.is_dir and entry.kind == al.MemberKind.FILE]


def check_member(archive, entry):
    """Прочитать файл до конца. Контрольную сумму проверяет библиотека при чтении."""
    try:
        with archive.open_member(entry.name) as member:
            for _ in member.chunks(WINDOW):
                pass
    except al.PasswordRequired as error:
        return 'password', (entry.name, str(error))
    except al.BadPassword as error:
        return 'bad_password', (entry.name, str(error))
    except al.UnsupportedFeature as error:
        return 'unsupported', (entry.name, str(error))
    except al.CorruptArchive as error:
        return 'broken', (entry.name, str(error))
    return 'ok', entry.name


def integrity(archive):
    report = {outcome: [] for outcome in INTEGRITY_OUTCOMES}
    for entry in integrity_files(archive):
        outcome, value = check_member(archive, entry)
        report[outcome].append(value)
    return report


def read_member(archive, name):
    """Содержимое одного члена (`name` — путь в архиве; во вложенный архив — через `!/`)."""
    outer, _, rest = name.partition('!/')
    if not rest:
        return archive.read(name)
    with al.open_nested(archive, outer) as inner:
        return read_member(inner, rest)


class UnpackBudget(al.Creature):
    """Потолок работы потребителя поверх штатного организма архива."""

    def __init__(self, total):
        super().__init__()
        self.remaining = total
        self.used = 0
        self.member_left = None

    def limit_inflate_output(self, piece):
        allowed = self.remaining if self.member_left is None else min(self.remaining, self.member_left)
        if allowed <= 0:
            raise Refusal('unpack_limit')
        return min(piece, allowed)

    def account_inflate_output(self, size):
        self.remaining -= size
        self.used += size
        if self.member_left is not None:
            self.member_left -= size

    def reserve_block_output(self, size):
        """Блок может включать другие файлы; его оплачивает общий бюджет."""
        if size > self.remaining:
            raise Refusal('unpack_limit')
        self.remaining -= size
        self.used += size

    def correct_block_output(self, reserved, actual):
        if actual > reserved:
            raise Refusal('unpack_limit')
        self.remaining += reserved - actual
        self.used -= reserved - actual

    def decline_unbounded_solid(self):
        raise Refusal('unpack_block_unbounded')


def within_budget(chunk, parameters, work):
    """Открытие и оглавление тоже могут тратить байты (tar в сжатом потоке)."""
    budget = UnpackBudget(parameters['max_unpacked_bytes'])
    try:
        with open_chunk(chunk, parameters.get('password'), creature=budget) as archive:
            value = guarded(work, archive, budget)
    except Refusal as error:
        return None, budget.used, error.code
    return value, budget.used, None


def read_limited(archive, entry, budget, maximum):
    """Прочитать один выбранный файл с учётом уже распакованного окна."""
    size = entry['size'] or 0
    if size > maximum or size > budget.remaining or not budget.remaining:
        raise Refusal('unpack_limit')
    if entry['encrypted']:
        raise Refusal(PASSWORD)
    rar = archive.format in ('rar3', 'rar5')
    raw = ((archive.format == 'zip' or rar) and entry['method'] == 'store'
           or archive.format in ('tar', 'cpio', 'ar') and not getattr(archive, '_wrapper', None))
    if raw and (archive.format == 'zip' or rar):
        packed = entry['packed']
        if packed is None or packed > min(maximum, budget.remaining):
            raise Refusal('unpack_limit')
    budget.member_left = min(maximum, budget.remaining)
    data = bytearray()
    try:
        with archive.open_member(entry['name']) as member:
            for piece in member.chunks(min(WINDOW, budget.member_left)):
                if len(data) + len(piece) > maximum:
                    raise Refusal('unpack_limit')
                # ZIP store и несжатые архивы не проходят через фильтр.
                # Сжатые потоки с окном уже могли оплатить этот участок.
                if raw:
                    if len(piece) > budget.remaining:
                        raise Refusal('unpack_limit')
                    budget.account_inflate_output(len(piece))
                data.extend(piece)
        return bytes(data)
    finally:
        budget.member_left = None


def split_name(name):
    """Имя члена → `(основа, расширение)` для видимого имени вынутого чанка: последний компонент пути, расширение —
    после последней точки (нет — `None`)."""
    base = posixpath.basename(name.rstrip('/').split('!/')[-1]) or name
    stem, dot, extension = base.rpartition('.')
    if not dot or not stem:
        return base, None
    return stem, extension


def unsafe_reason(name):
    """Небезопасное имя для записи на диск — причина (код библиотеки), безопасное — `None` (`scan_name`)."""
    try:
        al.scan_name(name, al.ExtractionPolicy())
    except al.UnsafeMember as error:
        return error.reason
    return None


def safe_name(name):
    """Безопасное относительное имя для записи на диск (`scan_name` либы); опасное — `UnsafeMember`."""
    return al.scan_name(name, al.ExtractionPolicy())


def kind_reason(entry):
    """Член, который на диск не пишется никогда (ссылки, устройства, setuid) — причина, иначе `None`."""
    try:
        al.ExtractionPolicy().check_kind(entry['name'], entry['kind'])
    except al.UnsafeMember as error:
        return error.reason
    return None


def create(items, fmt, method, level):
    """Собрать архив в память: `items` — `(имя, чанк | None для папки, время)`; чанк читается окнами."""
    if fmt not in WRITE_FORMATS:
        raise Refusal(UNSUPPORTED, f'writing {fmt} is not supported; formats: {", ".join(WRITE_FORMATS)}')

    def build():
        writer = al.create(None, format=fmt, method=method, level=level) if fmt == 'zip' else \
            al.create(None, format=fmt, level=level)
        for name, chunk, mtime in items:
            if chunk is None:
                writer.add_dir(name, mtime=mtime)
            elif not hasattr(chunk, 'try_read'):
                writer.add_file(name, chunk.text.encode('utf-8'), mtime=mtime)   # текстовый чанк — UTF-8
            else:
                writer.add_stream(name, _windows(chunk), size=chunk.size, mtime=mtime)
        writer.close()
        return writer.getvalue()
    return guarded(build)


def _windows(chunk):
    source = ChunkFile(chunk)
    while True:
        piece = source.read(WINDOW)
        if not piece:
            return
        yield piece
