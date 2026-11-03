# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""host_default — дверь хоста по умолчанию на stdlib (urllib, os, time, потоки).

Здесь собрано всё касание внешнего мира, которое раньше жило в `_fetch.py` и `_images.py`.
Грузится лениво из `host.get_host()`, только если хозяин своей двери не подставил: либа
работает сама по себе в обычном Python и в тестах. Контракт методов — `host.HostMethods`.

Потокобезопасность: экземпляр не держит изменяемого состояния, кроме таблицы «последний запрос
к хосту» для вежливости в `http_get_many` (под замком; сон — вне замка) и необязательного
пользовательского CookieJar (CookieJar потокобезопасен сам).
"""
from __future__ import annotations

import http.client
import http.cookiejar
import os
import tempfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional, Sequence
from urllib.parse import urlparse

from ._contract import FetchError
from .host import HttpRequest, HttpResponse, HttpStream

_READ_CHUNK = 64 * 1024
_ERROR_BODY_CAP = 64 * 1024        # тело ответа 4xx/5xx читаем не больше этого (оно нам не нужно)


class _HttpOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """Редиректы только на http/https. Стандартный обработчик пускает и на ftp://."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        scheme = urlparse(newurl).scheme.lower()
        if scheme not in ("http", "https"):
            raise urllib.error.HTTPError(newurl, code, f"редирект на схему {scheme!r} запрещён",
                                         headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read_capped(fp, max_bytes: int) -> Optional[bytes]:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = fp.read(min(_READ_CHUNK, max_bytes + 1 - total))
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
        if total > max_bytes:
            return None
    return b"".join(chunks)


def _header_pairs(msg) -> list[tuple[str, str]]:
    if msg is None:
        return []
    try:
        return [(str(k), str(v)) for k, v in msg.items()]
    except AttributeError:
        return []


class DefaultHost:
    """Дверь на stdlib. Параметры конструктора — только транспортные настройки.

    cookie_jar — общий CookieJar для всех запросов этой двери; по умолчанию куки живут в
    пределах одного запроса (цепочки редиректов) и между запросами не переносятся.
    ssl_context — свой SSL-контекст для https."""

    def __init__(self, *, cookie_jar: Optional[http.cookiejar.CookieJar] = None,
                 ssl_context=None):
        self._cookie_jar = cookie_jar
        self._ssl_context = ssl_context
        self._host_lock = threading.Lock()
        self._host_next: dict[str, float] = {}     # хост -> самое раннее время следующего старта

    # ---------------------------------------------------------------- сеть

    def _opener(self):
        handlers: list = [_HttpOnlyRedirects()]
        if self._ssl_context is not None:
            handlers.append(urllib.request.HTTPSHandler(context=self._ssl_context))
        jar = self._cookie_jar if self._cookie_jar is not None else http.cookiejar.CookieJar()
        handlers.append(urllib.request.HTTPCookieProcessor(jar))
        return urllib.request.build_opener(*handlers)

    def _open(self, url: str, headers: Sequence[tuple[str, str]], timeout: float):
        """(resp, status, is_error). HTTPError — это ответ, а не исключение."""
        try:
            req = urllib.request.Request(url, headers=dict(headers))
            resp = self._opener().open(req, timeout=timeout)
            return resp, int(getattr(resp, "status", None) or 200), False
        except urllib.error.HTTPError as exc:
            return exc, int(exc.code), True
        except ValueError as exc:                    # urllib: «unknown url type» и т.п.
            raise OSError(f"bad url: {exc}") from exc
        except http.client.HTTPException as exc:     # BadStatusLine и родня — не OSError
            raise OSError(f"http protocol error: {exc!r}") from exc

    def http_get(self, url: str, *, headers: Sequence[tuple[str, str]], timeout: float,
                 max_bytes: int) -> HttpResponse:
        resp, status, is_error = self._open(url, headers, timeout)
        try:
            final_url = resp.geturl() if hasattr(resp, "geturl") else url
            hdrs = _header_pairs(getattr(resp, "headers", None))
            if is_error:
                try:
                    body = resp.read(_ERROR_BODY_CAP) or b""
                except OSError:
                    body = b""
                return HttpResponse(final_url=final_url or url, status=status, headers=hdrs,
                                    body=body)
            try:
                body = _read_capped(resp, max_bytes)
            except http.client.HTTPException as exc:   # IncompleteRead посреди тела
                raise OSError(f"обрыв тела: {exc!r}") from exc
            if body is None:
                raise FetchError(f"тело больше лимита {max_bytes} байт", url=url, status=0,
                                 code="BODY_TOO_LARGE")
            return HttpResponse(final_url=final_url or url, status=status, headers=hdrs,
                                body=body)
        finally:
            resp.close()

    def _wait_turn(self, url: str, per_host_delay: float) -> None:
        """Занять очередь к хосту под замком, спать — вне замка."""
        if per_host_delay <= 0:
            return
        host = urlparse(url).netloc or "unknown"
        with self._host_lock:
            now = time.monotonic()
            start = max(now, self._host_next.get(host, 0.0))
            self._host_next[host] = start + per_host_delay
        wait = start - now
        if wait > 0:
            time.sleep(wait)

    def http_get_many(self, requests: Sequence[HttpRequest], *, max_workers: int,
                      per_host_delay: float) -> list:
        def one(r: HttpRequest):
            self._wait_turn(r.url, per_host_delay)
            try:
                return self.http_get(r.url, headers=r.headers, timeout=r.timeout,
                                     max_bytes=r.max_bytes)
            except (OSError, FetchError) as exc:
                return exc

        reqs = list(requests)
        if not reqs:
            return []
        workers = max(1, min(int(max_workers), len(reqs)))
        if workers == 1:
            return [one(r) for r in reqs]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            return list(pool.map(one, reqs))

    def http_open(self, url: str, *, headers: Sequence[tuple[str, str]],
                  timeout: float) -> HttpStream:
        resp, status, _ = self._open(url, headers, timeout)
        final_url = resp.geturl() if hasattr(resp, "geturl") else url
        return HttpStream(final_url=final_url or url, status=status,
                          headers=_header_pairs(getattr(resp, "headers", None)), handle=resp)

    def http_read(self, handle: Any, size: int) -> bytes:
        try:
            return handle.read(size) or b""
        except http.client.HTTPException as exc:
            raise OSError(f"обрыв тела: {exc!r}") from exc

    def http_close(self, handle: Any) -> None:
        try:
            handle.close()
        except OSError:
            pass

    # ---------------------------------------------------------------- время

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)

    def monotonic(self) -> float:
        return time.monotonic()

    # ---------------------------------------------------------------- файлы

    def join_path(self, *parts: str) -> str:
        return os.path.join(*parts) if parts else ""

    def make_dirs(self, path: str) -> None:
        os.makedirs(path, exist_ok=True)

    def write_file_atomic(self, path: str, data: bytes) -> str:
        dest_dir = os.path.dirname(path) or "."
        os.makedirs(dest_dir, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(dir=dest_dir, suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp_path, path)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
        return os.path.abspath(path)


__all__ = ["DefaultHost"]
