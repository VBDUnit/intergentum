# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Примерная оценка числа токенов в тексте (ТЗ 1.11г §1 п.28, §2.7; исследование
`docs_ru/dev/research/token_estimation_research.md`) — чистые классы и функции без побочных эффектов.

Метод оценки отделён от того, кто считает: `TextTokenEstimator` — базовый класс («текст → примерное число токенов»),
`CharClassTokenEstimator` — первая реализация по классам символов. Захотим точнее — новый класс за тем же интерфейсом,
снаружи ничего не меняется.

Реализация по классам символов: текст приводится к NFC; делится на серии пробелов и «слова» без пробелов; у слова
сначала проверяются детекторы мусора (адрес URL, hex/UUID, base64-подобный шум — у них свой коэффициент на символ),
затем оно разбирается на серии букв одной письменности, серии цифр, знаки и эмодзи-кластеры. Латинские слова стоят по
длине (короткое — один токен), кириллица, деванагари, арабский, иврит, иероглифы, кана, хангыль — по коэффициенту на
символ, числа — группами, неизвестные письменности — по байтам UTF-8. Одиночный пробел прилипает к слову и не стоит.

Коэффициенты — профиль (`TokenProfile`), набор чисел, а не код. Умолчание — эталон o200k, в котором сходятся
токенизаторы OpenAI, Llama, Qwen, DeepSeek, Mistral и Gemma (±5% на английском). Ядро не знает о моделях: какой профиль
взять под конкретную модель и как докалибровать его по фактическому расходу — дело модуля инференса. Две оценки:
точечная и верхняя граница (с запасом профиля) — для вопросов «влезет ли».
"""
import dataclasses
import math
import re
import unicodedata

#: Детекторы мусора — статичные шаблоны кода (регулярка `re` законна для статичных шаблонов).
_URL = re.compile(r'(?:[A-Za-z][A-Za-z0-9+.-]*://|www\.)\S+')
_HEX = re.compile(r'[0-9A-Fa-f-]{8,}')
_BASE64 = re.compile(r'[A-Za-z0-9+/=_-]{16,}')
_SPACES = re.compile(r'\s+|\S+')

#: Соединители эмодзи-кластера: ZWJ, селектор варианта VS16, модификаторы тона кожи.
_ZWJ = 0x200D
_VS16 = 0xFE0F
_SKIN_TONES = range(0x1F3FB, 0x1F400)

LATIN = 'latin'
CYRILLIC = 'cyrillic'
GREEK = 'greek'
HAN = 'han'
KANA = 'kana'
HANGUL = 'hangul'
INDIC = 'indic'
ARABIC = 'arabic'
OTHER = 'other'


@dataclasses.dataclass(frozen=True, slots=True)
class TokenProfile:
    """Профиль коэффициентов оценщика по классам символов (токенов на единицу)."""

    name: str
    #: Латинское слово до этой длины — один токен; дальше — ещё токен на каждые `latin_chars_per_token` букв.
    latin_word_chars: int = 7
    latin_chars_per_token: float = 4.5
    #: Множитель латинского слова с диакритикой (немецкий, французский, польский…).
    latin_diacritic_factor: float = 1.15
    cyrillic: float = 0.27
    greek: float = 0.30
    han: float = 0.70
    kana: float = 0.75
    hangul: float = 0.60
    indic: float = 0.32
    arabic: float = 0.30
    #: Цифр на токен в серии: 3 у токенизаторов линии tiktoken, 1 — у поцифровых.
    digits_per_token: int = 3
    punctuation: float = 0.8
    #: Серия из двух и более пробелов — токен, и ещё токен на каждые столько пробелов.
    space_run_chars_per_token: int = 16
    newline: float = 1.0
    hex: float = 0.5
    base64: float = 0.65
    url: float = 0.35
    emoji: float = 1.5
    emoji_joiner: float = 1.0
    #: Неизвестные письменности — на байт UTF-8.
    other_per_utf8_byte: float = 0.5
    #: Запас верхней границы над точечной оценкой.
    upper_margin: float = 0.15

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name:
            raise ValueError('имя профиля — непустая строка')
        for field in dataclasses.fields(self):
            if field.name == 'name':
                continue
            value = getattr(self, field.name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise ValueError(f'коэффициент профиля «{self.name}» {field.name} — число ≥ 0, получено {value!r}')
        for positive in ('latin_word_chars', 'latin_chars_per_token', 'digits_per_token', 'space_run_chars_per_token'):
            if getattr(self, positive) <= 0:
                raise ValueError(f'коэффициент профиля «{self.name}» {positive} — положительный')

    @classmethod
    def derive(cls, base, *, name, **changes):
        """Новый профиль из существующего с изменёнными коэффициентами."""
        return dataclasses.replace(base, name=name, **changes)


#: Эталонный профиль (o200k_base).
O200K = TokenProfile(name='o200k')


class TextTokenEstimator:
    """Базовый класс оценщика: `estimate(текст) → int`, `upper_bound(текст) → int` (не меньше оценки)."""

    def estimate(self, text):
        raise NotImplementedError

    def upper_bound(self, text):
        return self.estimate(text)

    @property
    def cache_key(self):
        """Чем оценщик различается в ключе кеша токенов чанка (арх 043 §7: «ключ различает оценщика»). По умолчанию —
        сам экземпляр: два разных оценщика никогда не делят число; оценщик с настройками-значением (профилем)
        переопределяет ключ, чтобы равные делили кеш (ТЗ 1.15ж, пакет 4.13: MM-09а)."""
        return self


def _script(code):
    if code < 0x250 or 0x1E00 <= code < 0x1F00:
        return LATIN
    if 0x370 <= code < 0x400 or 0x1F00 <= code < 0x2000:
        return GREEK
    if 0x400 <= code < 0x530:
        return CYRILLIC
    if 0x590 <= code < 0x800 or 0xFB1D <= code < 0xFE00:
        return ARABIC
    if 0x900 <= code < 0xE00:
        return INDIC
    if 0x3040 <= code < 0x3100 or 0x31F0 <= code < 0x3200:
        return KANA
    if 0x1100 <= code < 0x1200 or 0xAC00 <= code < 0xD7B0 or 0x3130 <= code < 0x3190:
        return HANGUL
    if 0x3400 <= code < 0xA000 or 0xF900 <= code < 0xFB00 or 0x20000 <= code < 0x31350:
        return HAN
    return OTHER


def _is_emoji(code):
    return 0x1F000 <= code < 0x20000 or 0x2600 <= code < 0x27C0 or 0x2B00 <= code < 0x2C00


class CharClassTokenEstimator(TextTokenEstimator):
    """Оценщик по классам символов с профилем коэффициентов (умолчание — `O200K`)."""

    __slots__ = ('_profile',)

    def __init__(self, profile=O200K):
        if not isinstance(profile, TokenProfile):
            raise TypeError(f'профиль оценщика — TokenProfile, получено {type(profile).__name__}')
        self._profile = profile

    @property
    def profile(self):
        return self._profile

    @property
    def cache_key(self):
        """Класс и профиль целиком (неизменяемый, хешируемый): одно имя профиля с разными коэффициентами — разные
        ключи, равные профили — один."""
        return (type(self), self._profile)

    def estimate(self, text):
        return math.ceil(self._total(text))

    def upper_bound(self, text):
        total = self._total(text)
        return max(math.ceil(total), math.ceil(total * (1 + self._profile.upper_margin)))

    # --- разбор ---

    def _total(self, text):
        if not isinstance(text, str):
            raise TypeError(f'оценщик токенов считает текст, получено {type(text).__name__}')
        total = 0.0
        for match in _SPACES.finditer(unicodedata.normalize('NFC', text)):
            piece = match.group()
            total += self._spaces(piece) if piece[0].isspace() else self._word(piece)
        return total

    def _spaces(self, run):
        profile = self._profile
        if '\n' in run or '\r' in run:
            return profile.newline
        if len(run) == 1:
            return 0.0
        return 1 + len(run) // profile.space_run_chars_per_token

    def _word(self, word):
        profile = self._profile
        if _URL.fullmatch(word):
            return len(word) * profile.url
        if (_HEX.fullmatch(word) and any(char.isdigit() for char in word)
                and any(char in 'abcdefABCDEF' for char in word)):    # одни цифры — число, не hex
            return len(word) * profile.hex
        if (_BASE64.fullmatch(word) and any(char.isdigit() or char in '+/=' for char in word)
                and any(char.isupper() for char in word) and any(char.islower() for char in word)):
            return len(word) * profile.base64
        return self._segments(word)

    def _segments(self, word):
        profile = self._profile
        total = 0.0
        index = 0
        size = len(word)
        while index < size:
            char = word[index]
            code = ord(char)
            category = unicodedata.category(char)
            if code == _ZWJ or code == _VS16 or code in _SKIN_TONES:
                total += profile.emoji_joiner
                index += 1
            elif _is_emoji(code):
                total += profile.emoji
                index += 1
            elif category == 'Nd':
                end = index
                while end < size and unicodedata.category(word[end]) == 'Nd':
                    end += 1
                total += math.ceil((end - index) / profile.digits_per_token)
                index = end
            elif category[0] == 'L':
                script = _script(code)
                end = index + 1
                while end < size:
                    following = unicodedata.category(word[end])
                    if following[0] == 'M' or (following[0] == 'L' and _script(ord(word[end])) == script):
                        end += 1
                    else:
                        break
                total += self._letters(word[index:end], script)
                index = end
            else:
                total += profile.punctuation if category[0] in 'PSM' else profile.other_per_utf8_byte * len(
                    char.encode('utf-8'))
                index += 1
        return total

    def _letters(self, run, script):
        profile = self._profile
        if script == LATIN:
            cost = 1 + max(0, math.ceil((len(run) - profile.latin_word_chars) / profile.latin_chars_per_token))
            return cost * profile.latin_diacritic_factor if not run.isascii() else float(cost)
        per_char = {CYRILLIC: profile.cyrillic, GREEK: profile.greek, HAN: profile.han, KANA: profile.kana,
                    HANGUL: profile.hangul, INDIC: profile.indic, ARABIC: profile.arabic}.get(script)
        if per_char is not None:
            return len(run) * per_char
        return len(run.encode('utf-8')) * profile.other_per_utf8_byte


#: Оценщик токенов текста по умолчанию — один на систему: им считают функции токенов менеджера мультимодальности и
#: стоковый анализатор `analyzer_text_tokens` (концепт 043: «тем же оценщиком»; ТЗ 1.15ж, пакет 4.13: MM-11).
DEFAULT_ESTIMATOR = CharClassTokenEstimator()
