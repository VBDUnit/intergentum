# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Извлечение и сборка (арх §9) — в пуле воркеров.

**Извлечение** — немаршрутизируемый конвертер `converter_<подсказка>_extract` на каждый формат (решение владельца
28.10, как у документов): вход — архив, выход — члены отдельными чанками. Что лежит в архиве, заранее неизвестно, а
в воркере ядра нет — тип узнать нечем: подсказка вынутого — «двоичные данные», расширение — настоящее, из имени члена
(решение владельца 28.10, В2); тип по байтам узнают те, кто чанк откроет. Видимое имя — имя члена: идентификаторы с
хвостом рождает тул в процессе системы (в воркере генератора идентификаторов нет) и передаёт параметром. Мета
вынутого — `archives.extracted_from` (полулокальная): из какого архива и под каким именем внутри.

**Сборка** — немаршрутизируемый универсальный конвертер `converter_pack_<формат>` (043 v26.140/142: упаковка в
контейнер — конвертер; решение владельца 29.10 по TODO арх §18): набор чанков любых типов → архив; по конвертеру на
формат записи библиотеки. Имя — по формату, не по подсказке: у tar.gz и одиночного gz подсказка одна. Имена и время
членов — параметрами, пустые папки — параметром `dirs`."""
from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.multimodal import EXECUTION_POOL_ONLY, UNIVERSAL_BINARY, UNIVERSAL_BINARY_AND_TEXT, Converter, Field
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from modules.archives import formats
from modules.archives.effectors.common import PASSWORD, UNPACK_DURATION, ArchiveSession, ArchiveStepsSession, input_refusal

EXTRACT_STEPS = 'converter_archive_extract_steps'
EXTRACTED_FROM = 'archives.extracted_from'
#: Формат записи библиотеки → (часть имени конвертера сборки, подсказка выхода, расширение чанка). У `tar.gz` расширение —
#: `gz`, а `.tar` остаётся в имени (хвосте) архива: расширение чанка — одно слово после последней точки.
WRITERS = (('zip', 'zip', formats.ZIP.hint, 'zip'), ('tar', 'tar', formats.TAR.hint, 'tar'),
           ('tar.gz', 'tar_gz', formats.GZIP.hint, 'gz'), ('tar.bz2', 'tar_bz2', formats.BZIP2.hint, 'bz2'),
           ('tar.xz', 'tar_xz', formats.XZ.hint, 'xz'), ('gz', 'gzip', formats.GZIP.hint, 'gz'),
           ('bz2', 'bzip2', formats.BZIP2.hint, 'bz2'), ('xz', 'xz', formats.XZ.hint, 'xz'))
BY_FORMAT = {fmt: (part, hint, extension) for fmt, part, hint, extension in WRITERS}


class ExtractSession(ArchiveSession):
    """Вынуть члены `members` (пусто — все файлы) отдельными чанками в порядке списка."""

    STRUCTURED = False

    async def process(self, input, parameters):
        if parameters['max_unpacked_bytes'] < 0:
            return await super().process(input, parameters)
        from modules.archives import engine
        result, used, error = engine.within_budget(
            input, parameters, lambda archive, budget: self._limited(archive, budget, parameters))
        made, skipped = result if result is not None else ([], [])
        summary = TextChunk('', type_hint='text/plain')
        summary.meta.set(AREA_SEMILOCAL, 'container.extract', {
            'unpacked_bytes': used, 'skipped': skipped, 'error': error})
        return [*made, summary]

    def _limited(self, archive, budget, parameters):
        from modules.archives import engine
        selected = dict.fromkeys(parameters['members'])
        entries = {item['name']: item for item in engine.members(archive)
                   if item['name'] in selected and item['kind'] == 'file' and not item['is_dir']}
        made, skipped = [], []
        for name in selected:
            try:
                if name not in entries:
                    raise engine.Refusal(engine.NO_MEMBER)
                data = engine.guarded(engine.read_limited, archive, entries[name], budget,
                                      parameters['max_member_bytes'])
            except engine.Refusal as error:
                skipped.append([name, error.code])
                continue
            chunk = _chunk_from_member(name, parameters['source'], data)
            chunk.meta.set(AREA_SEMILOCAL, 'container.member', name)
            made.append(chunk)
        return made, skipped

    def run(self, archive, parameters):
        from modules.archives import engine

        names = list(parameters['members']) or [m['name'] for m in engine.members(archive)
                                                if not m['is_dir'] and m['kind'] == 'file']
        identifiers = list(parameters['identifiers'])
        return [_member_chunk(archive, name, parameters['source'], identifiers[index] if index < len(identifiers)
                              else None) for index, name in enumerate(names)]


def _member_chunk(archive, name, source, identifier=None):
    from modules.archives import engine
    return _chunk_from_member(name, source, engine.read_member(archive, name), identifier)


def _chunk_from_member(name, source, data, identifier=None):
    from kernel.entities.identifiers import custom_tail, ChunkId
    from modules.archives import engine

    extension = engine.split_name(name)[1] or 'bin'
    chunk = DetachedBinaryChunk(data, type_hint=formats.MEMBER_HINT, extension=extension,
                                id_tail=custom_tail(ChunkId.parse(identifier)) if identifier is not None else None)
    chunk.meta.set(AREA_SEMILOCAL, EXTRACTED_FROM, {'archive': source, 'member': name})
    return chunk


class ExtractStepsSession(ArchiveStepsSession):
    def steps(self, archive, parameters):
        from modules.archives import engine

        names = parameters['members']
        start = parameters['start']
        if not 0 <= start <= len(names):
            raise ValueError('start must be within the extraction plan')
        # На возобновлении пройти ту же работу и восстановить учёт либы. Уже сохранённые тела не перевозим.
        for position, name in enumerate(names):
            if position < start:
                engine.read_member(archive, name)
                yield TextChunk('', type_hint='text/plain')
            else:
                yield _member_chunk(archive, name, parameters['source'])



class CreateSession(ArchiveSession):
    """Собрать архив формата `format` из входных чанков (`names` — имена внутри, `mtimes` — время, `dirs` — пустые
    папки); имена проверяет библиотека: `../evil` в архив не попадёт."""

    STRUCTURED = False

    async def process(self, input, parameters):
        from modules.archives import engine
        chunks = input if isinstance(input, (list, tuple)) else [input]
        names = list(parameters['names'])
        mtimes = list(parameters['mtimes'])
        if len(names) != len(chunks):
            raise ValueError(f'names: one name per input chunk, got {len(names)} for {len(chunks)}')
        items = [(name, None, None) for name in parameters['dirs']]
        items += [(name, chunk, mtimes[index] if index < len(mtimes) else None)
                  for index, (name, chunk) in enumerate(zip(names, chunks))]
        from kernel.entities.identifiers import custom_tail, ChunkId
        try:
            data = engine.create(items, parameters['format'], parameters['method'], parameters['level'])
        except engine.Refusal as refusal:
            raise input_refusal(refusal) from refusal
        tail = parameters['id_tail'] or (custom_tail(ChunkId.parse(parameters['identifier'])) if parameters['identifier'] else None)
        return DetachedBinaryChunk(data, type_hint=parameters['hint'], extension=parameters['extension'],
                                   id_tail=tail)


def effectors(settings, normalize):
    """Конвертеры извлечения (по формату) → конвертеры сборки (по формату записи)."""
    # Конвенция параметров извлекателей `converter_<тип>_extract` (решение владельца 03.11, ТЗ web_access §3.6):
    # каждый понимает `with_images` и `max_images`. В архиве вложенных картинок нет — есть члены-файлы, каждый своим
    # чанком (единицы не трогаются): параметры принимаются по конвенции и членов не отбирают.
    # CANON-QUESTION: смысл with_images/max_images для архива (отбирать ли картинки-члены) — вопрос в отчёте захода.
    extract = (PASSWORD, Field('members', 'list', default=[]), Field('identifiers', 'list', default=[]),
               Field('source', 'str', default=''), Field('with_images', 'bool', default=True),
               Field('max_images', 'int', default=0), Field('max_member_bytes', 'int', default=0),
               Field('max_unpacked_bytes', 'int', default=-1))
    made = [Converter(name=f'converter_{normalize(fmt.hint)}_extract', session=ExtractSession,
                      output_types=(formats.MEMBER_HINT, 'text/plain'), universality=UNIVERSAL_BINARY, routable=False,
                      lossy=False, execution=EXECUTION_POOL_ONLY, cost=100, max_duration=UNPACK_DURATION,
                      parameters=extract)
            for fmt in formats.ALL]
    made.append(Converter(name=EXTRACT_STEPS, session=ExtractStepsSession, output_stream=True,
                          output_types=(formats.MEMBER_HINT, 'text/plain'), universality=UNIVERSAL_BINARY, routable=False,
                          lossy=False, execution=EXECUTION_POOL_ONLY, cost=100, max_duration=UNPACK_DURATION,
                          parameters=(PASSWORD, Field('members', 'list'), Field('source', 'str'),
                                      Field('start', 'int', default=0))))
    create = settings.create
    for fmt, part, hint, extension in WRITERS:
        made.append(Converter(name=f'converter_pack_{part}', session=CreateSession, output_types=(hint,),
                              universality=UNIVERSAL_BINARY_AND_TEXT, routable=False, lossy=False,
                              execution=EXECUTION_POOL_ONLY, cost=100, max_duration=UNPACK_DURATION,
                              parameters=(Field('format', 'str', default=fmt), Field('hint', 'str', default=hint),
                                          Field('extension', 'str', default=extension),
                                          Field('names', 'list', default=[]), Field('mtimes', 'list', default=[]),
                                          Field('dirs', 'list', default=[]), Field('id_tail', 'str', default=''), Field('identifier', 'str', default=''),
                                          Field('method', 'str', default=create.default_method),
                                          Field('level', 'int', default=create.default_level))))
    return made
