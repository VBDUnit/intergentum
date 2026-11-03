# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""host — дверь хоста: единственный путь либы во внешний мир.

Либа сама не касается сети, диска, часов и потоков. Всё это делает «хозяин» через один
объект-дверь. Либа зовёт методы двери ПО ИМЕНАМ; наследовать `HostMethods` хозяину не
обязательно — это контракт с документацией, а не базовый класс.

    from html_to_md import host
    host.set_host(MyDoor())      # подставить свою дверь (одна на процесс)
    host.set_host(None)          # вернуться к двери по умолчанию (stdlib, host_default.py)

Дверь по умолчанию импортируется лениво — только из `get_host()`, когда своей двери не дали.

Общие правила для реализаций двери:

* Методы обязаны быть потокобезопасными, в том числе на сборке Python без GIL: дверь одна на
  процесс, либу могут звать из нескольких потоков.
* Ошибки транспорта — `OSError` и подклассы (`TimeoutError`, `ConnectionError`, …). Тело
  больше разрешённого — `FetchError(code="BODY_TOO_LARGE")` из `html_to_md`. Ответ сервера с
  кодом 4xx/5xx — НЕ исключение: это обычный ответ со `status`, решение о повторе и об ошибке
  принимает либа.
* Схемы адресов (`http`/`https`) и потолки проверяет либа ДО обращения к двери. Дверь, которая
  следует редиректам, обязана следовать только на `http`/`https` (либа дополнительно проверяет
  финальный адрес ответа).
* Распаковку `gzip`/`deflate` дверь НЕ делает: либа получает тело как пришло по проводу и
  распаковывает сама, с потолком на результат.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Sequence

__all__ = ["HostMethods", "HttpRequest", "HttpResponse", "HttpStream",
           "set_host", "get_host", "REQUIRED_METHODS"]


# ---------------------------------------------------------------- данные, которыми обмениваемся

@dataclass(frozen=True)
class HttpRequest:
    """Один GET-запрос для `http_get_many`."""
    url: str
    headers: tuple[tuple[str, str], ...] = ()
    timeout: float = 20.0
    max_bytes: int = 10 * 1024 * 1024


@dataclass
class HttpResponse:
    """Ответ целиком.

    final_url — адрес после всех редиректов; status — код ответа (в том числе 4xx/5xx);
    headers — пары (имя, значение) в порядке прихода, имена в исходном регистре; body — тело
    как пришло по проводу (без распаковки), не длиннее запрошенного `max_bytes`. Для ответов
    4xx/5xx тело может быть пустым."""
    final_url: str
    status: int
    headers: list[tuple[str, str]] = field(default_factory=list)
    body: bytes = b""


@dataclass
class HttpStream:
    """Открытый потоковый ответ: заголовок ответа + непрозрачная ручка для `http_read`."""
    final_url: str
    status: int
    headers: list[tuple[str, str]] = field(default_factory=list)
    handle: Any = None


# ---------------------------------------------------------------- контракт двери

