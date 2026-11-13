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


def open_chunk(chunk, password=None):
    """Открыть архив из чанка; отказ — `Refusal`."""
    try:
        return al.open(ChunkFile(chunk), password=password or None)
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


def integrity(archive):
    """Прочитать каждый файл до конца (контрольные суммы сверяет библиотека при чтении): `{ok, broken, password,
    bad_password, unsupported}` — списки имён; `broken` и прочие — пары `(имя, подробность)`. `password` — пароля нет,
    `bad_password` — пароль дан, а библиотека его не приняла: это разные ответы агенту (трасса flute 13.11: «нужен пароль»
    при переданном пароле — агент решил, что пароля не дали, и попросил у человека другой)."""
    ok, broken, password, bad_password, unsupported = [], [], [], [], []
    for entry in list(archive.iter_entries()):
        if entry.is_dir or entry.kind != al.MemberKind.FILE:
            continue
        try:
            with archive.open_member(entry.name) as member:
                for _ in member.chunks(WINDOW):
                    pass
            ok.append(entry.name)
        except al.PasswordRequired as error:
            password.append((entry.name, str(error)))
        except al.BadPassword as error:
            bad_password.append((entry.name, str(error)))
        except al.UnsupportedFeature as error:
            unsupported.append((entry.name, str(error)))
        except al.CorruptArchive as error:
            broken.append((entry.name, str(error)))
    return {'ok': ok, 'broken': broken, 'password': password, 'bad_password': bad_password, 'unsupported': unsupported}


def read_member(archive, name):
    """Содержимое одного члена (`name` — путь в архиве; во вложенный архив — через `!/`)."""
    outer, _, rest = name.partition('!/')
    if not rest:
        return archive.read(name)
    with al.open_nested(archive, outer) as inner:
        return read_member(inner, rest)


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
