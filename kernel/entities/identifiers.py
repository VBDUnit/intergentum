# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Якорные идентификаторы (арх 005 «Идентификатор», «Кастомный хвост»; навык `data-units` §3).

Идентификатор — строка и только строка: хранится, сравнивается и сериализуется строкой; обратно из неё
ничего не парсится, кроме проверки формата на границе создания. Формат:
`<префикс>_<сущ₁>_<ддччммссмс>_<3 знака base32>_<прил>_<сущ₂>` (`msg_cherry_1314223481_k9x_blue_orange`);
кастомный хвост — `…_<3 знака>__<base64url строки автора без «=»>` (модуль `base64` здесь узаконен линтером точечно). Генерация всегда строчными; сравнение штатной
части — casefold, хвоста — побайтное. Сортируемость строк по времени НЕ обещается.

`Identifier` — frozen dataclass с подтипами по виду сущности; `generate()` — classmethod-фабрика;
конструктор принимает готовую строку (вливание снимка) и проверяет её на границе. Никаких `kernel_*`
здесь нет намеренно: это тип-значение, а не операция ядра (постфиксы — у функций ядра, `000`).
"""
import base64
import dataclasses

from kernel import system_acts
from kernel.entities.random import process_random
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
#: Алфавит штатной части (до `__`): латиница, цифры, `_` (арх 005).
HEAD_ALPHABET = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_')
#: Алфавит закодированного кастомного хвоста (после `__`) — ровно алфавит base64url, которым его пишет `_encode_tail`:
#: латиница, цифры, `-`, `_` (арх 005: «в хвосте после `__` допустим ещё `-`»). Кодировщик и проверка формы — одна
#: правда: проверка не пропускает того, чего кодировщик не пишет, и не отвергает того, что он пишет.
TAIL_ALPHABET = HEAD_ALPHABET | frozenset('-')


class IdentifierError(ValueError):
    """Строка не является идентификатором ожидаемого вида — диагностируемая ошибка на границе создания."""


def _time_meat():
    """`ддччммссмс`: день + время до миллисекунды — «когда родился» при отладке (месяц и год выброшены)."""
    now = system_acts.local_datetime()
    return f'{now.day:02d}{now.hour:02d}{now.minute:02d}{now.second:02d}{now.microsecond // 1000:02d}'[:10]


def _base32_tail():
    generator = process_random()
    return ''.join(BASE32_ALPHABET[generator.next_below(len(BASE32_ALPHABET))] for _ in range(BASE32_LENGTH))


def _new_body():
    """Штатное тело без префикса: сущ₁ + мясо + прил + сущ₂; `__` не производит по построению."""
    generator = process_random()
    noun1 = NOUNS[generator.next_below(len(NOUNS))]
    adjective = ADJECTIVES[generator.next_below(len(ADJECTIVES))]
    noun2 = NOUNS[generator.next_below(len(NOUNS))]
    return f'{noun1}_{_time_meat()}_{_base32_tail()}_{adjective}_{noun2}'


def _encode_tail(text):
    if not isinstance(text, str) or not text:
        raise ValueError('кастомный хвост — непустая строка')
    if '__' in text:
        raise ValueError(f'кастомный хвост не может содержать «__»: {text!r}')
    if text.strip('.') == '':
        # Точка внутри хвоста законна (`a.tar` + расширение `gz`, `v1.2` + `txt`): расширение — отдельное поле чанка,
        # потребитель отрезает его по последней точке. Хвост из одних точек — это `.` и `..` путей, не имя.
        raise ValueError(f'кастомный хвост из одних точек — не имя: {text!r}')
    for char in text:
        if char in CUSTOM_TAIL_FORBIDDEN or ord(char) < 32 or char == '\x7f':
            raise ValueError(f'символ {char!r} недопустим в именах файлов — кастомный хвост отвергнут: {text!r}')
    raw = text.encode('utf-8')
    if len(raw) > CUSTOM_TAIL_MAX_BYTES:
        raise ValueError(f'кастомный хвост длиннее {CUSTOM_TAIL_MAX_BYTES} байт UTF-8: {len(raw)}')
    return base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')


def _decode_tail(encoded):
    """base64url без `=` → строка автора; чужие знаки, битая длина и не та запись, что дал бы `_encode_tail` для той
    же строки (лишние биты в последнем знаке), — `ValueError`: у одного имени одна запись, иначе побайтное сравнение
    хвостов назвало бы одно имя двумя."""
    if any(char not in TAIL_ALPHABET for char in encoded):
        raise ValueError('в закодированном хвосте знак вне алфавита base64url')
    if len(encoded) % 4 == 1:
        raise ValueError('длина закодированного хвоста не может давать остаток 1 от четырёх')
    decoded = base64.urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4)).decode('utf-8')
    if base64.urlsafe_b64encode(decoded.encode('utf-8')).decode('ascii').rstrip('=') != encoded:
        raise ValueError('закодированный хвост — не та запись, что даёт кодировщик для той же строки')
    return decoded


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
        head, sep, tail = value.partition('__')
        if value[0].isdigit() or any(char not in HEAD_ALPHABET for char in head):
            raise IdentifierError(f'{kind}: только латиница, цифры и «_», первый символ — не цифра: {value!r}')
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

    # --- разбор текста (заход К-3 ТЗ 2.6; вердикт В14: разбор — на типе, как `str(x)` обратно, двери ядра нет) ---

    @classmethod
    def parse(cls, text, *, expected=None):
        """Текст → идентификатор. На базовом типе подтип выбирается по префиксу (`msg_…` → `MessageId`); на подтипе
        ожидается он сам. `expected` — подтип либо кортеж подтипов, которые годятся (у тула ожидания — три вида
        активностей): вид не тот — `IdentifierError`, называющая и полученный вид, и ожидаемые («это id сообщения, а
        не активности»). Не строка, неизвестный префикс, не каноническая форма — `IdentifierError`. Пробелы вокруг не
        срезаются: разбор — не санация, лишнее — отказ."""
        allowed = _expected_kinds(cls, expected)
        if not isinstance(text, str):
            raise IdentifierError(f'идентификатор — строка, получено {type(text).__name__}')
        prefix = text.partition('_')[0].lower()
        kind = KINDS.get(prefix)
        if kind is None:
            raise IdentifierError(f'неизвестный вид идентификатора «{prefix}» в {text!r}; известны: {", ".join(KINDS)}')
        if allowed is not None and kind not in allowed:
            wanted = ', '.join(f'«{k._prefix()}» ({k.__name__})' for k in allowed)
            raise IdentifierError(f'{text!r} — идентификатор вида «{prefix}» ({kind.__name__}), ожидался вид {wanted}')
        return kind(text)

    @classmethod
    def try_parse(cls, text, *, expected=None):
        """`(True, идентификатор)` либо `(False, None)` — без исключений по тексту; неверный `expected` — `TypeError`
        (ошибка вызывающего, не текста)."""
        _expected_kinds(cls, expected)
        try:
            return True, cls.parse(text, expected=expected)
        except IdentifierError:
            return False, None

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


def _expected_kinds(cls, expected):
    """Допустимые подтипы разбора: `expected` (подтип или кортеж подтипов) либо сам подтип, с которого звали; на базовом
    `Identifier` без `expected` — любой (`None`)."""
    if expected is None:
        return None if cls is Identifier else (cls,)
    kinds = expected if isinstance(expected, tuple) else (expected,)
    for kind in kinds:
        if not (isinstance(kind, type) and issubclass(kind, Identifier) and kind is not Identifier):
            raise TypeError(f'expected — подтип Identifier или кортеж подтипов, получено {kind!r}')
    return kinds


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
        try:
            kind = KINDS[kind]
        except KeyError:
            raise IdentifierError(f'неизвестный вид идентификатора {kind!r}; известны: {", ".join(KINDS)}') from None
    encoded = _encode_tail(author_text)
    return kind(f'{kind._prefix()}_{_new_body()}__{encoded}')


def check_custom_tail(text):
    """Годится ли строка автора хвостом идентификатора (те же правила, что у `new_identifier_with_custom_tail`) →
    та же строка; нет — `ValueError` с причиной. Для проверки на границе — до операции, которая родит идентификатор."""
    _encode_tail(text)
    return text


def custom_tail(identifier):
    """Декодированная строка автора либо `None`, если хвоста нет."""
    head, sep, tail = identifier.value.partition('__')
    return _decode_tail(tail) if sep else None