class HostMethods:
    """Контракт двери. Каждый метод — заглушка с описанием того, что от него ждёт либа."""

    # --- сеть ------------------------------------------------------------------------------

    def http_get(self, url: str, *, headers: Sequence[tuple[str, str]], timeout: float,
                 max_bytes: int) -> HttpResponse:
        """GET целиком в память.

        Следует редиректам (только на http/https). Возвращает `HttpResponse` для ЛЮБОГО кода
        ответа. Тело длиннее `max_bytes` → `FetchError(code="BODY_TOO_LARGE")`; читать больше
        `max_bytes + 1` байт нельзя. Сбой соединения или таймаут → `OSError`."""
        raise NotImplementedError

    def http_get_many(self, requests: Sequence[HttpRequest], *, max_workers: int,
                      per_host_delay: float) -> list:
        """Пачка GET-запросов, как дверь сочтёт нужным (параллельно, в очереди — неважно).

        Возвращает список той же длины и в том же порядке: на месте каждого запроса либо
        `HttpResponse`, либо экземпляр исключения, которое бросил бы для него `http_get`
        (`OSError`, `FetchError`). Сам метод исключений по отдельным запросам не бросает.
        `max_workers` — верхняя граница одновременных запросов. `per_host_delay` — минимальный
        промежуток в секундах между НАЧАЛАМИ запросов к одному хосту (вежливость)."""
        raise NotImplementedError

    def http_open(self, url: str, *, headers: Sequence[tuple[str, str]],
                  timeout: float) -> HttpStream:
        """Открыть GET потоком. Возвращает `HttpStream` для любого кода ответа; ручку из него
        либа отдаёт в `http_read`/`http_close` и обязательно закрывает. Сбой — `OSError`."""
        raise NotImplementedError

    def http_read(self, handle: Any, size: int) -> bytes:
        """Следующий кусок тела, не длиннее `size`. Пустые байты — конец тела.
        Обрыв соединения посреди тела → `OSError`."""
        raise NotImplementedError

    def http_close(self, handle: Any) -> None:
        """Закрыть ручку. Повторное закрытие — не ошибка."""
        raise NotImplementedError

    # --- время -----------------------------------------------------------------------------

    def sleep(self, seconds: float) -> None:
        """Пауза перед повтором запроса / ради вежливости к хосту."""
        raise NotImplementedError

    def monotonic(self) -> float:
        """Монотонные часы в секундах (точка отсчёта произвольна)."""
        raise NotImplementedError

    # --- файлы (только режим «картинки на диск») ----------------------------------------------

    def join_path(self, *parts: str) -> str:
        """Склеить части пути по правилам ФС хозяина."""
        raise NotImplementedError

    def make_dirs(self, path: str) -> None:
        """Создать папку со всеми родителями; существующая папка — не ошибка."""
        raise NotImplementedError

    def write_file_atomic(self, path: str, data: bytes) -> str:
        """Записать файл атомарно (временное имя рядом + переименование поверх) и вернуть
        абсолютный путь записанного файла. При сбое временный файл не остаётся. Ошибка — OSError."""
        raise NotImplementedError


REQUIRED_METHODS: tuple[str, ...] = (
    "http_get", "http_get_many", "http_open", "http_read", "http_close",
    "sleep", "monotonic", "join_path", "make_dirs", "write_file_atomic",
)


# ---------------------------------------------------------------- подстановка двери

# Единственное изменяемое состояние уровня модуля во всей либе (разрешено письмом хоста).
_current: Optional[object] = None
_default: Optional[object] = None


def set_host(door: Optional[object]) -> None:
    """Подставить дверь хоста. `None` — вернуться к двери по умолчанию.

    Проверяется только наличие методов (по именам); дверь без нужного метода — TypeError
    сразу, а не посреди работы."""
    global _current
    if door is not None:
        missing = [m for m in REQUIRED_METHODS if not callable(getattr(door, m, None))]
        if missing:
            raise TypeError("дверь хоста без методов: " + ", ".join(missing))
    _current = door


def get_host() -> object:
    """Текущая дверь: подставленная хозяином, иначе дверь по умолчанию на stdlib."""
    door = _current
    if door is not None:
        return door
    global _default
    if _default is None:
        from .host_default import DefaultHost      # лениво: в системе этот файл не грузится
        _default = DefaultHost()
    return _default


def resolve(door: Optional[object]) -> object:
    """Явно переданная дверь (параметр конструктора) или текущая."""
    return door if door is not None else get_host()


def default_host(**transport_options) -> object:
    """Отдельный экземпляр двери по умолчанию со своими транспортными настройками
    (`cookie_jar=`, `ssl_context=`) — для обратной совместимости конструктора `Fetcher`."""
    from .host_default import DefaultHost
    return DefaultHost(**transport_options)


def headers_get(headers: Sequence[tuple[str, str]], name: str, default: str = "") -> str:
    """Первое значение заголовка без учёта регистра имени."""
    low = name.lower()
    for k, v in headers:
        if k.lower() == low:
            return v
    return default


__all__ += ["headers_get", "resolve", "default_host"]
