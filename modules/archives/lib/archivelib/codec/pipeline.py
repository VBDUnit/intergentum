# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.codec.pipeline — цепочка потоковых фильтров.

Декодирование члена — не один вызов, а цепочка:
    сырые байты → [расшифровка] → [инфляция] → [пост-фильтр] → данные
Каждый фильтр кормится порциями и отдаёт порции (не весь член разом), держит
организм и сам платит за свою работу: политика зарядов — в фильтре, механизм —
в организме. Pipeline склеивает фильтры; prepend ставит, например, шифр первым,
не трогая остальную цепочку.
"""

from ..veg import own_creature



class Filter:
    """Один шаг декодера. Потоковый: кормим порцией сжатого, получаем порцию
    результата (может быть пустой — фильтр буферизует внутри).
    """

    name = "filter"

    def __init__(self, creature=None):
        # организм, против которого фильтр заряжает свою работу; без него —
        # свой собственный (слой вооружён сам)
        self._creature = own_creature(creature)

    def feed(self, chunk):
        """Скормить порцию входных (сжатых/шифрованных) байт. Вернуть порцию
        выходных байт (bytes, возможно пустую)."""
        raise NotImplementedError

    def finish(self):
        """Слить остаток из внутреннего буфера в конце потока. Вернуть bytes.
        По умолчанию — пусто (фильтр без хвостового буфера)."""
        return b""

    @property
    def has_more(self):
        """Остался ли выход от уже скормленного входа (забирается feed(b"")).
        Фильтр, отдающий всё сразу, всегда отвечает False."""
        return False


class Passthrough(Filter):
    """Метод 'store' (без сжатия): байты идут как есть. Заряд — забота вызывающего
    потокового слоя, не самого фильтра: тут инфляции нет."""

    name = "store"

    def feed(self, chunk):
        return chunk


class Pipeline:
    """Упорядоченная цепочка фильтров. Тянет вход порциями сквозь все ступени.

    Порядок фиксирован семантикой формата: decrypt → inflate → post (BCJ/delta).
    Организм у каждого свой (или общий) — заряжается по мере прохождения данных.
    """

    __slots__ = ("_filters",)

    def __init__(self, filters=None):
        self._filters = list(filters) if filters else []

    def append(self, filt):
        """Добавить фильтр в конец цепочки (дальше от raw, ближе к plain)."""
        self._filters.append(filt)
        return self

    def prepend(self, filt):
        """Вставить фильтр в НАЧАЛО (ближе к raw). Так шифр становится первым
        шагом, не трогая уже собранную цепочку инфляции/пост-фильтров."""
        self._filters.insert(0, filt)
        return self

    def feed(self, chunk):
        """Прогнать порцию raw-байт через всю цепочку. Вернуть порцию plain."""
        data = chunk
        for filt in self._filters:
            data = filt.feed(data)
            while filt.has_more:
                data += filt.feed(b"")
            if not data:
                # ступень пока буферизует — ниже по цепочке отдавать нечего
                return b""
        return data

    def finish(self):
        """Завершить поток: слить хвосты всех ступеней по порядку."""
        # хвост первой ступени должен ещё пройти сквозь остальные — поэтому
        # прогоняем finish каждой через хвост цепочки
        out = bytearray()
        tail = b""
        for i, filt in enumerate(self._filters):
            data = filt.feed(tail) if tail else b""
            while filt.has_more:
                data += filt.feed(b"")
            data += filt.finish()
            tail = data
        out += tail
        return bytes(out)

    def __len__(self):
        return len(self._filters)
