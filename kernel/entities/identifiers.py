# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Якорные идентификаторы (арх 005 «Идентификатор», «Кастомный хвост»; навык `data-units` §3).

Идентификатор — строка и только строка: хранится, сравнивается и сериализуется строкой; обратно из неё
ничего не парсится, кроме проверки формата на границе создания. Формат:
`<префикс>_<сущ₁>_<ддччммссмс>_<3 знака base32>_<прил>_<сущ₂>` (`msg_cherry_1314223481_k9x_blue_orange`);
кастомный хвост — `…_<3 знака>__<base64url строки автора>`. Генерация всегда строчными; сравнение штатной
части — casefold, хвоста — побайтное. Сортируемость строк по времени НЕ обещается.

`Identifier` — frozen dataclass с подтипами по виду сущности; `generate()` — classmethod-фабрика;
конструктор принимает готовую строку (вливание снимка) и проверяет её на границе. Никаких `kernel_*`
здесь нет намеренно: это тип-значение, а не операция ядра (постфиксы — у функций ядра, `000`).
"""
import dataclasses

from kernel.acts.builtin import sys_time
from kernel.entities.random import IdentifierRandom
from kernel.entities.words import ADJECTIVES, NOUNS

#: Алфавит «мясного» base32-хвоста: строчные согласные + цифры, без гласных — непроизносим, не слово.
BASE32_ALPHABET = 'bcdfghjklmnpqrstvwxz0123456789'
#: Три знака base32 по канону; поднять прочность — добавить знак здесь, якоря не трогаются.
BASE32_LENGTH = 3
#: Предел декодированного кастомного хвоста — 255 байт UTF-8 (общий предел имени файла в ФС).
CUSTOM_TAIL_MAX_BYTES = 255
#: Символы, недопустимые в именах файлов хотя бы одной ОС (Windows/Linux/FAT32), плюс управляющие.
CUSTOM_TAIL_FORBIDDEN = frozenset('\\/:*?"<>|')
#: Минимальная длина идентификатора по канону.
MIN_LENGTH = 6
#: Прикладной поток случайности процесса — один на процесс (арх 005: зерно один раз за жизнь процесса).
_random = IdentifierRandom()


class IdentifierError(ValueError):
    """Строка не является идентификатором ожидаемого вида — диагностируемая ошибка на границе создания."""


#: Алфавит хвоста: вариант base64 для имён (`-` и `_` вместо `+` и `/`, без `=`) — по канону 005; кодек свой,
#: без модуля `base64`: внутри системы он запрещён линтером (сериализация одна — 078), а здесь это не
#: сериализация данных, а укладка строки автора в алфавит идентификатора.
TAIL_ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_'
_TAIL_INDEX = {char: index for index, char in enumerate(TAIL_ALPHABET)}


def _time_meat():
    """`ддччммссмс`: день + время до миллисекунды — «когда родился» при отладке (месяц и год выброшены)."""
    day, hour, minute, second, millis = sys_time.local_day_time()
    return f'{day:02d}{hour:02d}{minute:02d}{second:02d}{millis:02d}'[:10]


def _base32_tail():
    return ''.join(BASE32_ALPHABET[_random.next_below(len(BASE32_ALPHABET))] for _ in range(BASE32_LENGTH))


def _new_body():
    """Штатное тело без префикса: сущ₁ + мясо + прил + сущ₂; `__` не производит по построению."""
    noun1 = NOUNS[_random.next_below(len(NOUNS))]
    adjective = ADJECTIVES[_random.next_below(len(ADJECTIVES))]
    noun2 = NOUNS[_random.next_below(len(NOUNS))]
    return f'{noun1}_{_time_meat()}_{_base32_tail()}_{adjective}_{noun2}'


def _encode_tail(text):
    if not isinstance(text, str) or not text:
        raise ValueError('кастомный хвост — непустая строка')
    if '__' in text:
        raise ValueError(f'кастомный хвост не может содержать «__»: {text!r}')
    if '.' in text:
        raise ValueError(f'точка в кастомном хвосте запрещена (расширение — отдельное поле чанка): {text!r}')
    for char in text:
        if char in CUSTOM_TAIL_FORBIDDEN or ord(char) < 32 or char == '\x7f':
            raise ValueError(f'символ {char!r} недопустим в именах файлов — кастомный хвост отвергнут: {text!r}')
    raw = text.encode('utf-8')
    if len(raw) > CUSTOM_TAIL_MAX_BYTES:
        raise ValueError(f'кастомный хвост длиннее {CUSTOM_TAIL_MAX_BYTES} байт UTF-8: {len(raw)}')
    return _encode_alphabet(raw)


def _encode_alphabet(raw):
    """Байты → строка алфавита хвоста (6 бит на знак, без выравнивания)."""
    out = []
    for offset in range(0, len(raw), 3):
        block = raw[offset:offset + 3]
        bits = int.from_bytes(block, 'big') << (8 * (3 - len(block)))
        chars = len(block) + 1
        out.extend(TAIL_ALPHABET[(bits >> (18 - 6 * index)) & 63] for index in range(chars))
    return ''.join(out)


def _decode_alphabet(encoded):
    """Строка алфавита хвоста → байты; лишние или чужие знаки — `ValueError`."""
    if len(encoded) % 4 == 1:
        raise ValueError('длина закодированного хвоста не может давать остаток 1 от четырёх')
    out = bytearray()
    for offset in range(0, len(encoded), 4):
        block = encoded[offset:offset + 4]
        try:
            bits = 0
            for char in block:
                bits = (bits << 6) | _TAIL_INDEX[char]
        except KeyError:
            raise ValueError(f'знак вне алфавита хвоста: {block!r}') from None
        bits <<= 6 * (4 - len(block))
        out += bits.to_bytes(3, 'big')[:len(block) - 1]
    return bytes(out)


def _decode_tail(encoded):
    return _decode_alphabet(encoded).decode('utf-8')


def _validate_head(kind, prefix, head, whole):
    parts = head.split('_')
    if len(parts) != 6:
        raise IdentifierError(f'{kind}: ожидается «{prefix}_сущ_ддччммссмс_xxx_прил_сущ», получено {whole!r}')
    got_prefix, noun1, meat, tail, adjective, noun2 = parts
    if got_prefix != prefix:
        raise IdentifierError(f'{kind}: префикс «{got_prefix}» — не «{prefix}»: {whole!r}')
    for word in (noun1, adjective, noun2):
        if not (word.isascii() and word.isalpha()):
            raise IdentifierError(f'{kind}: якорь {word!r} — не слово латиницей: {whole!r}')
    if not (meat.isdigit() and len(meat) == 10):
        raise IdentifierError(f'{kind}: время {meat!r} — не десять цифр: {whole!r}')
    if len(tail) != BASE32_LENGTH or any(char not in BASE32_ALPHABET for char in tail):
        raise IdentifierError(f'{kind}: хвост {tail!r} — не {BASE32_LENGTH} знака base32 без гласных: {whole!r}')


def _validate_custom(kind, tail, whole):
    if not tail:
        raise IdentifierError(f'{kind}: пустой кастомный хвост после «__»: {whole!r}')
    try:
        decoded = _decode_tail(tail)
    except (ValueError, UnicodeDecodeError) as error:
        raise IdentifierError(f'{kind}: кастомный хвост не декодируется: {whole!r} ({error})') from None
    if len(decoded.encode('utf-8')) > CUSTOM_TAIL_MAX_BYTES:
        raise IdentifierError(f'{kind}: кастомный хвост длиннее {CUSTOM_TAIL_MAX_BYTES} байт: {whole!r}')


@dataclasses.dataclass(frozen=True, eq=False, slots=True)
class Identifier:
    """Абстрактный якорный идентификатор; равенство и хеш — по canonical-форме (`__eq__`/`__hash__` свои)."""

    value: str

    def __post_init__(self):
        if type(self) is Identifier:
            raise TypeError('Identifier абстрактен: создавай подтип по виду сущности (MessageId, ChunkId, …)')
        value = self.value
        kind = type(self).__name__
        if not isinstance(value, str):
            raise IdentifierError(f'{kind}: идентификатор — строка, получено {type(value).__name__}')
        if len(value) < MIN_LENGTH or not value.isascii():
            raise IdentifierError(f'{kind}: короче {MIN_LENGTH} символов или не ASCII: {value!r}')
        if value[0].isdigit() or not all(char.isalnum() or char == '_' for char in value):
            raise IdentifierError(f'{kind}: только латиница, цифры и «_», первый символ — не цифра: {value!r}')
        head, sep, tail = value.partition('__')
        if head != head.lower():
            # Штатная часть сравнивается без учёта регистра; хранится каноническая — строчная.
            head = head.lower()
            object.__setattr__(self, 'value', head + sep + tail)
        prefix = self._prefix()
        _validate_head(kind, prefix, head, value)
        if sep:
            _validate_custom(kind, tail, value)

    @classmethod
    def _prefix(cls):
        raise NotImplementedError

    @classmethod
    def generate(cls):
        """Новый идентификатор этого вида — единственная законная фабрика."""
        return cls(f'{cls._prefix()}_{_new_body()}')

    def __str__(self):
        return self.value

    def __repr__(self):
        return f'{type(self).__name__}({self.value!r})'

    def __eq__(self, other):
        return type(other) is type(self) and other.value == self.value

    def __hash__(self):
        return hash((type(self), self.value))


class MessageId(Identifier):
    __slots__ = ()

    @classmethod
    def _prefix(cls):
        return 'msg'


class ChunkId(Identifier):
    __slots__ = ()

    @classmethod
    def _prefix(cls):
        return 'chunk'


class AgentActivityId(Identifier):
    __slots__ = ()

    @classmethod
    def _prefix(cls):
        return 'agent'


class ToolActivityId(Identifier):
    __slots__ = ()

    @classmethod
    def _prefix(cls):
        return 'tool'


class RoomId(Identifier):
    __slots__ = ()

    @classmethod
    def _prefix(cls):
        return 'room'


class ModuleId(Identifier):
    __slots__ = ()

    @classmethod
    def _prefix(cls):
        return 'mod'


class EventId(Identifier):
    __slots__ = ()

    @classmethod
    def _prefix(cls):
        return 'evt'


#: Все виды по префиксу — для фабрики по виду и для проверок на границах.
KINDS = {kind._prefix(): kind for kind in (MessageId, ChunkId, AgentActivityId, ToolActivityId, RoomId, ModuleId, EventId)}


def new_id(kind):
    """Фабрика по виду: класс или его префикс (`'msg'`) → новый идентификатор."""
    if isinstance(kind, str):
        try:
            kind = KINDS[kind]
        except KeyError:
            raise IdentifierError(f'неизвестный вид идентификатора {kind!r}; известны: {", ".join(KINDS)}') from None
    if not (isinstance(kind, type) and issubclass(kind, Identifier) and kind is not Identifier):
        raise IdentifierError(f'вид идентификатора — подтип Identifier или его префикс, получено {kind!r}')
    return kind.generate()


def new_identifier_with_custom_tail(kind, author_text):
    """Штатный префикс + `__` + закодированный хвост автора; запреты и предел — отказом, не санацией."""
    if isinstance(kind, str):
        kind = KINDS.get(kind) or new_id(kind)
    encoded = _encode_tail(author_text)
    return kind(f'{kind._prefix()}_{_new_body()}__{encoded}')


def custom_tail(identifier):
    """Декодированная строка автора либо `None`, если хвоста нет."""
    head, sep, tail = identifier.value.partition('__')
    return _decode_tail(tail) if sep else None
