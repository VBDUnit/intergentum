# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""_images — L2c: ImageCatalog (чистый парсер DOM→ImageRef) + ImageDownloader (doc 06).

Связь с рендером только через LinkRewriter / on_image callback.
НЕ импортирует _extract/_render/_pipeline (граф doc 01 §2).
"""
from __future__ import annotations

import base64
import hashlib
import re
from typing import Callable, Iterator, Iterable, Optional
from urllib.parse import unquote, urlparse

from . import host as _host
from ._contract import (DownloadReport, ExtractOptions, FetchError, ImageDownload,
                        ImageRef, LinkRewriter)
from ._dom import Node
from ._fetch import DEFAULT_UA, check_scheme, retry_after_seconds
from ._srcset import LAZY_SRC_ATTRS, _parse_srcset_entries, _pick_srcset, select_img_src
from ._util import absolutize, dim, sanitize_filename


# ---------------------------------------------------------------- A1: src selection — в _srcset

_BG_IMAGE_RE = re.compile(
    r'background-image\s*:\s*url\(\s*[\'"]?([^\'")]+)[\'"]?\s*\)', re.IGNORECASE)
_DECORATIVE_NAME_RE = re.compile(
    r'(?i)(sprite|pixel|spacer|blank|logo|icon|favicon|avatar|badge|banner|counter|beacon|1x1)\b')
_FILENAME_SIZE_RE = re.compile(r'-(\d{2,4})x(\d{2,4})[-.]', re.IGNORECASE)


# ---------------------------------------------------------------- A3: decorative heuristic

def _is_decorative(url: str, width_hint: int, height_hint: int) -> bool:
    """A3: decorative flag (NOT drop)."""
    # data: URI — always decorative (doc A3: "src отсутствует/data: pixel 1x1")
    if url.startswith("data:"):
        return True
    # regex on basename/url
    parsed = urlparse(url)
    name = parsed.path.rsplit("/", 1)[-1] if "/" in parsed.path else url
    if _DECORATIVE_NAME_RE.search(name) or _DECORATIVE_NAME_RE.search(url):
        return True
    # width/height hints < 80 (only when known > 0)
    if (width_hint > 0 and width_hint < 80) or (height_hint > 0 and height_hint < 80):
        return True
    return False


# ---------------------------------------------------------------- A4: bg-image

def _extract_bg_images(root: Node, base_url: str) -> list[str]:
    """A4: inline style background-image:url(...) on elements without text."""
    results: list[str] = []
    for elem in root.iter_elems():
        if elem.tag is None or elem.dropped:
            continue
        style = elem.attr("style") or ""                 # регистр URL сохраняем
        if "background" not in style.lower():
            continue
        m = _BG_IMAGE_RE.search(style)
        if not m:
            continue
        url_raw = m.group(1).strip()
        # Only elements without text (else often decoration)
        if elem.ntext().strip():
            continue
        abs_url = absolutize(url_raw, base_url)
        if abs_url or url_raw.startswith("data:"):
            results.append(abs_url or url_raw)
    return results


# ---------------------------------------------------------------- build_image_catalog

def build_image_catalog(root: Node, base_url: str, opt: ExtractOptions) -> list[ImageRef]:
    """A1-A4: DOM → list[ImageRef]. Pure function, no side effects.

    Document order; decorative items moved to end of list (stable sort).
    Dedup by abs-url. Cap at opt.max_images."""
    if root is None or root.dropped:
        return []

    seen_urls: set[str] = set()
    refs: list[ImageRef] = []

    # --- img elements + picture>source[srcset] (A1) ---
    for elem in root.iter_elems():
        if elem.tag is None or elem.dropped:
            continue

        if elem.tag == "picture":
            # A1.1: picture > source[srcset] — first source with srcset wins
            matched = False
            for child in elem.children:
                if child.tag != "source" or child.dropped:
                    continue
                srcset = (child.attr("srcset") or "").strip()
                if not srcset:
                    continue
                abs_url, w_hint = _pick_srcset(srcset, base_url, opt.srcset_pick)
                if not abs_url:
                    continue
                if abs_url in seen_urls:
                    matched = True  # dedup — still counts as "matched" to skip img fallback
                    break
                seen_urls.add(abs_url)
                img = elem.find_first("img")
                alt = ((img.attr("alt") if img is not None else "") or
                       elem.attr("alt") or "").strip()
                decorative = _is_decorative(abs_url, w_hint, 0)
                refs.append(ImageRef(
                    index=len(refs), url=abs_url, alt=alt,
                    kind="picture-source", width_hint=w_hint, height_hint=0,
                    decorative=decorative))
                matched = True
                break

            if not matched:
                # No picture>source[srcset] — fall through to img inside picture
                for child in elem.children:
                    if child.tag != "img" or child.dropped:
                        continue
                    _process_img(child, base_url, opt, seen_urls, refs)
                    break

        elif elem.tag == "img":
            # Skip img that is a direct child of picture (already handled above)
            parent = elem.parent
            if parent is not None and parent.tag == "picture":
                continue
            _process_img(elem, base_url, opt, seen_urls, refs)

    # --- A4: bg-image ---
    for bg_url in _extract_bg_images(root, base_url):
        if bg_url in seen_urls:
            continue
        seen_urls.add(bg_url)
        refs.append(ImageRef(
            index=len(refs), url=bg_url, alt="", kind="bg-image",
            width_hint=0, height_hint=0, decorative=True))

    # --- A3: decorative to end (stable sort), then cap max_images ---
    non_dec = [r for r in refs if not r.decorative]
    dec = [r for r in refs if r.decorative]
    refs = non_dec + dec

    if len(refs) > opt.max_images:
        refs = refs[:opt.max_images]

    # Re-index (document order preserved, decorative at end)
    for i, ref in enumerate(refs):
        ref.index = i

    return refs


def _process_img(elem: Node, base_url: str, opt: ExtractOptions,
                 seen_urls: set[str], refs: list[ImageRef]) -> None:
    """A1.2-A1.3: process a single <img> element."""
    final_url, kind, w_hint_from_srcset, raw_src = select_img_src(elem, base_url,
                                                                  opt.srcset_pick)
    if not final_url:
        return
    if final_url in seen_urls:
        return
    seen_urls.add(final_url)

    alt = (elem.attr("alt") or "").strip()
    # width/height hints from attrs
    w_hint = 0
    h_hint = 0
    w_hint = dim(elem.attr("width"))
    h_hint = dim(elem.attr("height"))
    # srcset width hint overrides attr (more specific)
    if w_hint_from_srcset > 0 and w_hint == 0:
        w_hint = w_hint_from_srcset
    # -WxH- in filename
    parsed = urlparse(final_url)
    name = parsed.path.rsplit("/", 1)[-1] if "/" in parsed.path else final_url
    m_size = _FILENAME_SIZE_RE.search(name)
    if m_size and w_hint == 0:
        w_hint, h_hint = int(m_size.group(1)), int(m_size.group(2))

    decorative = _is_decorative(final_url, w_hint, h_hint)
    refs.append(ImageRef(
        index=len(refs), url=final_url, alt=alt, kind=kind,
        width_hint=w_hint, height_hint=h_hint, decorative=decorative))


# ---------------------------------------------------------------- B: ImageDownloader

_MAGIC_SNIFF: list[tuple[bytes, str]] = [
    (b"\xff\xd8\xff", "jpg"),
    (b"\x89PNG", "png"),
    (b"GIF8", "gif"),
    (b"BM", "bmp"),
]

_RETRIABLE_STATUSES = frozenset({429, 500, 502, 503})

_CONTENT_TYPE_MAP: dict[str, str] = {
    "jpg": "image/jpeg", "png": "image/png", "gif": "image/gif",
    "webp": "image/webp", "bmp": "image/bmp", "svg": "image/svg+xml",
    "avif": "image/avif", "heic": "image/heic",
}


def _sniff_format(data: bytes) -> tuple[str, bool]:
    """B2: magic bytes → (ext, unsafe_format). First ~32 bytes."""
    head = data[:32]
    if not head:
        return ("bin", False)

    # RIFF....WEBP
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ("webp", False)

    # ftyp at offset+4 → avif/heic
    if len(head) >= 12 and head[4:8] == b"ftyp":
        subtype = head[8:12].decode("ascii", errors="replace").lower()
        if "avif" in subtype or "avis" in subtype:
            return ("avif", False)
        elif "heic" in subtype or "heix" in subtype or "mif1" in subtype:
            return ("heic", False)

    # SVG / XML (unsafe_format — XSS vector, B2)
    stripped = head.lstrip()
    if stripped.startswith(b"<svg") or stripped.startswith(b"<?xml"):
        return ("svg", True)

    for magic, ext in _MAGIC_SNIFF:
        if head.startswith(magic):
            return (ext, False)

    return ("bin", False)


def _decode_data_uri(uri: str) -> Optional[bytes]:
    """B1: data: URI → bytes without network. None on failure."""
    try:
        comma_idx = uri.find(",")
        if comma_idx == -1:
            return None
        header = uri[5:comma_idx]  # skip "data:"
        payload = uri[comma_idx + 1:]
        if ";base64" in header.lower():
            return base64.b64decode(payload)
        else:
            return unquote(payload).encode("utf-8", errors="replace")
    except ValueError:                 # binascii.Error — подкласс ValueError
        return None


# ---------------------------------------------------------------- B: транспорт через дверь хоста

_CHUNK_MIN = 1 * 1024           # clamp нижняя граница chunk_size для iter_chunks
_CHUNK_MAX = 4 * 1024 * 1024    # clamp верхняя граница chunk_size
_READ_PIECE = 64 * 1024


def _status_from_code(code: str) -> str:
    """FetchError.code → ImageDownload.status (size_limit/skipped/error)."""
    if code == "size_limit":
        return "size_limit"
    if code == "skipped":
        return "skipped"
    return "error"


def _stem_from_url(url: str) -> str:
    """B3: stem имени файла из URL (без расширения)."""
    name = urlparse(url).path.rsplit("/", 1)[-1] or "image"
    return name.rsplit(".", 1)[0] if "." in name else name


class ImageDownloader:
    """B1-B3: загрузчик картинок поверх двери хоста; per-host вежливость, повторы, сниффинг.

    Три sink'а: disk (download_all), memory (fetch_bytes), stream (iter_chunks).
    B5: диск — opt-in; bytes-only пути ФС не трогают.

    Сам в мир не ходит: сеть, паузы, часы и файлы — через дверь (`host`). Параллельная скачка
    пачки — дело двери (`http_get_many`); в либе нет потоков и замков.

    ⚠ Экземпляр не потокобезопасен: бюджет, кэш и учёт вежливости живут в нём без замков.
    Для параллельной работы из своих потоков — по экземпляру на поток."""

    def __init__(self, *, timeout: float = 15.0, retries: int = 2, max_workers: int = 4,
                 per_host_delay: float = 0.2, max_bytes_per_image: int = 8 * 1024 * 1024,
                 total_budget: int = 64 * 1024 * 1024, user_agent: str = DEFAULT_UA,
                 image_validator: Optional[Callable[[bytes], bool]] = None,
                 base_url: str = "", sleep_func: Optional[Callable[[float], None]] = None,
                 host: Optional[object] = None):
        self.timeout = timeout
        self.retries = retries
        self.max_workers = max_workers
        self.per_host_delay = per_host_delay
        self.max_bytes_per_image = max_bytes_per_image
        self.total_budget = total_budget
        self.user_agent = user_agent
        self.image_validator = image_validator
        self.base_url = base_url
        self._sleep_func = sleep_func
        self._door_explicit = host

        self._host_next: dict[str, float] = {}      # per-host: самое раннее время следующего старта
        self._budget_used = 0                         # агрегатный бюджет (RFC 002)
        self._url_cache: dict[str, ImageDownload] = {}   # B3: url → результат (cross-call)

        self._dest_dir: str = ""
        self._dest_parts: tuple[str, ...] = ("assets",)
        self._subdir: str = "assets"

    # ---------------------------------------------------------------- служебное

    @property
    def _door(self):
        return _host.resolve(self._door_explicit)

    def _sleep(self, seconds: float) -> None:
        if seconds > 0:
            (self._sleep_func or self._door.sleep)(seconds)

    def _req_headers(self) -> tuple[tuple[str, str], ...]:
        h = [("User-Agent", self.user_agent), ("Accept", "image/*,*/*;q=0.5")]
        if self.base_url:
            h.append(("Referer", self.base_url))
        return tuple(h)

    def _charge(self, n: int) -> bool:
        """Зарезервировать n байт бюджета. False (и НЕ резервирует), если превысит total."""
        if self._budget_used + n > self.total_budget:
            return False
        self._budget_used += n
        return True

    def _remaining(self) -> int:
        return max(0, self.total_budget - self._budget_used)

    def _wait_per_host(self, url: str) -> None:
        """B1: не чаще раза в per_host_delay на хост (для одиночных запросов)."""
        if self.per_host_delay <= 0:
            return
        host = urlparse(url).netloc or "unknown"
        now = self._door.monotonic()
        start = max(now, self._host_next.get(host, 0.0))
        self._host_next[host] = start + self.per_host_delay
        self._sleep(start - now)

    @staticmethod
    def _retry_wait(headers, attempt: int) -> float:
        """B1: Retry-After (секунды, ≤120); иначе экспоненциал 0.5·2^n."""
        return retry_after_seconds(headers, 0.5 * (2 ** attempt))

    def _cap_for_request(self, max_bytes: Optional[int]) -> tuple[int, bool]:
        """Потолок одного запроса: min(лимит картинки, остаток бюджета).
        Второе значение — True, если потолок задан бюджетом (превышение → skipped)."""
        per_image = self.max_bytes_per_image if max_bytes is None else max_bytes
        rem = self._remaining()
        if rem < per_image:
            return rem, True
        return per_image, False

    @staticmethod
    def _local_or_reject(url: str) -> Optional[bytes]:
        """data: → байты (без сети); не-http(s) → FetchError; иначе None (нужна сеть)."""
        if url.startswith("data:"):
            payload = _decode_data_uri(url)
            if payload is None:
                raise FetchError("invalid data URI", url=url, code="error")
            return payload
        try:
            check_scheme(url)
        except FetchError as exc:
            raise FetchError(str(exc), url=url, code="error") from None
        return None

    def _classify(self, url: str, outcome, attempt: int, by_budget: bool):
        """Разбор одного ответа двери → ("ok", body) | ("retry", wait) | ("fail", FetchError)."""
        if isinstance(outcome, FetchError):
            if outcome.code == "BODY_TOO_LARGE":
                if by_budget:
                    return "fail", FetchError("total budget exceeded", url=url, code="skipped")
                return "fail", FetchError(f"exceeds {self.max_bytes_per_image} bytes", url=url,
                                          code="size_limit")
            return "fail", FetchError(str(outcome)[:100], url=url, code="error")
        if isinstance(outcome, OSError):
            if attempt < self.retries:
                return "retry", 0.5 * (2 ** attempt)
            return "fail", FetchError(str(outcome)[:100] or repr(outcome), url=url, code="error")
        if isinstance(outcome, BaseException):
            return "fail", FetchError(repr(outcome)[:100], url=url, code="error")
        status = int(outcome.status)
        if not 200 <= status < 300:
            if status in _RETRIABLE_STATUSES and attempt < self.retries:
                return "retry", self._retry_wait(outcome.headers, attempt)
            return "fail", FetchError(f"HTTP {status}", url=url, status=status, code="error")
        try:
            check_scheme(outcome.final_url or url)
        except FetchError as exc:
            return "fail", FetchError(str(exc), url=url, code="error")
        return "ok", outcome.body

    def _fetch_one(self, url: str, *, timeout: Optional[float] = None,
                   max_bytes: Optional[int] = None) -> bytes:
        """Одна картинка целиком в память (с повторами и бюджетом). Ошибка — FetchError
        с code ∈ {size_limit, skipped, error}."""
        payload = self._local_or_reject(url)
        if payload is None:
            cap, by_budget = self._cap_for_request(max_bytes)
            door = self._door
            to = self.timeout if timeout is None else timeout
            for attempt in range(self.retries + 1):
                self._wait_per_host(url)
                try:
                    outcome = door.http_get(url, headers=self._req_headers(), timeout=to,
                                            max_bytes=cap)
                except (FetchError, OSError) as exc:
                    outcome = exc
                kind, val = self._classify(url, outcome, attempt, by_budget)
                if kind == "ok":
                    payload = val
                    break
                if kind == "fail":
                    raise val
                self._sleep(val)
            else:                                        # pragma: no cover — retry всегда < retries
                raise FetchError(f"failed after {self.retries + 1} attempts", url=url, code="error")
        else:
            per_image = self.max_bytes_per_image if max_bytes is None else max_bytes
            if len(payload) > per_image:
                raise FetchError(f"exceeds {per_image} bytes", url=url, code="size_limit")
        if not self._charge(len(payload)):
            raise FetchError("total budget exceeded", url=url, code="skipped")
        return payload

    def _write_file(self, data: bytes, index: int, stem: str, md5_hex: str, ext: str) -> tuple[str, str]:
        """B3: атомарная запись через дверь. Returns (local_path, rel_path)."""
        filename = f"{index:03d}_{sanitize_filename(stem)}_{md5_hex[:8]}.{ext}"
        door = self._door
        if not self._dest_dir:
            self._dest_dir = door.join_path(*self._dest_parts)
        door.make_dirs(self._dest_dir)
        local_path = door.write_file_atomic(door.join_path(self._dest_dir, filename), data)
        return (local_path, f"{self._subdir}/{filename}")

    def _analyze(self, data: bytes) -> tuple[str, str, bool, bool, str]:
        """B2/B5: md5 + sniff + validator → (md5_hex, ext, unsafe, rejected, note).

        Validator вернул False → rejected. Validator упал — не блокируем загрузку (как раньше),
        но причину кладём в note (уходит в ImageDownload.error)."""
        md5_hex = hashlib.md5(data).hexdigest()
        ext, unsafe = _sniff_format(data)
        rejected = False
        note = ""
        if self.image_validator is not None:
            try:
                rejected = not self.image_validator(data)
            except Exception as exc:                    # чужой код: любая его ошибка — не наша
                note = f"validator_failed: {exc!r}"[:100]
        return md5_hex, ext, unsafe, rejected, note

    def _finish(self, url: str, data: bytes, index: Optional[int]) -> ImageDownload:
        """Общий хвост: анализ, (для disk-sink) запись. index=None → memory-sink."""
        md5_hex, ext, unsafe, rejected, note = self._analyze(data)
        if rejected:
            return ImageDownload(url=url, status="error", md5=md5_hex, error="validator_reject")
        ctype = _CONTENT_TYPE_MAP.get(ext, "")
        if index is None:
            item = ImageDownload(url=url, status="ok", local_path=None, rel_path="", md5=md5_hex,
                                 content_type=ctype, bytes_downloaded=len(data), data=data,
                                 error=note)
        else:
            stem = "data" if url.startswith("data:") else _stem_from_url(url)
            try:
                local_path, rel_path = self._write_file(data, index, stem, md5_hex, ext)
            except OSError as exc:
                return ImageDownload(url=url, status="error", md5=md5_hex,
                                     error=f"write_failed: {exc}"[:200])
            item = ImageDownload(url=url, status="ok", local_path=local_path, rel_path=rel_path,
                                 md5=md5_hex, content_type=ctype, bytes_downloaded=len(data),
                                 error=note)
        item.unsafe_format = unsafe  # B2: svg → XSS-вектор (атрибут вне frozen-контракта)
        return item

    # ---------------------------------------------------------------- sinks

    def fetch_bytes(self, url: str, *, timeout: Optional[float] = None,
                    max_bytes: Optional[int] = None) -> ImageDownload:
        """Memory-sink (RFC 002): весь контент в .data; диск НЕ трогает. Ошибки → status."""
        try:
            data = self._fetch_one(url, timeout=timeout, max_bytes=max_bytes)
        except FetchError as exc:
            return ImageDownload(url=url, status=_status_from_code(exc.code), error=str(exc))
        return self._finish(url, data, None)

    def iter_chunks(self, url: str, *, chunk_size: int = 256 * 1024,
                    timeout: Optional[float] = None, max_bytes: Optional[int] = None) -> Iterator[bytes]:
        """Stream-sink (RFC 002): куски ≤ chunk_size; полный буфер НЕ держится.

        chunk_size clamp [1KB, 4MB]. Обрыв тела, лимит или бюджет посреди потока → FetchError."""
        size = max(_CHUNK_MIN, min(chunk_size, _CHUNK_MAX))
        per_image = self.max_bytes_per_image if max_bytes is None else max_bytes
        payload = self._local_or_reject(url)
        if payload is not None:
            for i in range(0, max(len(payload), 1), size):
                out = payload[i:i + size]
                if i + len(out) > per_image:
                    raise FetchError(f"exceeds {per_image} bytes", url=url, code="size_limit")
                if not out:
                    return
                if not self._charge(len(out)):
                    raise FetchError("total budget exceeded", url=url, code="skipped")
                yield out
            return

        door = self._door
        to = self.timeout if timeout is None else timeout
        stream = None
        for attempt in range(self.retries + 1):
            self._wait_per_host(url)
            try:
                stream = door.http_open(url, headers=self._req_headers(), timeout=to)
            except OSError as exc:
                stream = None
                kind, val = self._classify(url, exc, attempt, False)
            else:
                status = int(stream.status)
                if 200 <= status < 300:
                    try:
                        check_scheme(stream.final_url or url)
                    except FetchError as exc:
                        door.http_close(stream.handle)
                        raise FetchError(str(exc), url=url, code="error") from None
                    break
                door.http_close(stream.handle)
                kind, val = self._classify(
                    url, _host.HttpResponse(stream.final_url, status, stream.headers), attempt,
                    False)
                stream = None
            if kind == "fail":
                raise val
            self._sleep(val)
        if stream is None:                               # pragma: no cover
            raise FetchError(f"failed after {self.retries + 1} attempts", url=url, code="error")

        try:
            buf = b""
            total = 0
            eof = False
            while not eof or buf:
                while not eof and len(buf) < size:
                    try:
                        piece = door.http_read(stream.handle, size - len(buf))
                    except OSError as exc:
                        raise FetchError(str(exc)[:100] or repr(exc), url=url,
                                         code="error") from exc
                    if not piece:
                        eof = True
                        break
                    buf += piece
                    total += len(piece)
                    if total > per_image:
                        raise FetchError(f"exceeds {per_image} bytes", url=url,
                                         code="size_limit")
                if not buf:
                    break
                out, buf = buf[:size], buf[size:]
                if not self._charge(len(out)):
                    raise FetchError("total budget exceeded", url=url, code="skipped")
                yield out
        finally:
            door.http_close(stream.handle)

    def download_all(self, images: Iterable[ImageRef | str], dest_dir: str, *,
                     subdir: str = "assets") -> "ConcreteDownloadReport":
        """B1-B3: скачать пачку на диск. Сеть — пачками через `door.http_get_many`
        (параллельность и вежливость к хосту на стороне двери); разбор, бюджет и запись —
        здесь, последовательно в порядке картинок."""
        self._dest_parts = (dest_dir, subdir) if dest_dir else (subdir,)
        self._dest_dir = ""                              # склеивается дверью при первой записи
        self._subdir = subdir

        url_to_index: dict[str, int] = {}
        for i, img in enumerate(images):
            if isinstance(img, str):
                url, idx = img, i
            else:
                url, idx = img.url, (img.index if img.index >= 0 else i)
            if url not in url_to_index:                  # B3: дедуп внутри вызова
                url_to_index[url] = idx

        results: dict[str, ImageDownload] = {}
        to_download: list[tuple[str, int]] = []
        for url, idx in url_to_index.items():
            cached = self._url_cache.get(url)
            if cached is not None and cached.status == "ok":
                results[url] = cached                    # B3: повторный URL → тот же файл
            else:
                to_download.append((url, idx))

        group = max(1, int(self.max_workers)) * 4        # держим в памяти не больше группы тел
        for g in range(0, len(to_download), group):
            self._download_group(to_download[g:g + group], results)

        for url, item in results.items():
            if item.status == "ok":
                self._url_cache[url] = item
        return ConcreteDownloadReport(items=results)

    def _download_group(self, batch: list[tuple[str, int]],
                        results: dict[str, ImageDownload]) -> None:
        bodies: dict[str, bytes] = {}
        failed: dict[str, FetchError] = {}
        pending: list[str] = []
        for url, _ in batch:
            try:
                local = self._local_or_reject(url)
            except FetchError as exc:
                failed[url] = exc
                continue
            if local is None:
                pending.append(url)
            else:
                bodies[url] = local

        door = self._door
        headers = self._req_headers()
        for attempt in range(self.retries + 1):
            if not pending:
                break
            if self._remaining() <= 0:
                for url in pending:
                    failed[url] = FetchError("total budget exceeded", url=url, code="skipped")
                break
            cap, by_budget = self._cap_for_request(None)
            reqs = [_host.HttpRequest(url, headers, self.timeout, cap) for url in pending]
            outcomes = door.http_get_many(reqs, max_workers=self.max_workers,
                                          per_host_delay=self.per_host_delay)
            retry: list[str] = []
            wait = 0.0
            for url, outcome in zip(pending, outcomes):
                kind, val = self._classify(url, outcome, attempt, by_budget)
                if kind == "ok":
                    bodies[url] = val
                elif kind == "fail":
                    failed[url] = val
                else:
                    retry.append(url)
                    wait = max(wait, val)
            pending = retry
            if pending:
                self._sleep(wait)

        for url, idx in batch:                           # порядок картинок, не порядок ответов
            if url in failed:
                exc = failed[url]
                results[url] = ImageDownload(url=url, status=_status_from_code(exc.code),
                                             error=str(exc))
                continue
            data = bodies.get(url)
            if data is None:                             # pragma: no cover — защита инварианта
                results[url] = ImageDownload(url=url, status="error", error="no response")
                continue
            if len(data) > self.max_bytes_per_image:
                results[url] = ImageDownload(url=url, status="size_limit",
                                             error=f"exceeds {self.max_bytes_per_image} bytes")
                continue
            if not self._charge(len(data)):
                results[url] = ImageDownload(url=url, status="skipped",
                                             error="total budget exceeded")
                continue
            results[url] = self._finish(url, data, idx)


class ConcreteDownloadReport(DownloadReport):
    """Concrete DownloadReport (doc 06 B). items: abs_url → ImageDownload."""

    def __init__(self, items: dict[str, ImageDownload]):
        self.items = items

    def ok(self) -> "dict[str, ImageDownload]":
        return {url: item for url, item in self.items.items() if item.status == "ok"}

    def as_rewriter(self) -> LinkRewriter:
        """B4: ok-map; unknown URL → passthrough."""
        ok_map = self.ok()

        def rewriter(url: str) -> str:
            if not url:
                return url
            item = ok_map.get(url)
            if item is not None and item.rel_path:
                return item.rel_path
            return url  # passthrough (abs-url stays in md + warning from pipeline)

        return rewriter


__all__ = ["build_image_catalog", "ImageDownloader", "ConcreteDownloadReport",
           "LAZY_SRC_ATTRS", "_parse_srcset_entries", "_pick_srcset"]
