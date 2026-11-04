# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""_fetch — опциональный HTTP-загрузчик страниц (doc 03 Часть B, слой L2a).

Сам в сеть не ходит: каждый запрос — через дверь хоста (`host.py`). Здесь — правила либы:
какие схемы можно, сколько раз повторять, сколько ждать, как распаковать тело и с каким
потолком. Тело и все промежуточные данные живут только в памяти.

Политика (doc 03 §B):
- только http/https — и для запрошенного адреса, и для финального после редиректов (S1);
- заголовки desktop-Chrome UA + суффикс html_to_md/<ver>; Accept-Language ru/en; без brotli;
- повторы: сбой соединения (OSError от двери) и коды {429,500,502,503}; backoff 0.5*2^n,
  Retry-After в секундах (≤120); прочие не-2xx — сразу FetchError(status);
- тело > max_bytes — FetchError(code='BODY_TOO_LARGE'), не повторяется;
- распаковка gzip/deflate по Content-Encoding с потолком на РАСПАКОВАННЫЙ размер = max_bytes
  (S2: защита от бомбы); битое сжатие → тело как есть + BROKEN_COMPRESSION;
- charset из заголовка — разбором через email.message (без cgi).
- Fetcher не хранит изменяемого состояния → потокобезопасен (если потокобезопасна дверь).
- robots.txt НЕ соблюдаем (внутренний инструмент агента; doc 03 §B).
"""
from __future__ import annotations

import email.message
import zlib
from dataclasses import dataclass, field
from typing import Callable, Optional, Sequence
from urllib.parse import urlparse

from . import host as _host
from ._contract import FetchError, Warning
from ._version import LIB_VERSION

DEFAULT_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 html_to_md/" + LIB_VERSION)

ALLOWED_SCHEMES = frozenset({"http", "https"})
_RETRY_STATUSES = frozenset({429, 500, 502, 503})
_CHUNK = 64 * 1024


@dataclass
class RawDoc:
    """Скачанный документ. Совместим с контрактным RawDocProto (+headers/warnings сверху)."""
    url: str
    final_url: str
    status: int
    headers: email.message.Message
    body: bytes
    encoding_hint: Optional[str] = None
    warnings: list[Warning] = field(default_factory=list)


# ---------------------------------------------------------------- чистые хелперы (тестируются offline)

def check_scheme(url: str) -> None:
    """S1: только http/https. Иначе FetchError(code='UNSUPPORTED_SCHEME') — до любой сети."""
    try:
        scheme = urlparse(url).scheme.lower()
    except ValueError:
        scheme = ""
    if scheme not in ALLOWED_SCHEMES:
        raise FetchError(f"схема не поддерживается: {url[:60]!r}", url=url, status=0,
                         code="UNSUPPORTED_SCHEME")


def headers_to_message(pairs: Sequence[tuple[str, str]]) -> email.message.Message:
    """Пары (имя, значение) от двери → email.message.Message (повторы имён сохраняются)."""
    m = email.message.Message()
    for k, v in pairs:
        m[k] = v
    return m


def parse_header_charset(headers_or_value, default: Optional[str] = None) -> Optional[str]:
    """charset из email.message.Message (по header'у Content-Type) или из строки-значения.

    Версионно-независимый разбор (doc 03 §B): без удалённого cgi.parse_header."""
    if isinstance(headers_or_value, email.message.Message):
        cs = headers_or_value.get_content_charset()
        if cs:
            return cs.strip().lower() or default
        hv = headers_or_value.get("Content-Type", "")
        m = email.message.Message()
        m["Content-Type"] = hv
        cs = m.get_content_charset()
        return cs.strip().lower() if cs else default
    if isinstance(headers_or_value, str):
        m = email.message.Message()
        m["Content-Type"] = headers_or_value
        cs = m.get_content_charset()
        if not cs:                     # голое имя кодировки не валидный content-type — fallback regex
            from ._patterns import CHARSET_PARAM_RE
            mm = CHARSET_PARAM_RE.search(headers_or_value)
            cs = mm.group(1) if mm else None
        return cs.strip().lower() if cs else default
    return default


class _Broken(Exception):
    """Внутренний сигнал «сжатие битое» (не путать с превышением потолка)."""


def _too_large(cap: int) -> FetchError:
    return FetchError(f"распакованное тело больше лимита {cap} байт", status=0,
                      code="BODY_TOO_LARGE")


def _inflate(data: bytes, wbits: int, cap: Optional[int], *, multi_member: bool) -> bytes:
    """Потоковая распаковка с потолком на выход. Превышение → FetchError(BODY_TOO_LARGE);
    битый/обрезанный поток → _Broken. multi_member — склеенные gzip-члены (как gzip.decompress)."""
    out: list[bytes] = []
    total = 0
    buf = data
    first = True
    while first or buf:
        first = False
        d = zlib.decompressobj(wbits)
        rest = buf
        try:
            while True:
                limit = 0 if cap is None else cap + 1 - total
                piece = d.decompress(rest, limit)
                total += len(piece)
                if cap is not None and total > cap:
                    raise _too_large(cap)
                out.append(piece)
                rest = d.unconsumed_tail
                if d.eof or not rest:
                    break
            if not d.eof:
                tail = d.flush()
                total += len(tail)
                if cap is not None and total > cap:
                    raise _too_large(cap)
                out.append(tail)
                if not d.eof:
                    raise _Broken("поток сжатия оборван")
        except zlib.error as exc:
            raise _Broken(str(exc)) from None
        buf = d.unused_data
        if not multi_member or not buf.strip(b"\0"):
            break
        if buf[:2] != b"\x1f\x8b":
            raise _Broken("мусор после gzip-члена")
    return b"".join(out)


def _gunzip(data: bytes, cap: Optional[int]) -> bytes:
    return _inflate(data, 16 + zlib.MAX_WBITS, cap, multi_member=True)


def decompress_body(data: bytes, content_encoding: Optional[str],
                    out_cap: Optional[int] = None) -> tuple[bytes, list[Warning]]:
    """Распаковка по Content-Encoding (doc 03 §B) с потолком `out_cap` на результат (S2).

    Битое сжатие → тело как есть + warning BROKEN_COMPRESSION. Превышение потолка —
    FetchError(code='BODY_TOO_LARGE') (это не «битое», а отказ)."""
    warnings: list[Warning] = []
    ce = (content_encoding or "").lower().strip()
    looks_gzip = data[:2] == b"\x1f\x8b"
    if ce in ("gzip", "x-gzip"):
        try:
            return _gunzip(data, out_cap), warnings
        except _Broken as exc:
            warnings.append(Warning("BROKEN_COMPRESSION", f"gzip: {exc}"))
            return data, warnings
    if ce == "deflate":
        # серверы путают raw-deflate и zlib-wrapped; пробуем оба (doc §B + практичность)
        for wbits in (-zlib.MAX_WBITS, zlib.MAX_WBITS):
            try:
                return _inflate(data, wbits, out_cap, multi_member=False), warnings
            except _Broken:
                continue
        if looks_gzip:                                 # соврали про encoding — magic решает
            return _gunzip_or_raw(data, out_cap), warnings
        warnings.append(Warning("BROKEN_COMPRESSION", "deflate не распаковался; тело как есть"))
        return data, warnings
    if ce and ce != "identity":
        # br мы не запрашиваем (в stdlib нет); прочее неизвестное — оставляем сырьё
        warnings.append(Warning("BROKEN_COMPRESSION", f"unsupported Content-Encoding: {ce}"))
        return data, warnings
    if looks_gzip and not ce:                          # сервер жамкает без заголовка (частая болячка)
        return _gunzip_or_raw(data, out_cap), warnings
    return data, warnings


def _gunzip_or_raw(data: bytes, cap: Optional[int]) -> bytes:
    try:
        return _gunzip(data, cap)
    except _Broken:
        return data


def read_capped(fp, max_bytes: int) -> Optional[bytes]:
    """Чтение порциями из файлоподобного объекта с лимитом; None — превышен лимит."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = fp.read(min(_CHUNK, max_bytes + 1 - total))
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
        if total > max_bytes:
            return None
    return b"".join(chunks)


def retry_after_seconds(headers: Sequence[tuple[str, str]], default: float) -> float:
    """Retry-After в секундах (0..120); HTTP-date не парсим (doc §B) — тогда default."""
    hv = _host.headers_get(headers, "Retry-After", "")
    try:
        secs = float(str(hv).strip())
    except (TypeError, ValueError):
        return default
    return secs if 0.0 <= secs <= 120.0 else default


# ---------------------------------------------------------------- Fetcher

class Fetcher:
    """HTTP-гет HTML в память через дверь хоста.

    host — своя дверь для этого загрузчика (иначе текущая из `host.get_host()`).
    cookie_jar / ssl_context — совместимость со старым API: создают отдельную дверь по
    умолчанию с этими настройками (несовместимо с `host=`).
    sleep_func — совместимость: пауза перед повтором (по умолчанию `door.sleep`)."""

    def __init__(self, *, timeout: float = 20.0, retries: int = 2, backoff_base: float = 0.5,
                 max_bytes: int = 10 * 1024 * 1024, user_agent: str = DEFAULT_UA,
                 cookie_jar=None, ssl_context=None,
                 sleep_func: Optional[Callable[[float], None]] = None,
                 host: Optional[object] = None):
        self.timeout = timeout
        self.retries = retries
        self.backoff_base = backoff_base
        self.max_bytes = max_bytes
        self.user_agent = user_agent
        self._sleep_func = sleep_func
        if cookie_jar is not None or ssl_context is not None:
            if host is not None:
                raise ValueError("cookie_jar/ssl_context — настройки двери по умолчанию; "
                                 "со своей дверью (host=) их задаёт она")
            host = _host.default_host(cookie_jar=cookie_jar, ssl_context=ssl_context)
        self._door = host

    def _headers(self) -> tuple[tuple[str, str], ...]:
        return (
            ("User-Agent", self.user_agent),
            ("Accept", "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.5"),
            ("Accept-Language", "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7"),
            ("Accept-Encoding", "gzip, deflate"),     # brotli в stdlib нет — не объявляем
        )

    def get(self, url: str) -> RawDoc:
        check_scheme(url)
        door = _host.resolve(self._door)
        sleep = self._sleep_func or door.sleep
        headers = self._headers()
        last_err: Optional[BaseException] = None
        last_status = 0
        for attempt in range(self.retries + 1):
            backoff = self.backoff_base * (2 ** attempt)
            try:
                resp = door.http_get(url, headers=headers, timeout=self.timeout,
                                     max_bytes=self.max_bytes)
            except FetchError as exc:                  # лимит тела — не сеть, не ретраим
                if not exc.url:
                    exc.url = url
                raise
            except OSError as exc:
                last_err = exc
                if attempt < self.retries:
                    sleep(backoff)
                    continue
                break
            status = int(resp.status)
            if not 200 <= status < 300:
                last_status = status
                if status in _RETRY_STATUSES and attempt < self.retries:
                    sleep(retry_after_seconds(resp.headers, backoff))
                    continue
                raise FetchError(f"HTTP {status} для {url}", url=url, status=status)
            final_url = resp.final_url or url
            check_scheme(final_url)                    # редирект увёл на чужую схему
            msg = headers_to_message(resp.headers)
            try:
                data, warnings = decompress_body(resp.body, msg.get("Content-Encoding"),
                                                 out_cap=self.max_bytes)
            except FetchError as exc:
                exc.url = url
                raise
            return RawDoc(url=url, final_url=final_url, status=status, headers=msg, body=data,
                          encoding_hint=parse_header_charset(msg), warnings=warnings)
        raise FetchError(f"не скачалось после {self.retries + 1} попыток: {last_err!r}",
                         url=url, status=last_status)


__all__ = ["Fetcher", "RawDoc", "DEFAULT_UA", "ALLOWED_SCHEMES", "check_scheme",
           "parse_header_charset", "decompress_body", "read_capped", "headers_to_message",
           "retry_after_seconds"]
