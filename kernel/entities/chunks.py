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

`BinaryChunk` держит блок (internal, наружу не отдаётся) и менеджер блоков; методы носят класс операции постфиксом (`try_read_atomic`, `read_async`, …), чтения неизменяемых полей — свойства; рождается только функциями ядра
`kernel_create_binary_chunk_from_bytes_atomic` / `..._from_file_async` — конструктор принимает лишь готовый
`ByteBlock`, байтами его не позвать.
"""
from kernel.blocks.block import ByteBlock
from kernel.blocks.hold import BodyHold
from kernel.blocks.model import (COLD, HOT, PLACEMENT_FOREIGN_FILE, PLACEMENT_IN_MEMORY, PLACEMENT_OWN_FILE,
                                 BodyLocation, TemperatureOutcome)
from kernel.entities.identifiers import ChunkId, custom_tail
from kernel.entities.lazy_id import lazy_identifier
from kernel.entities.meta import Meta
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
#: Виды опознавательного знака тела (`body_token[0]`): блок ядра — знак долговечен (ключ блока одинаков между
#: кадрами); отвязанное тело без ядра — знак живёт только в этом процессе и в записи кадра не едет (1.15г).
BODY_TOKEN_BLOCK = 'body'
BODY_TOKEN_DETACHED = 'detached'


class ChunkFrozenError(AttributeError):
    """Попытка изменить содержимое чанка: нужен новый чанк."""


def _check_extension(extension):
    if not isinstance(extension, str) or not extension or '.' in extension or '/' in extension or '\\' in extension:
        raise ValueError(f'расширение чанка — непустая строка без точки и разделителей путей, получено {extension!r}')
    return extension


class Chunk(MutableObject):
    """Общие поля: ленивый идентификатор, подсказка типа, мета (единственная мутабельная часть), расширение."""

    __slots__ = ('_id', '_type_hint', '_extension', '_meta', '_frozen', '__weakref__')

    def __init__(self, *, type_hint, extension, identifier):
        if type(self) is Chunk:
            raise TypeError('Chunk абстрактен: создавай TextChunk или (функцией ядра) BinaryChunk')
        if type_hint is not None and not isinstance(type_hint, str):
            raise TypeError(f'подсказка типа — строка или None, получено {type(type_hint).__name__}')
        if identifier is not None and not isinstance(identifier, ChunkId):
            raise TypeError(f'идентификатор чанка — ChunkId, получено {type(identifier).__name__}')
        MutableObject.__init__(self)
        object.__setattr__(self, '_id', identifier)
        object.__setattr__(self, '_type_hint', type_hint)
        object.__setattr__(self, '_extension', _check_extension(extension))
        object.__setattr__(self, '_meta', Meta())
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
        return lazy_identifier(self, ChunkId.generate)

    @property
    def identifier_generated(self):
        return self._id is not None

    @property
    def custom_tail(self):
        return custom_tail(self.id)

    @property
    def visible_name(self):
        """Единая форма «как имя файла»: хвост + расширение либо полный идентификатор + расширение."""
        tail = custom_tail(self.id)
        return f'{tail if tail is not None else self.id.value}.{self._extension}'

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

    def __init__(self, text, *, type_hint=None, extension=TEXT_EXTENSION, identifier=None):
        if not isinstance(text, str):
            raise TypeError(f'текст чанка — строка, получено {type(text).__name__}')
        object.__setattr__(self, '_text', text)
        object.__setattr__(self, '_caches', None)
        super().__init__(type_hint=type_hint, extension=extension, identifier=identifier)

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


def _joins_run(first, chunk):
    """Текстовый чанк продолжает ряд склейки: та же подсказка типа и расширение, собственной меты нет (мета — данные,
    молча терять нельзя: чанк с метой начинает новый ряд и отдаёт мету только как первый)."""
    return (isinstance(chunk, TextChunk) and chunk.type_hint == first.type_hint
            and chunk.extension == first.extension and not chunk.meta.all_pairs_raw())


def concatenate_text_chunks(chunks):
    """Склеить соседние текстовые чанки (вердикт к отчёту 1.15б, вопрос 3): каждый ряд соседних текстовых чанков —
    один новый `TextChunk` с подсказкой, расширением и метой первого чанка ряда; бинарные, одиночные и чанки, не
    продолжающие ряд (`_joins_run`), едут как есть, тем же объектом. Чистая функция: без замка, без событий — обёртка
    для сообщения в ленте — `kernel_concatenate_text_chunks_atomic` менеджера активностей."""
    out, run = [], []

    def flush():
        if len(run) == 1:
            out.append(run[0])
        elif run:
            first = run[0]
            # Рождённый id первого переходит склейке (ТЗ 1.15ж, пакет 6.24; вердикт 8.2): мета получателя по id не
            # теряется; не рождённый — склейка родит свой лениво.
            merged = TextChunk(''.join(chunk.text for chunk in run), type_hint=first.type_hint, extension=first.extension,
                               identifier=first.id if first.identifier_generated else None)
            pairs = first.meta.all_pairs_raw()
            if pairs:
                merged.meta.restore_pairs_raw(tuple((key.area, key.name, key.owner, value) for key, value in pairs))
            out.append(merged)
        run.clear()
    for chunk in chunks:
        if isinstance(chunk, TextChunk) and (not run or _joins_run(run[0], chunk)):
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
    (арх 010 §5), предел — проверкой до чтения. Наследник даёт `size`, `try_read_atomic`, `read_async`."""

    __slots__ = ()

    def _check_limit(self, limit, what):
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
            raise ValueError(f'предел {what} — целое ≥ 0, получено {limit!r}')
        if self.size > limit:
            raise ValueError(f'чанк {self.diagnostic_name} из {self.size} байт больше предела {what} {limit}: '
                             f'читай диапазонами')

    def try_read_all_atomic(self, limit=TRY_READ_ALL_LIMIT):
        self._check_limit(limit, 'синхронного чтения целиком')
        return self.try_read_atomic(0, self.size)

    async def read_all_async(self, limit=READ_ALL_LIMIT):
        self._check_limit(limit, 'асинхронного чтения целиком')
        return await self.read_async(0, self.size)


