# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Декларативные предикаты поиска по лентам (арх 040 §3.2): структура «поле–условие–значение», не callable.

Атомарная операция под замком чужой код не исполняет (З-10); всё, что можно спросить о сообщении дёшево —
автор, ключ меты (есть / равен / числовое сравнение), вид сообщения (пустое, с бинарными чанками), чанк сообщения по
видимому имени или по части идентификатора — выражено данными. Условия сочетаются по «И». Полнотекстовый скан этим API
не выражается намеренно.
"""
import dataclasses
import numbers

from kernel.entities.identifiers import Identifier
from kernel.entities.message import ServiceAuthor
from kernel.lib.values import values_equal

COND_EXISTS = 'exists'
COND_EQUALS = 'equals'
COND_NOT_EQUALS = 'not_equals'
COND_GREATER = 'greater'
COND_GREATER_OR_EQUAL = 'greater_or_equal'
COND_LESS = 'less'
COND_LESS_OR_EQUAL = 'less_or_equal'
CONDITIONS = (COND_EXISTS, COND_EQUALS, COND_NOT_EQUALS, COND_GREATER, COND_GREATER_OR_EQUAL, COND_LESS,
              COND_LESS_OR_EQUAL)

KIND_EMPTY = 'empty'
KIND_NON_EMPTY = 'non_empty'
KIND_HAS_BINARY = 'has_binary'
KIND_TEXT_ONLY = 'text_only'
MESSAGE_KINDS = (KIND_EMPTY, KIND_NON_EMPTY, KIND_HAS_BINARY, KIND_TEXT_ONLY)

#: Условия по идентификатору чанка (решение владельца 03.11): строка идентификатора начинается / оканчивается /
#: содержит значение. Сравнение побайтное (идентификатор — ASCII, регистр значим).
ID_STARTS_WITH = 'starts_with'
ID_ENDS_WITH = 'ends_with'
ID_CONTAINS = 'contains'
ID_CONDITIONS = (ID_STARTS_WITH, ID_ENDS_WITH, ID_CONTAINS)


class _Any:
    __slots__ = ()

    def __repr__(self):
        return 'ANY'


#: «Автор любой» — отличимо от `None` («без автора»).
ANY = _Any()


class PredicateError(TypeError):
    """Предикат не декларативный (callable, чужой тип) или составлен с ошибкой."""


@dataclasses.dataclass(frozen=True, slots=True)
class MessagePredicate:
    """Условия по «И»: автор; ключ меты с условием и значением; вид сообщения; чанк сообщения — по видимому имени
    (`chunk_name`, целиком, побайтно — та форма «как имя файла», что видит модель) и/или по строке идентификатора
    (`chunk_id_condition` + `chunk_id_value`); оба чанковых условия — про один и тот же чанк (решение владельца 03.11:
    поиск вложения по имени вверх по родословной — дверью ядра, без своих обходов в модулях)."""

    author: object = ANY
    meta_key: str | None = None
    meta_condition: str = COND_EXISTS
    meta_value: object = None
    kind: str | None = None
    chunk_name: str | None = None
    chunk_id_condition: str = ID_CONTAINS
    chunk_id_value: str | None = None

    def __post_init__(self):
        if callable(self.author) or callable(self.meta_value):
            raise PredicateError('предикат поиска — данные, не callable: под замком ядра чужой код не исполняется')
        if self.author is not ANY and self.author is not None and not isinstance(self.author, (Identifier, ServiceAuthor)):
            raise PredicateError(f'автор в предикате — Identifier, ServiceAuthor, None или ANY, получено {self.author!r}')
        if self.meta_key is not None and (not isinstance(self.meta_key, str) or not self.meta_key):
            raise PredicateError('ключ меты в предикате — непустая строка')
        if self.meta_condition not in CONDITIONS:
            raise PredicateError(f'условие по мете — одно из {CONDITIONS}, получено {self.meta_condition!r}')
        if self.meta_condition != COND_EXISTS and self.meta_key is None:
            raise PredicateError('условие по значению меты без ключа бессмысленно')
        if self.kind is not None and self.kind not in MESSAGE_KINDS:
            raise PredicateError(f'вид сообщения — один из {MESSAGE_KINDS}, получено {self.kind!r}')
        if self.chunk_name is not None and (not isinstance(self.chunk_name, str) or not self.chunk_name):
            raise PredicateError('имя чанка в предикате — непустая строка')
        if self.chunk_id_condition not in ID_CONDITIONS:
            raise PredicateError(f'условие по идентификатору чанка — одно из {ID_CONDITIONS}, '
                                 f'получено {self.chunk_id_condition!r}')
        if self.chunk_id_value is not None and (not isinstance(self.chunk_id_value, str) or not self.chunk_id_value):
            raise PredicateError('значение для идентификатора чанка — непустая строка')
        if (self.author is ANY and self.meta_key is None and self.kind is None and self.chunk_name is None
                and self.chunk_id_value is None):
            raise PredicateError('пустой предикат совпадает со всем: назови хотя бы одно условие')

    def matches(self, message):
        """Проверка сообщения; читает мету с фильтром по идентичности вызывающего (снаружи не зовётся)."""
        if self.author is not ANY and message.author != self.author:
            return False
        if self.meta_key is not None:
            found, value = message.meta.find_visible(self.meta_key)
            if not found:
                return False
            if not _compare(self.meta_condition, value, self.meta_value):
                return False
        if self.kind is not None:
            chunks = message.chunks_non_atomic()
            if self.kind == KIND_EMPTY and chunks:
                return False
            if self.kind == KIND_NON_EMPTY and not chunks:
                return False
            has_binary = any(not hasattr(chunk, 'text') for chunk in chunks)
            if self.kind == KIND_HAS_BINARY and not has_binary:
                return False
            if self.kind == KIND_TEXT_ONLY and has_binary:
                return False
        if self.chunk_name is not None or self.chunk_id_value is not None:
            return self.matching_chunk(message) is not None
        return True

    def matching_chunk(self, message):
        """Первый чанк сообщения под чанковые условия (имя и идентификатор — у одного чанка) или `None`; без чанковых
        условий — `None`. Тот, кто нашёл сообщение поиском, берёт им сам чанк."""
        if self.chunk_name is None and self.chunk_id_value is None:
            return None
        for chunk in message.chunks_non_atomic():
            if self.chunk_name is not None and chunk.visible_name != self.chunk_name:
                continue
            if self.chunk_id_value is not None and not _id_matches(self.chunk_id_condition, chunk.id.value,
                                                                   self.chunk_id_value):
                continue
            return chunk
        return None


def _id_matches(condition, identifier, wanted):
    if condition == ID_STARTS_WITH:
        return identifier.startswith(wanted)
    if condition == ID_ENDS_WITH:
        return identifier.endswith(wanted)
    return wanted in identifier


def _compare(condition, value, wanted):
    if condition == COND_EXISTS:
        return True
    if condition == COND_EQUALS:
        return values_equal(value, wanted)                   # текст — без учёта регистра (концепт 040)
    if condition == COND_NOT_EQUALS:
        return not values_equal(value, wanted)
    if not isinstance(value, numbers.Number) or not isinstance(wanted, numbers.Number):
        return False
    if condition == COND_GREATER:
        return value > wanted
    if condition == COND_GREATER_OR_EQUAL:
        return value >= wanted
    if condition == COND_LESS:
        return value < wanted
    return value <= wanted


def check_predicate(predicate):
    if not isinstance(predicate, MessagePredicate):
        raise PredicateError(f'предикат поиска — MessagePredicate (декларативная структура), '
                             f'получено {type(predicate).__name__}')
    return predicate


@dataclasses.dataclass(frozen=True, slots=True)
class SearchOptions:
    """Опции восходящего поиска (арх 040 §3.2): пропустить стартовую; не выше стартовой (только её лента); не выше
    непосредственного эмиттера; направление по ленте; лимит просмотренных сообщений; отдавать снимки вместо живых
    ссылок."""

    skip_start: bool = False
    stop_at_start: bool = False
    stop_at_emitter: bool = False
    backwards: bool = True
    limit: int | None = None
    snapshot: bool = False

    def __post_init__(self):
        if self.limit is not None and (not isinstance(self.limit, int) or isinstance(self.limit, bool) or self.limit < 1):
            raise PredicateError(f'лимит просмотренных — целое ≥ 1 или None, получено {self.limit!r}')
        if self.stop_at_start and self.skip_start:
            raise PredicateError('stop_at_start вместе со skip_start не оставляет ни одной ленты')
