# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
Иерархия исключений библиотеки виртуальных RAM-дисков.

Ключевой принцип — «различимая паника» (§28 канона вегетативки): вызывающий код
должен по типу исключения понимать, ОБО ЧТО он споткнулся, потому что реакция разная:

    - порча структуры ФС         -> FSCorruptionError   (битый FAT/BPB/директория)
    - вегетативное истощение     -> VegetativeExhaustionError (бомба: цикл/перемол/память)
    - нехватка ресурса-квоты     -> QuotaError
    - нехватка физической RAM    -> RAMError
    - невозможность залочить RAM  -> MemlockError
    - крипто/аутентичность       -> CryptoError / MacError / IntegrityError
    - проблемы shared_memory     -> RegionError
    - проблемы блокировок        -> LockError

Все наследуются от VBDiskError, чтобы `except VBDiskError` ловил всё «наше».
"""


class VBDiskError(Exception):
    """Базовое исключение библиотеки. Всё наше наследуется отсюда."""


# --- Порча данных/структуры (НЕ вегетативка и НЕ крипта) ---

class FSCorruptionError(VBDiskError):
    """Структура FAT32 не сходится: битый BPB/FSInfo, обрыв/петля цепочки,
    неверный номер кластера, несогласованная директорная запись и т.п."""


# --- Вегетативное истощение (бомба). Заполнится на Этапе 7. ---

class VegetativeExhaustionError(VBDiskError):
    """Базовое: операция выжгла бюджет существа. Подвиды — ниже."""


class SerotoninExhausted(VegetativeExhaustionError):
    """Кончился серотонин: зациклили / перемололи слишком много шагов."""


class CortisolExceeded(VegetativeExhaustionError):
    """Превышен кортизол: memory-бомба (заявленный/резидентный объём)."""


# --- Ресурсы ---

class QuotaError(VBDiskError):
    """Превышена квота менеджера: число дисков или суммарный/на-диск объём."""


class DiskFullError(VBDiskError):
    """На диске не осталось свободных кластеров. Штатное состояние (§28),
    не порча и не истощение — маппится в файловое 'нет места'."""


class RAMError(VBDiskError):
    """Недостаточно физической RAM под запрошенный диск."""


class MemlockError(VBDiskError):
    """Не удалось залочить память (mlock/VirtualLock): нет поддержки ОС или
    упёрлись в лимит (RLIMIT_MEMLOCK / working set / привилегии)."""


# --- Крипта и целостность ---

class CryptoError(VBDiskError):
    """Общая ошибка криптослоя (неизвестный backend, кривой ключ и т.п.)."""


class MacError(CryptoError):
    """Не сошёлся MAC при encrypt-then-MAC (дамп/метаданные/уровень-3)."""


class IntegrityError(VBDiskError):
    """Не сошёлся CRC живого кластера: 'кластер N побит' (случайная порча)."""


# --- Инфраструктура ---

class RegionError(VBDiskError):
    """Проблема с блоком shared_memory: создание/подключение/размер/формат."""


class LockError(VBDiskError):
    """Проблема с блокировкой: истёк конечный таймаут ожидания, нарушение протокола
    RW-лока, замок не найден по имени."""


class PreviousWriterDied(LockError):
    """Поднимается ДВЕРЬЮ хоста из acquire_read/acquire_write: прошлый держатель
    записи умер, не отпустив замок. На момент исключения замок уже свободен и НЕ
    захвачен текущим вызывающим. Прошлая запись могла оборваться посередине —
    либа помечает том подозрительным и проверяет его (см. VolumeSuspect)."""


class OperationCancelled(VBDiskError):
    """Длинную операцию (export_image/save_dump/check_volume/load_volume) отменил
    колбек прогресса (вернул True). Диск не изменён; частичный результат не отдаётся."""


class VolumeChanged(VBDiskError):
    """Длинная операция в режиме «без копии» (copy=False): том менялся между батчами
    чаще, чем разрешено перезапусков (retries). Консистентного результата нет."""


class VolumeGone(VBDiskError):
    """Владелец удалил диск (destroy): сегмент отвязан от имени, данные больше никто
    не увидит. Поднимается на следующей операции подключённого клиента и в attach
    (Windows держит сегмент, пока он открыт). Остаётся только close()."""


class OwnershipError(RegionError):
    """Операция владельца (destroy) из объекта, который не владелец диска, или
    become_owner(expected=…) проиграл гонку: владелец уже другой."""


class VolumeSuspect(VBDiskError):
    """Том подозрительный: прошлый писатель умер посреди записи (или проверка ещё
    не завершена / нашла повреждения). Атрибуты:
      state  — "pending" (проверка не завершена), "verified" (структура цела,
               см. warnings), "damaged" (найдены ошибки);
      report — словарь отчёта проверки (см. VirtualDisk.check_volume)."""

    def __init__(self, message, state="pending", report=None):
        super().__init__(message)
        self.state = state
        self.report = report or {}
