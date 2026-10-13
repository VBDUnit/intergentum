# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Идентичность мира (ТЗ 1.15ж, пакет 4.8; вердикт 2.11): лист без импортов ядра — его берут виды каналов, мировой
лок и снимки, не замыкая кольцо `channels → snapshots → world_lock → channels`."""
import typing


class WorldIdentity(typing.NamedTuple):
    """Идентичность мира (вердикт 2.11 к ТЗ 1.15ж; пакет 4.8): хранилище глобальных (имя сегмента, pid корня, жетон
    старта корня) и pid процесса. Внутри — этот тип (ключ таблицы маршрутов и словаря ответов, сравнение по частям,
    в том числе с кортежем тех же частей); на проводе и в нагрузках — текст `text`, обратно — `parse`."""

    segment: str
    root_pid: int
    root_token: int
    pid: int

    @property
    def text(self):
        return f'{self.segment}/{self.root_pid}/{self.root_token}/{self.pid}'

    @classmethod
    def parse(cls, text):
        """Из текста `сегмент/pid корня/жетон/pid`; разбор с конца — косая в имени сегмента цела."""
        parts = text.rsplit('/', 3)
        if len(parts) != 4 or not parts[0]:
            raise ValueError(f'идентичность мира — «сегмент/pid корня/жетон/pid», получено {text!r:.80}')
        try:
            return cls(parts[0], int(parts[1]), int(parts[2]), int(parts[3]))
        except ValueError:
            raise ValueError(f'идентичность мира — числа после имени сегмента, получено {text!r:.80}') from None


def check_world_identity(value, what):
    """Идентичность мира любой допустимой формы — `WorldIdentity`, текст провода, кортеж или список частей —
    в `WorldIdentity`; иное — `ValueError` с именем поля."""
    if type(value) is WorldIdentity:
        return value
    if isinstance(value, str):
        return WorldIdentity.parse(value)
    if not isinstance(value, (tuple, list)) or len(value) != 4:
        raise ValueError(f'{what} — идентичность мира из четырёх частей, получено {value!r:.60}')
    segment, root_pid, root_token, pid = value
    if not isinstance(segment, str) or not segment or any(isinstance(part, bool) or not isinstance(part, int)
                                                          for part in (root_pid, root_token, pid)):
        raise ValueError(f'{what} — (строка сегмента, три целых), получено {value!r:.60}')
    return WorldIdentity(segment, root_pid, root_token, pid)


__all__ = ['WorldIdentity', 'check_world_identity']