class BinaryChunk(_BodyReading, Chunk):
    """Оборачивает блок четырьмя методами чтения над менеджером блоков; блок наружу не отдаётся."""

    __slots__ = ('_block', '_blocks')

    def __init__(self, block, blocks, *, type_hint=None, extension=BINARY_EXTENSION, identifier=None):
        if not isinstance(block, ByteBlock):
            raise TypeError('бинарный чанк рождается только функциями ядра над менеджером блоков: '
                            'kernel_create_binary_chunk_from_bytes_atomic / kernel_create_binary_chunk_from_file_async')
        object.__setattr__(self, '_block', block)
        object.__setattr__(self, '_blocks', blocks)
        super().__init__(type_hint=type_hint, extension=extension, identifier=identifier)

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

    def try_read_atomic(self, offset, size):
        """Синхронная попытка: байты (шапка у любого, тело у горячего) либо `None` — в ОЗУ их нет; ошибки — по канону."""
        return self._blocks.kernel_try_read_block_atomic(self._block, offset, size)

    async def read_async(self, offset, size):
        return await self._blocks.kernel_read_block_async(self._block, offset, size)

    # --- расположение тела (заход 1.11а): где лежит тело — в чанковых словах, решает менеджер ---

    def body_location_atomic(self):
        """`BodyLocation`: в памяти / в собственном файле системы / в чужом файле; у файла — хранимый отпечаток."""
        return self._blocks.kernel_get_block_body_location_atomic(self._block)

    def hold_body_atomic(self):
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

    def debug_snapshot_non_atomic(self):
        return {'id': str(self._id) if self._id is not None else None, 'extension': self._extension,
                'type_hint': self._type_hint, 'block': self._block.debug_snapshot()}


