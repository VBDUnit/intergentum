# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Образцы сеансов эффекторов для contract-тестов менеджера мультимодальности (ТЗ 1.11г §4). Модуль импортируется
по имени и в воркере пула; внешний мир здесь — только помощниками `tests/_support/world.py` (они не импортируют ядро): это код эффекторов.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio

from kernel.entities.chunks import TextChunk
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from kernel.multimodal import (END_OF_STREAM, AsyncEffectorSession, AsyncSingleShotSession, EffectorSession,
                               SingleShotSession)
from tests._support import world, worker_gates


async def _body(chunk):
    return bytes(await chunk.read_async(0, chunk.size))


class FakeDecoder(AsyncSingleShotSession):
    """«Декодер» `test/packed` → `test/raw`: тело наоборот; в мете pid исполнителя."""

    async def process(self, input, parameters):
        data = await _body(input)
        return DetachedBinaryChunk(data[::-1], type_hint='test/raw')


class FakeEncoder(AsyncSingleShotSession):
    async def process(self, input, parameters):
        data = await _body(input)
        return DetachedBinaryChunk(data[::-1], type_hint='test/packed')


class PidAnalyzer(SingleShotSession):
    """Анализатор: где исполнялся (pid) и как приехало тело (из памяти или ссылкой на файл)."""

    def process(self, input, parameters):
        return {'value': world.getpid(), 'by_reference': input.body_location().placement != 'in_memory'}


class SizeAnalyzer(SingleShotSession):
    def process(self, input, parameters):
        return {'value': input.size}


class Upper(SingleShotSession):
    """Текстовый обработчик в процессе: верхний регистр; параметр `suffix`."""

    def process(self, input, parameters):
        return TextChunk(input.text.upper() + parameters['suffix'], type_hint='text/plain')


class Failing(SingleShotSession):
    def process(self, input, parameters):
        raise ValueError('битый вход')


class BadInput(SingleShotSession):
    """Штатный отказ по вине входа (`EffectorInputError`): эффектор цел, вход негодный."""
    def process(self, input, parameters):
        from kernel.multimodal import EffectorInputError
        raise EffectorInputError('в сцене нет камеры «0x7c8»')


class Crashing(SingleShotSession):
    def process(self, input, parameters):
        world.exit_now(7)


class Slow(SingleShotSession):
    """Окно исполнения `(начало, конец)` по монотонным часам машины."""

    def process(self, input, parameters):
        start = world.monotonic()
        world.sleep(parameters['seconds'])
        return {'value': [start, world.monotonic()]}


class Gated(SingleShotSession):
    """Работает, пока тест не откроет ворота `tag` в каталоге `directory`: окно исполнения — не время, а сигнал теста
    (`tests/_support/worker_gates.py`). Результат — тег."""

    def process(self, input, parameters):
        return {'value': worker_gates.hold(parameters['directory'], parameters['tag'], parameters['tag'])}


class Silent(EffectorSession):
    """Звено «элемент → элемент» без результата: первый же `next` — конец потока."""

    def open(self, input=None):
        pass

    def next(self):
        return END_OF_STREAM


class Frames(EffectorSession):
    """Итерирующий: кадры `0..count-1` текстовыми чанками; `setup(start=…)` — перемотка."""

    def open(self, input=None):
        self.count = int(input.text)
        self.position = 0

    def setup(self, parameters):
        self.position = parameters.get('start', self.position)

    def next(self):
        if self.position >= self.count:
            return END_OF_STREAM
        self.position += 1
        return TextChunk(f'кадр {self.position - 1}', type_hint='text/plain')


class EndlessWithWitness(EffectorSession):
    """Первый элемент сразу, второй — никогда: свидетель — файл (путь — во входе)."""

    def open(self, input=None):
        self.path = input.text
        self.given = 0

    def next(self):
        self.given += 1
        if self.given == 1:
            return TextChunk('первый', type_hint='text/plain')
        world.sleep(3600)
        return END_OF_STREAM


class Concat(EffectorSession):
    """Поток → элемент: склеить поданные тексты."""

    def open(self, input=None):
        self.parts = []

    def feed(self, item):
        self.parts.append(item.text)
        return []

    def finish(self):
        return [TextChunk(''.join(self.parts), type_hint='text/plain')]


