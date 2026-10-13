# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ленивый идентификатор сущности (чанк, сообщение; ТЗ 1.15ж, пакет 4.3): рождается при первом вопросе, ровно один.

Сторона без ядра идентификаторов не рождает (арх 078 §3.4): случайность — только актом ядра, поэтому сущность,
созданная без идентификатора, живёт без него, пока его не спросят там, где ядро есть. Рождение — вне замка (оно
зовёт атомарный акт, а у конвейера акта свои замки; под самым внутренним замком их брать нельзя), запись — под
коротким замком «проверил — записал»: кто проиграл, отдаёт идентификатор победителя, свой выбрасывает.
"""
from sync.base import holders_alive_sanity
from sync.locks import Lock

#: Один замок на процесс: удержание — сравнение и запись поля, без вызовов внутри.
_lock = Lock('entities.lazy_id', floor_check=False)


def lazy_identifier(entity, generate):
    """Идентификатор `entity._id`; нет — родить `generate()` и записать, если никто не успел раньше."""
    identifier = entity._id
    if identifier is not None:
        return identifier
    candidate = generate()
    with _lock.held(holders_alive_sanity(_lock)):
        identifier = entity._id
        if identifier is None:
            object.__setattr__(entity, '_id', candidate)      # разовый обход заморозки — кеш ленивого поля
            identifier = candidate
    return identifier