class DetachedBinaryChunk(_BodyReading, Chunk):
    """Бинарный чанк СТОРОНЫ БЕЗ ЯДРА (воркер пула; заход 1.11а, `design_structural_serialization.md` §3.7):
    та же поверхность, что у `BinaryChunk`, но менеджера блоков нет. Тело — либо байты в памяти (чанк «горячий»,
    синхронное чтение отдаёт срез), либо источник в файле (объект с `size`, `location`, `try_read_sync(offset, size,
    name)` и `read_async(offset, size, name)`; чанк «холодный»: синхронная попытка — `None`, как у холодного, но в
    процессе-воркере пула источник читает файл и синхронно; чтение — асинхронно с проверкой отпечатка). Флага «ошибочный» у него нет: флаг принадлежит менеджеру блоков родителя — сторона без ядра
    возвращает ошибку чтения, а не ставит флаг. Температурой управлять некому — просьбы честно отказывают."""

    __slots__ = ('_body', '_caches')

    def __init__(self, body, *, type_hint=None, extension=BINARY_EXTENSION, identifier=None):
        if isinstance(body, (bytearray, memoryview)):
            body = bytes(body)
        elif not isinstance(body, bytes) and not (hasattr(body, 'size') and hasattr(body, 'location') and hasattr(body, 'try_read_sync')
                                                  and hasattr(body, 'read_async')):
            raise TypeError('тело чанка стороны без ядра — bytes либо источник тела в файле '
                            '(size, location, try_read_sync, read_async)')
        object.__setattr__(self, '_body', body)
        object.__setattr__(self, '_caches', None)
        super().__init__(type_hint=type_hint, extension=extension, identifier=identifier)

    @property
    def size(self):
        body = self._body
        return len(body) if isinstance(body, bytes) else body.size

    @property
    def temperature(self):
        return HOT if isinstance(self._body, bytes) else COLD

    @property
    def is_corrupted(self):
        return False

    @property
    def corruption_reason(self):
        return None

    @property
    def body_token(self):
        return (BODY_TOKEN_DETACHED, id(self._body))

    @property
    def caches(self):
        caches = self._caches
        if caches is None:
            caches = ConcurrentDict(f'chunk-caches@{id(self):x}', level=LEVEL_META)
            object.__setattr__(self, '_caches', caches)
        return caches

    def _check_range(self, offset, size):
        if (not isinstance(offset, int) or not isinstance(size, int) or isinstance(offset, bool)
                or isinstance(size, bool)):
            raise ValueError(f'смещение и размер — целые, получено {offset!r}, {size!r}')
        if offset < 0 or size < 0 or offset + size > self.size:
            raise ValueError(f'диапазон {offset}+{size} вне чанка {self.diagnostic_name} размером {self.size}')

    def try_read_atomic(self, offset, size):
        """Байты из памяти; тело в файле — `None` (как у холодного чанка), а в процессе-воркере пула источник читает
        файл и синхронно (вердикт 1.11г): там попытка удаётся всегда."""
        self._check_range(offset, size)
        body = self._body
        if isinstance(body, bytes):
            return memoryview(body)[offset:offset + size]
        return body.try_read_sync(offset, size, self.diagnostic_name)

    async def read_async(self, offset, size):
        self._check_range(offset, size)
        body = self._body
        if isinstance(body, bytes):
            return memoryview(body)[offset:offset + size]
        return await body.read_async(offset, size, self.diagnostic_name)

    def body_location_atomic(self):
        body = self._body
        if isinstance(body, bytes):
            return BodyLocation(PLACEMENT_IN_MEMORY, len(body), None, None, None, None)
        return body.location

    def hold_body_atomic(self):
        """Та же поверхность, что у чанка ядра; держать файл на стороне без ядра некому — скоуп без действия."""
        return BodyHold.inert(self.body_location_atomic())

    async def request_cool_async(self):
        return TemperatureOutcome(False, False, 'чанк стороны без ядра: температурой управлять некому')

    async def request_warm_async(self):
        return TemperatureOutcome(False, False, 'чанк стороны без ядра: температурой управлять некому')

    def debug_snapshot_non_atomic(self):
        return {'id': str(self._id) if self._id is not None else None, 'extension': self._extension,
                'type_hint': self._type_hint, 'placement': self.body_location_atomic().placement, 'size': self.size}