class AsyncCounter(AsyncEffectorSession):
    async def open(self, input=None):
        self.left = 2

    async def next(self):
        await asyncio.sleep(0)
        if not self.left:
            return END_OF_STREAM
        self.left -= 1
        return TextChunk(str(self.left), type_hint='text/plain')


class Mixed(EffectorSession):
    """Смешанный сеанс (синхронный класс с асинхронным методом) — отказ гейта."""

    async def next(self):
        return END_OF_STREAM


class Liar(SingleShotSession):
    """Анализатор, врущий схеме: обещал `value: int`, вернул строку."""

    def process(self, input, parameters):
        return {'value': 'не число'}


class Cyclic(SingleShotSession):
    def process(self, input, parameters):
        box = {}
        box['self'] = box
        return box


class Painter(SingleShotSession):
    """Генератор: структура → текстовый чанк (`width` — float, `title` — строка)."""

    def process(self, input, parameters):
        return TextChunk(f'{input["title"]}:{input["width"]:.1f}', type_hint='text/plain')


class Plain:
    """Не сеанс."""


class Retype(SingleShotSession):
    """Конвертер для маршрутов: текст + «>тип», подсказка — тип из параметра `to` (умолчание у каждой регистрации)."""

    def process(self, input, parameters):
        return TextChunk(f'{input.text}>{parameters["to"]}', type_hint=parameters['to'])


class Unpack(SingleShotSession):
    """Разбор контейнера в процессе: `test/box` → текст `text/markdown` и вложение типа из параметра `kind`."""

    def process(self, input, parameters):
        return [TextChunk(input.text, type_hint='text/markdown'), TextChunk('x', type_hint=parameters['kind'])]


class AsyncRetype(AsyncSingleShotSession):
    async def process(self, input, parameters):
        return TextChunk(f'{input.text}>{parameters["to"]}', type_hint=parameters['to'])


class PidText(SingleShotSession):
    """Обработчик: дописать pid исполнителя."""

    def process(self, input, parameters):
        return TextChunk(f'{input.text}@{world.getpid()}', type_hint=input.type_hint)


class Describe(SingleShotSession):
    """Анализатор → структура `{title, width}` для сцепки с генератором."""

    def process(self, input, parameters):
        return {'title': input.text, 'width': len(input.text)}


class TextLength(SingleShotSession):
    def process(self, input, parameters):
        return {'value': len(input.text)}


#: Сколько раз анализатор токенов считал (проверка кеша чанка).
TOKEN_CALLS = []


class RawTokens(SingleShotSession):
    """Анализатор токенов типа `test/raw`: размер / 10 (грубая формула по заголовку)."""

    def process(self, input, parameters):
        TOKEN_CALLS.append(input.size)
        return {'value': input.size // 10}


class Tenfold(SingleShotSession):
    """Другой анализатор токенов `test/raw`: размер × 10 — чтобы замену анализатора было видно по числу."""

    def process(self, input, parameters):
        return {'value': input.size * 10}


class HasDigit(SingleShotSession):
    def process(self, input, parameters):
        return {'value': any(char.isdigit() for char in input.text)}


class MetaDecoder(AsyncSingleShotSession):
    """«Декодер» с метой результата (сырьё несёт размеры в мете): ключ полулокальный, писатель — тело эффектора."""

    async def process(self, input, parameters):
        from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
        chunk = DetachedBinaryChunk(await _body(input), type_hint='test/raw')
        chunk.meta.set(AREA_SEMILOCAL, 'demo.width', 3)
        chunk.meta.set(AREA_GLOBAL, 'demo_tag', 'raw')
        return chunk


class MetaText(SingleShotSession):
    """Текстовый результат с метой — и вход как есть, если параметр `same`."""

    def process(self, input, parameters):
        from kernel.entities.meta import AREA_SEMILOCAL
        if parameters['same']:
            return input
        chunk = TextChunk(input.text.upper(), type_hint='text/plain')
        chunk.meta.set(AREA_SEMILOCAL, 'demo.mark', 1)
        return chunk


class UnexpectedItem(SingleShotSession):
    def process(self, input, parameters):
        raise AssertionError('тело получило элемент с отвергнутым паспортом')


class Identity(SingleShotSession):
    def process(self, input, parameters):
        return input


class BrokenTail(EffectorSession):
    def feed(self, item):
        return [item]

    def finish(self):
        return [TextChunk('ошибочный хвост', type_hint='text/unexpected')]
