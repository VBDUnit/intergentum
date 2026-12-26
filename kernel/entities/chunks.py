# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Чанки — единицы содержимого сообщения (концепт 010 «Чанк»; арх 010 §6; навык `data-units` §4).

Базовый `Chunk` плюс подтипы `TextChunk` и `BinaryChunk`, не единый класс с полем-объединением: методы чтения
тела, размер, температура, флаг «ошибочный» существуют только у бинарного. Содержимое неизменяемо (`frozen`
руками: `__setattr__` закрыт после конструктора — наследовать `dataclass(frozen=True)` нельзя, потому что
чанк — `MutableObject` ради меты: её мутация двигает поколение чанка). Идентификатор ленивый: генерируется
при первом обращении и кешируется разовым обходом заморозки.

Видимая форма — «как имя файла»: кастомный хвост + расширение, иначе полный идентификатор + расширение.
Расширение — отдельное поле (текст по умолчанию `txt`, бинарь — `bin`); из подсказки типа не выводится.
Служебная обвязка (ленивые кеши вычислимых свойств) — у текстового при чанке, у бинарного при блоке
(шарится между чанками одного блока); в снимки не входит.

`BinaryChunk` держит блок (internal, наружу не отдаётся) и менеджер блоков; методы носят класс операции постфиксом (`try_read`, `read_async`, …), чтения неизменяемых полей — свойства; рождается только функциями ядра
`kernel_create_binary_chunk_from_bytes_atomic` / `..._from_file_async` — конструктор принимает лишь готовый
`ByteBlock`, байтами его не позвать.
"""
from kernel.blocks.block import ByteBlock
from kernel.blocks.model import (COLD, HOT, PLACEMENT_FOREIGN_FILE, PLACEMENT_IN_MEMORY, PLACEMENT_OWN_FILE,
                                 BodyLocation)
from kernel.entities.identifiers import ChunkId, custom_tail, check_custom_tail, new_identifier_with_custom_tail
from kernel.entities.lazy_id import lazy_identifier
from kernel.entities.meta import DOOR_CHUNK, MERGE_STRICT, Meta, _require_kernel_frame
from sync.base import LEVEL_META
from sync.collections_concurrent import ConcurrentDict
from sync.mutable import MutableObject

#: Потолок «попытаться прочитать весь чанк» — 128 МиБ (концепт 010 «Чтение чанка»).
TRY_READ_ALL_LIMIT = 128 * 1024 * 1024
#: Потолок «асинхронно прочитать весь чанк» — 256 МиБ (концепт 010 «Чтение чанка»).
READ_ALL_LIMIT = 256 * 1024 * 1024
#: Расширения по умолчанию (арх 010 §6).
TEXT_EXTENSION = 'txt'
BINARY_EXTENSION = 'bin'
ATTACHMENT_ID_MARKER = 'attachment id='
#: Виды опознавательного знака тела (`body_token[0]`): блок ядра — знак долговечен (ключ блока одинаков между
#: кадрами); отвязанное тело без ядра — знак живёт только в этом процессе и в записи кадра не едет (1.15г).
BODY_TOKEN_BLOCK = 'body'
BODY_TOKEN_DETACHED = 'detached'



#: «Как у исходного» — значение по умолчанию параметров копии чанка (`kernel_copy_chunk_atomic`): `None` — законное
#: значение подсказки и расширения, поэтому «не задано» — отдельный знак.
KEEP = type('Keep', (), {'__repr__': lambda self: 'KEEP', '__slots__': ()})()

class ChunkFrozenError(AttributeError):
    """Попытка изменить содержимое чанка: нужен новый чанк."""


def _reference_part(text):
    """Буквы и цифры Unicode читаемы. Разделители списков, пробел и сам % кодируются байтами UTF-8."""
    return ''.join(ch if ch.isalnum() or ch in '-._' else ''.join(f'%{byte:02X}' for byte in ch.encode('utf-8'))
                   for ch in text)


def attachment_reference(identifier, extension):
    """Обратимое представление для текста вызова и заглушки снимка. Внутренний ID не меняется."""
    head = identifier.value.partition('__')[0].removeprefix('chunk_')
    tail = custom_tail(identifier)
    suffix = '' if tail is None else '__' + _reference_part(tail)
    return f'attach_{head}{suffix}.{_reference_part(extension)}'


def attachment_reference_value(name):
    """Явная подпись или полная форма якорного ID. Кодированный хвост сохраняет исходный регистр."""
    if name.casefold().startswith(ATTACHMENT_ID_MARKER):
        return name[len(ATTACHMENT_ID_MARKER):].strip()
    # Даже повреждённую явную ссылку нельзя интерпретировать как путь или буквальный текст.
    if name.casefold().startswith('attach_'):
        return name
    if not name.lower().startswith('chunk_') or '/' in name or '\\' in name:
        return None
    stem = name.partition('.')[0]
    head = stem.partition('__')[0]
    if ChunkId.try_parse(head)[0]:
        return name
    return None


# Старые читатели принимают и новую форму.
binary_attachment_reference_value = attachment_reference_value


def _check_extension(extension):
    if not isinstance(extension, str) or not extension or '.' in extension or '/' in extension or '\\' in extension:
        raise ValueError(f'расширение чанка — непустая строка без точки и разделителей путей, получено {extension!r}')
    return extension


class Chunk(MutableObject):
    """Общие поля: ленивый идентификатор, подсказка типа, мета (единственная мутабельная часть), расширение."""

    __slots__ = ('_id', '_id_tail', '_type_hint', '_extension', '_meta', '_frozen', '__weakref__')

    def __init__(self, *, type_hint, extension, id_tail):
        if type(self) is Chunk:
            raise TypeError('Chunk абстрактен: создавай TextChunk или (функцией ядра) BinaryChunk')
        if type_hint is not None and not isinstance(type_hint, str):
            raise TypeError(f'подсказка типа — строка или None, получено {type(type_hint).__name__}')
        if id_tail is not None:
            check_custom_tail(id_tail)
        MutableObject.__init__(self)
        object.__setattr__(self, '_id', None)
        object.__setattr__(self, '_id_tail', id_tail)
        object.__setattr__(self, '_type_hint', type_hint)
        object.__setattr__(self, '_extension', _check_extension(extension))
        object.__setattr__(self, '_meta', Meta(DOOR_CHUNK))
        self._meta.subscribe(self, container=True)        # мутация меты тикает поколение чанка
        object.__setattr__(self, '_frozen', True)

    def __setattr__(self, name, value):
        if getattr(self, '_frozen', False):
            raise ChunkFrozenError(f'содержимое чанка неизменяемо: поле {name!r} не меняется — создай новый чанк')
        object.__setattr__(self, name, value)

    def __delattr__(self, name):
        raise ChunkFrozenError('содержимое чанка неизменяемо')

    # --- идентификатор ---

    @property
    def id(self):
        return lazy_identifier(self, self._generate_id)

    def _generate_id(self):
        if self._id_tail is None:
            return ChunkId.generate()
        return new_identifier_with_custom_tail(ChunkId, self._id_tail)

    def _restore_chunk_id(self, identifier, *, id_tail=None):
        """Только для новой, ещё не опубликованной сущности при чтении структурной записи."""
        _require_kernel_frame('_restore_chunk_id')
        if self._id is not None or self._id_tail is not None:
            raise ChunkFrozenError('идентификатор уже задан')
        if identifier is None and id_tail is not None:
            check_custom_tail(id_tail)
            object.__setattr__(self, '_id_tail', id_tail)
            return self
        if not isinstance(identifier, ChunkId):
            raise ChunkFrozenError('идентификатор восстанавливается один раз на свежем чанке')
        object.__setattr__(self, '_id_tail', custom_tail(identifier))
        object.__setattr__(self, '_id', identifier)
        return self

    @property
    def identifier_generated(self):
        return self._id is not None

    @property
    def custom_tail(self):
        return self._id_tail

    @property
    def visible_name(self):
        """Единая форма «как имя файла»: хвост + расширение либо полный идентификатор + расширение."""
        tail = self.custom_tail
        return f'{tail if tail is not None else self.id.value}.{self._extension}'

    @property
    def attachment_reference(self):
        return attachment_reference(self.id, self.extension)

    @property
    def diagnostic_name(self):
        """Имя для текста ошибок и источников тела: `visible_name`, если идентификатор уже есть, иначе
        `<без id>.расширение` — диагностика идентификатор не рождает (сторона без ядра, ТЗ 1.15ж, пакет 4.3)."""
        return self.visible_name if self._id is not None else f'<без id>.{self._extension}'

    # --- поля ---

    @property
    def type_hint(self):
        return self._type_hint

    @property
    def extension(self):
        return self._extension

    @property
    def meta(self):
        return self._meta

    def __repr__(self):
        return f'{type(self).__name__}({self.diagnostic_name})'


class TextChunk(Chunk):
    """Строка внутри; всегда «горячий», блока нет."""

    __slots__ = ('_text', '_caches')

    def __init__(self, text, *, type_hint=None, extension=TEXT_EXTENSION, id_tail=None):
        if not isinstance(text, str):
            raise TypeError(f'текст чанка — строка, получено {type(text).__name__}')
        object.__setattr__(self, '_text', text)
        object.__setattr__(self, '_caches', None)
        super().__init__(type_hint=type_hint, extension=extension, id_tail=id_tail)

    @property
    def text(self):
        return self._text

    @property
    def caches(self):
        """Служебная обвязка: ленивые кеши вычислимых свойств (оценки токенов по линейкам); не содержимое."""
        caches = self._caches
        if caches is None:
            caches = ConcurrentDict(f'chunk-caches@{id(self):x}', level=LEVEL_META)
            object.__setattr__(self, '_caches', caches)      # гонка двух создателей безобидна: кеш восстановим
        return caches


def joins_run(first, chunk):
    """Текстовый чанк продолжает ряд склейки: та же подсказка типа и расширение, собственной меты нет (мета — данные,
    молча терять нельзя: чанк с метой начинает новый ряд и отдаёт мету только как первый)."""
    return (isinstance(chunk, TextChunk) and chunk.type_hint == first.type_hint
            and chunk.extension == first.extension and not chunk.meta._has_records())


def concatenate_text_chunks(chunks):
    """Склеить соседние текстовые чанки (вердикт к отчёту 1.15б, вопрос 3): каждый ряд соседних текстовых чанков —
    один новый `TextChunk` с подсказкой, расширением и метой первого чанка ряда; бинарные, одиночные и чанки, не
    продолжающие ряд (`joins_run`), едут как есть, тем же объектом. Чистая функция: без замка, без событий — обёртка
    для сообщения в ленте — `kernel_concatenate_text_chunks_atomic` менеджера активностей."""
    out, run = [], []

    def flush():
        if len(run) == 1:
            out.append(run[0])
        elif run:
            first = run[0]
            merged = TextChunk(''.join(chunk.text for chunk in run), type_hint=first.type_hint,
                               extension=first.extension, id_tail=first.custom_tail)
            merged.meta._copy_from(first.meta, clear=True, on_owner_conflict=MERGE_STRICT, initialize=True)
            out.append(merged)
        run.clear()
    for chunk in chunks:
        if isinstance(chunk, TextChunk) and (not run or joins_run(run[0], chunk)):
            run.append(chunk)
            continue
        flush()
        if isinstance(chunk, TextChunk):
            run.append(chunk)
        else:
            out.append(chunk)
    flush()
    return tuple(out)


class _BodyReading:
    """Общая часть чтения тела у бинарных чанков обоих видов: оба «весь» зовут «диапазон» с `0, размер`
    (арх 010 §5), предел — проверкой до чтения. Наследник даёт `size`, `try_read`, `read_async`."""

    __slots__ = ()

    def _check_limit(self, limit, what):
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
            raise ValueError(f'предел {what} — целое ≥ 0, получено {limit!r}')
        if self.size > limit:
            raise ValueError(f'чанк {self.diagnostic_name} из {self.size} байт больше предела {what} {limit}: '
                             f'читай диапазонами')

    def try_read_all(self, limit=TRY_READ_ALL_LIMIT):
        self._check_limit(limit, 'синхронного чтения целиком')
        return self.try_read(0, self.size)

    async def read_all_async(self, limit=READ_ALL_LIMIT):
        self._check_limit(limit, 'асинхронного чтения целиком')
        return await self.read_async(0, self.size)


class BinaryChunk(_BodyReading, Chunk):
    """Оборачивает блок четырьмя методами чтения над менеджером блоков; блок наружу не отдаётся."""

    __slots__ = ('_block', '_blocks')

    def __init__(self, block, blocks, *, type_hint=None, extension=BINARY_EXTENSION, id_tail=None):
        if not isinstance(block, ByteBlock):
            raise TypeError('бинарный чанк рождается только функциями ядра над менеджером блоков: '
                            'kernel_create_binary_chunk_from_bytes_atomic / kernel_create_binary_chunk_from_file_async')
        object.__setattr__(self, '_block', block)
        object.__setattr__(self, '_blocks', blocks)
        super().__init__(type_hint=type_hint, extension=extension, id_tail=id_tail)

    @property
    def size(self):
        return self._block.size

    @property
    def temperature(self):
        return HOT if self._block.is_hot else COLD

    @property
    def is_corrupted(self):
        return self._block.is_corrupted

    @property
    def corruption_reason(self):
        return self._block.corruption_reason

    @property
    def caches(self):
        """Обвязка живёт при блоке — шарится между чанками одного блока."""
        block = self._block
        caches = block._caches
        if caches is None:
            caches = ConcurrentDict(f'block-caches:{block.key}', level=LEVEL_META)
            block._caches = caches
        return block._caches

    def _same_block(self, other):
        return isinstance(other, BinaryChunk) and other._block is self._block

    @property
    def body_token(self):
        """Опознавательный знак тела: одинаков у чанков, разделяющих одно тело (дедупликация при укладке)."""
        return (BODY_TOKEN_BLOCK, self._block.key)

    # --- четыре метода чтения (арх 010 §5); имена — с классом операции, как у функций ядра (вердикт 1.7) ---

    def try_read(self, offset, size):
        """Синхронная попытка: байты (шапка у любого, тело у горячего) либо `None` — в ОЗУ их нет; ошибки — по канону."""
        return self._blocks.kernel_try_read_block_atomic(self._block, offset, size)

    async def read_async(self, offset, size):
        return await self._blocks.kernel_read_block_async(self._block, offset, size)

    # --- расположение тела (заход 1.11а): где лежит тело — в чанковых словах, решает менеджер ---

    def body_location(self):
        """`BodyLocation`: в памяти / в собственном файле системы / в чужом файле; у файла — хранимый отпечаток."""
        return self._blocks.kernel_get_block_body_location_atomic(self._block)

    def hold_body(self):
        """Скоуп использования тела (концепт 010; `kernel/blocks/hold.py`): пока открыт, файл, в котором тело лежит
        сейчас, не удаляется и не переписывается — для тех, кто пользуется телом там, где менеджер этого не видит
        (путь уехал в другой процесс, тело читается по шагам). Чтение чанка внутри процесса скоупа не требует.
        Закрыть — `release()` или `with`."""
        return self._blocks.kernel_hold_block_file_atomic(self._block)

    # --- просьбы о температуре (решает менеджер; может отказать) ---

    async def request_cool_async(self):
        return await self._blocks.kernel_request_temperature_async(self._block, COLD)

    async def request_warm_async(self):
        return await self._blocks.kernel_request_temperature_async(self._block, HOT)

    def debug_snapshot(self):
        return {'id': str(self._id) if self._id is not None else None, 'extension': self._extension,
                'type_hint': self._type_hint, 'block': self._block.debug_snapshot()}
