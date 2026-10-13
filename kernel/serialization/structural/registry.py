# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Реестр видов структур и ошибки структурного слоя (заход 1.11а; `design_structural_serialization.md` §2).

Вид структуры — метка записи базового слоя плюс версия раскладки и пара «структура → запись» / «запись →
структура». Реестр — точка расширяемости: виды этого захода регистрируются при импорте пакета, виды снимков
(лента, активность, записи кадра) зарегистрирует заход 1.15 тем же вызовом, не трогая слой. Повторная метка —
отказ; незнакомая метка на чтении — ошибка с меткой, не тихий пропуск.
"""
import dataclasses

from sync.atomic import Atomic
from sync.collections_rw import ReadWriteDict


class StructureError(ValueError):
    """Общий предок ошибок структурного слоя."""


class StructureRegistryError(StructureError):
    """Метка вида уже занята или вид собран неверно."""


class UnknownStructureError(StructureError):
    """Запись с меткой, которой нет в реестре."""

    def __init__(self, label, where=None):
        self.label = label
        self.where = where
        place = f' (позиция {where})' if where is not None else ''
        super().__init__(f'вид структуры 0x{label:04x} не зарегистрирован{place}: читать запись нечем')


class StructureVersionError(StructureError):
    """Версия раскладки записи не совпадает с версией зарегистрированного вида."""


class DanglingBodyError(StructureError):
    """Чанк ссылается на запись тела, которой получатель не видел (арх 078 §3.4: висячая ссылка — ошибка)."""


class ForeignOwnFileError(StructureError):
    """Получатель с ядром встретил ссылку на собственный файл системы другого ядра (концепт 010: не источник)."""


class ForeignFileChangedError(StructureError):
    """Чужой файл изменился между укладкой и приёмом: передача не удалась, байты не выдаются."""


class DetachedBodyAbsentError(StructureError):
    """Чтение тела, которого в передаче нет: отложено снимком (запись тела формы `deferred`, 1.15б)."""


class DetachedBodyChangedError(StructureError):
    """Сторона без ядра: файл тела изменился до или во время чтения."""


class PackModesError(StructureError):
    """Режимы укладки противоречат друг другу или адресату."""


class PackNeedsAsyncError(StructureError):
    """Синхронная укладка или восстановление требует чтения файла: нужен асинхронный вариант."""


class ValueCycleError(StructureError):
    """Обход значения встретил кольцо ссылок: контейнер содержит сам себя (прямо или через другие)."""


class UnsupportedValueError(StructureError, TypeError):
    """Обход значения встретил объект, который не является ни значением базового слоя, ни сущностью с
    зарегистрированным видом."""


@dataclasses.dataclass(frozen=True, slots=True)
class StructureKind:
    """Вид структуры: метка, версия раскладки, укладчик и восстановитель (`fn(значение, контекст)`), при нужде —
    их асинхронные двойники (чтение тел из файлов); `entity_types` — классы сущностей, которые обход значений
    укладывает этим видом (по `isinstance`, через цепочку наследования); `children` — функция «сущность → её вложенные
    сущности» (чанки сообщения; сообщения ленты в 1.15), по которой обход считает повторы объектов внутри сущностей."""

    label: int
    version: int
    pack: object
    unpack: object
    pack_async: object = None
    unpack_async: object = None
    entity_types: tuple = ()
    children: object = None

    def __post_init__(self):
        if type(self.label) is not int or self.label < 0:
            raise StructureRegistryError(f'метка вида — неотрицательное целое, получено {self.label!r}')
        if type(self.version) is not int or self.version < 1:
            raise StructureRegistryError(f'версия раскладки вида — целое ≥ 1, получено {self.version!r}')
        for name in ('pack', 'unpack'):
            if not callable(getattr(self, name)):
                raise StructureRegistryError(f'{name} вида 0x{self.label:04x} — вызываемый объект')
        for name in ('pack_async', 'unpack_async'):
            value = getattr(self, name)
            if value is not None and not callable(value):
                raise StructureRegistryError(f'{name} вида 0x{self.label:04x} — вызываемый объект или None')
        if type(self.entity_types) is not tuple or not all(isinstance(item, type) for item in self.entity_types):
            raise StructureRegistryError(f'entity_types вида 0x{self.label:04x} — кортеж классов')
        if self.children is not None and not callable(self.children):
            raise StructureRegistryError(f'children вида 0x{self.label:04x} — вызываемый объект или None')


_KINDS = ReadWriteDict('serialization.structural.kinds')
#: Класс сущности → вид, которым обход значений её укладывает (точный класс; поиск идёт по цепочке наследования).
_ENTITY_KINDS = ReadWriteDict('serialization.structural.entity_kinds')


class StructureKindRegistration:
    """Ручка регистрации вида (ТЗ 1.15ж, пакет 6.19; вердикт 9.4): `close()` снимает вид и отпускает его классы
    сущностей, повтор — без эффекта; форма `with` — то же на выходе. Канонические виды ядра регистрируются при импорте
    своих пакетов и живут весь процесс — их ручки никто не закрывает."""

    __slots__ = ('_kind', '_open')

    def __init__(self, kind):
        self._kind = kind
        self._open = Atomic(1)

    @property
    def kind(self):
        return self._kind

    @property
    def is_open(self):
        return self._open.get() == 1

    def close(self):
        if self._open.compare_exchange(1, 0) != 1:
            return
        kind = self._kind
        # Пока ручка открыта, метка и классы — только её (занятое регистрация отвергает), поэтому снятие по ключу.
        for entity_type in kind.entity_types:
            _ENTITY_KINDS.try_remove(entity_type)
        _KINDS.try_remove(kind.label)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def kernel_register_structure_kind_non_atomic(kind):
    """Зарегистрировать вид; занятая метка — `StructureRegistryError` (вторых правд о раскладке не бывает). Вернуть
    ручку регистрации (`StructureKindRegistration`)."""
    if not isinstance(kind, StructureKind):
        raise TypeError(f'вид структуры — StructureKind, получено {type(kind).__name__}')
    for entity_type in kind.entity_types:
        if _ENTITY_KINDS.contains(entity_type):
            raise StructureRegistryError(f'класс сущности {entity_type.__name__} уже укладывается другим видом')
    if not _KINDS.try_add(kind.label, kind):
        raise StructureRegistryError(f'метка вида 0x{kind.label:04x} уже зарегистрирована')
    for entity_type in kind.entity_types:
        _ENTITY_KINDS.set(entity_type, kind)
    return StructureKindRegistration(kind)


def kernel_find_structure_kind_non_atomic(label):
    """Вид по метке либо `None` — не зарегистрирован (стиль «не нашёл»)."""
    found, kind = _KINDS.try_get(label)
    return kind if found else None


def kind_for_entity(value):
    """Вид, укладывающий сущность этого класса (или его предка), либо `None` — значение не сущность слоя."""
    for cls in type(value).__mro__:
        found, kind = _ENTITY_KINDS.try_get(cls)
        if found:
            return kind
    return None


def kind_of(record):
    """Вид по записи с проверкой версии; незнакомая метка или чужая версия — ошибка."""
    kind = kernel_find_structure_kind_non_atomic(record.label)
    if kind is None:
        raise UnknownStructureError(record.label)
    if not record.fields or record.fields[0] != kind.version:
        got = record.fields[0] if record.fields else None
        raise StructureVersionError(f'запись вида 0x{record.label:04x}: версия раскладки {got!r}, '
                                    f'зарегистрирована {kind.version} (прежние раскладки не читаются)')
    return kind
