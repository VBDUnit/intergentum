# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки менеджера активностей — диагностируемые, с именами (`general-coding` §4.6)."""


class ActivityError(Exception):
    """Общий предок ошибок менеджера активностей."""


class ActivityNotFoundError(ActivityError, KeyError):
    """Активности с таким идентификатором в реестре нет (или идентификатор не того типа)."""

    def __str__(self):
        return self.args[0] if self.args else ''


class MessageNotFoundError(ActivityError, KeyError):
    """Сообщения с таким идентификатором в ленте нет; для восходящего поиска — «не найдено»."""

    def __str__(self):
        return self.args[0] if self.args else ''


class RootActivityError(ActivityError, PermissionError):
    """Корневую активность комнаты (и саму комнату) обычным удалением не трогают — `kernel_delete_room_long_atomic`."""


class IsolationNotSupportedError(ActivityError, NotImplementedError):
    """Режим изоляции комнаты, который среда сейчас не умеет: процесс собран без конфигурации запуска (родить ребёнка
    нечем), контейнеры выключены или исполнителя контейнеров нет (030 §1, §4.3; ТЗ 1.14 §1 п.10, п.15)."""


class FeedRangeError(ActivityError, ValueError):
    """Диапазон ленты задан неверно: якорь исчез, порядок якорей обратный, индекс вне ленты."""


class ChunkNotFoundError(ActivityError, KeyError):
    """Чанк с таким идентификатором не найден в разрешённой области (лента + родословная в комнате)."""

    def __str__(self):
        return self.args[0] if self.args else ''


class MetaModeError(ActivityError, ValueError):
    """Режим меты при замене содержимого неизвестен, либо строгое слияние наткнулось на коллизию."""


class MessageGenerationMismatchError(ActivityError, ValueError):
    """Операция над существующим сообщением просила «если не менялось» (`expected_generation`), а поколение
    сообщения уже другое (040 §3): сообщение не тронуто, событий не было; `current_generation` — что сейчас."""

    def __init__(self, message, current_generation):
        super().__init__(message)
        self.current_generation = current_generation


class ActivityParamsError(ActivityError, TypeError):
    """Параметры создания активности не того класса или не проходят проверку на границе."""
