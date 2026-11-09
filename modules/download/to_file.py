# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Скачивание в файл (арх §7 `download`; концепт «Скачивание в файл»; ТЗ §2.2).

Путь — аргумент `path` (канонизует модуль файлов; папка — внутрь неё) или рабочая папка + имя от сервера
(`Content-Disposition`, иначе последний сегмент адреса, иначе `[behavior].default_file_name`). Качается в
`<путь>.download`, по завершении — атомарная замена `fs.file.rename` (существующий файл живёт целым до последнего шага).

**Состояние тула — его лента** (навык tools §9): одно перезаписываемое сообщение с меткой `tool_state=true` — прогресс
для глаз и строка `target: <путь>` (имя от сервера после снимка должно остаться тем же, иначе хвост не найти).
Параметры задания при продолжении — аргументы вызова (запись активности, она же первое сообщение ленты); **смещение
докачки — размер `.download` на диске, не число из ленты** («лента даёт намерение, реальность — факт»).

Докачка: есть `.download` → `Range: bytes=<размер>-`; 206 с совпавшим началом `Content-Range` — дозапись
(`download.resumed`); 206 с другим началом или 416 не по концу — хвост стирается и качается с нуля
(`download.integrity_retry`); 200 — сервер Range не умеет: тот же ответ пишется с нуля (`download.integrity_retry`);
416 с `*/<размер>` — файл уже целиком. Существующий файл без хвоста — политика замены (`skip` / `overwrite` /
`if_newer` / `if_differs`) по сведениям сервера и `fs.file.info` диска (у `if_differs` — ещё хеш, если сервер его
объявил). Пауза мира: на границе пакета тело ждёт снятия; соединение, умершее за паузу, — новое подключение и докачка
с размера на диске (арх §8б)."""
import datetime

from kernel.entities.chunks import TextChunk
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from modules.download import disk, http_stream, protection, state, texts, urls
from modules.download.common import Refusal, answer, browsing_of, checked_url, me, own_states, state_message, text_of
from modules.download.progress import Progress
from modules.download.schema import REPLACE_POLICIES
from sync.async_floor import AsyncLock

PARTIAL_SUFFIX = '.download'
#: Строка сообщения состояния с целевым путём — без перевода: её читает восстановление, не только человек.
TARGET_PREFIX = 'target: '
RESUMED = 'download.resumed'
INTEGRITY_RETRY = 'download.integrity_retry'


class _Interrupted(Exception):
    """Сеть оборвалась посреди тела (не после паузы): записанное остаётся `.download`, повторный вызов докачает."""

    def __init__(self, error):
        super().__init__(str(error))
        self.error = error


class _Reconnect(Exception):
    """Соединение умерло за паузой мира: новое подключение и докачка с размера на диске."""


# --- состояние в ленте ---

def _remembered(activity):
    """`(id сообщения состояния, целевой путь)` из собственной ленты (продолжение после снимка) или `None`."""
    for snapshot in own_states(activity):
        for line in text_of(snapshot).splitlines():
            if line.startswith(TARGET_PREFIX) and line[len(TARGET_PREFIX):].strip():
                return snapshot.id, line[len(TARGET_PREFIX):].strip()
    return None


def _state_text(line, target):
    return f'{line}\n{TARGET_PREFIX}{target}'


def _show(activity, record_id, line, target):
    """Перезаписать сообщение состояния (одно на исполнение): содержимое меняется, мета остаётся."""
    state.CTX.kernel_exchange_message_content_atomic(activity.id, record_id, (TextChunk(_state_text(line, target)),))


# --- куда качать ---

def _name(info, url):
    return (info.filename or urls.name_from(info.url) or urls.name_from(url)
            or urls.clean_name(state.SETTINGS.behavior.default_file_name) or 'download')


async def _probe(url, browsing):
    """Сведения сервера для имени и политики; сервер ответил ошибкой — отказ текстом (проверка на робота — с именем
    защиты, по заголовкам)."""
    info = await http_stream.probe(url, browsing)
    if info.status >= 400:
        raise Refusal(protection.refusal_by_head(info.status, info.headers))
    return info


async def _target(url, path, browsing):
    """`(целевой путь, сведения сервера | None)`."""
    if path is not None and path.strip():
        target = disk.destination(path)
        found = await disk.file_info(target)
        if found is None or not found.is_dir:
            return target, None
        info = await _probe(url, browsing)
        return disk.inside(target, _name(info, url)), info
    info = await _probe(url, browsing)
    return disk.inside(disk.working_dir(), _name(info, url)), info


# --- политика замены ---

def _aware(moment):
    if moment is None or moment.tzinfo is not None:
        return moment
    return moment.replace(tzinfo=datetime.timezone.utc)      # RFC 9110 §5.6.7: даты HTTP — всегда GMT


async def _keep(policy, target, local, info):
    """Оставить существующий файл? → `(да/нет, ключ причины)`. Неизвестное у сервера — качать (честнее обновить, чем
    молча оставить старое)."""
    if policy == 'skip':
        return True, 'reason_skip'
    remote_date, local_date = _aware(info.modified), local.modified
    if policy == 'if_newer':
        if remote_date is None or local_date is None:
            return False, None
        return remote_date <= local_date, 'reason_not_newer'
    if info.size is not None and info.size != local.size:
        return False, None
    for algorithm, digest in sorted(info.hashes.items()):
        return (await disk.file_hash(target, algorithm)) == digest, 'reason_same'
    if info.size is not None:
        newer = remote_date is not None and local_date is not None and remote_date > local_date
        return not newer, 'reason_same'
    return False, None


# --- перекачка ---

def _notify(severity, code, payload):
    state.CTX.kernel_notify_atomic(severity, code, payload)


async def _accept(stream, partial, offset, restarted):
    """Решение по ответу сервера → `(всего | None, смещение записи, как)`; `None` вместо кортежа — хвост не сросся,
    перекачать с нуля (поток закрыт). `'complete'` вместо «всего» — файл уже целиком."""
    status = stream.status
    if offset > 0:
        found = stream.head.content_range
        if status == 206 and found is not None and found.start == offset:
            _notify(SEVERITY_INFO, RESUMED, {'path': partial, 'offset': offset})
            return found.total, offset, 'how_resumed'
        if status == 200:
            _notify(SEVERITY_WARNING, INTEGRITY_RETRY, {'path': partial, 'offset': offset, 'status': status})
            return stream.length, 0, 'how_restarted'
        if status == 416 and found is not None and found.total == offset:
            return 'complete', offset, 'how_complete'
        if status in (206, 416) and not restarted:
            _notify(SEVERITY_WARNING, INTEGRITY_RETRY, {'path': partial, 'offset': offset, 'status': status})
            await stream.finish()
            return None
        raise Refusal(await protection.refusal(stream))
    if not 200 <= status < 300:
        raise Refusal(await protection.refusal(stream))
    return stream.length, 0, 'how_fresh'


async def _pump(activity, record_id, target, stream, writer, progress):
    """Порции ответа → файл; прогресс; пауза мира на границе пакета (арх §8б)."""
    ctx = state.CTX
    paused = False
    while True:
        if ctx.kernel_is_world_paused_atomic():
            await writer.flush()
            await ctx.kernel_wait_world_resumed_async()
            paused = True
        try:
            data, done = await stream.next()
        except OSError as error:
            if paused:
                raise _Reconnect() from error
            raise _Interrupted(error) from error
        paused = False
        if data:
            await writer.write(data)
            progress.add(len(data))
        if progress.due():
            _show(activity, record_id, progress.text(), target)
            progress.shown()
        if done:
            return


async def _transfer(activity, record_id, url, target, partial, offset, browsing):
    """Скачать в `.download` с `offset` → `(как, смещение начала докачки, всего | None, способы сжатия при передаче)`."""
    how, started_at, total, restarted = None, offset, None, False
    encodings = ()
    while True:
        stream = await http_stream.open_stream(url, {'Range': f'bytes={offset}-'} if offset else None, browsing)
        writer = None
        try:
            accepted = await _accept(stream, partial, offset, restarted)
            if accepted is None:
                offset, restarted, how = 0, True, 'how_restarted'
                continue
            total, offset, found_how = accepted
            encodings = stream.encodings      # сжатие, которое модуль не снял (gzip/deflate снимает сам)
            how = how or found_how
            if found_how == 'how_restarted':
                how = found_how
            if total == 'complete':
                return how, started_at, offset, encodings
            writer = disk.Writer(partial, append=offset > 0)
            await writer.open()
            progress = Progress(total, offset)
            _show(activity, record_id, texts.text('progress_resumed', offset=offset) if offset
                  else texts.text('progress_started'), target)
            try:
                await _pump(activity, record_id, target, stream, writer, progress)
            except _Reconnect:
                await writer.close()
                offset = await disk.size(partial) or 0
                continue
            await writer.close()
            return how, started_at, total, encodings
        finally:
            if writer is not None:
                await writer.close()
            await stream.finish()


async def download_to_file(url, path=None, replace_policy=None, context=None, referer=None, language=None):
    """Тело `download` (и `download` под `run_in_background` у `download_async`)."""
    ctx = state.CTX
    activity = me()
    url = checked_url(url)
    browsing = browsing_of(referer, language)
    policy = (replace_policy or state.SETTINGS.behavior.replace_policy).strip().lower()
    if policy not in REPLACE_POLICIES:
        raise Refusal(texts.text('bad_policy', options=', '.join(REPLACE_POLICIES), value=replace_policy))
    clock = ctx.kernel_create_stopwatch_atomic(None)
    try:
        return await _download(activity, url, path, policy, clock, browsing)
    except OSError as error:            # сеть ответила отказом (подключение, срок, TLS) — ответ мира, текстом
        return answer(activity, url, texts.text('network', error=error))


async def _download(activity, url, path, policy, clock, browsing):
    remembered = _remembered(activity)
    info = None
    if remembered is None:
        target, info = await _target(url, path, browsing)
        record_id = activity.feed.add_message_atomic(
            state_message((TextChunk(_state_text(texts.text('progress_started'), target)),), activity.id, url))
    else:
        record_id, target = remembered
    partial = target + PARTIAL_SUFFIX
    lock = state.WRITERS.get_or_add(partial, lambda: AsyncLock(name=f'download.writer:{partial}'))
    async with lock.held(state.alive):
        return await _fetch(activity, record_id, url, target, partial, policy, info, clock, browsing)


async def _fetch(activity, record_id, url, target, partial, policy, info, clock, browsing):
    """Под замком записи хвоста: политика замены, перекачка, проверка, замена файла."""
    offset = await disk.size(partial)
    if offset is None:
        existing = await disk.file_info(target)
        if existing is not None and existing.is_dir:
            raise Refusal(texts.text('bad_path', path=target, error='a folder'))
        if existing is not None and policy != 'overwrite':
            keep, reason = await _keep(policy, target, existing, info or await _probe(url, browsing))
            if keep:
                text = texts.text('skipped', path=target, reason=texts.text(reason))
                _show(activity, record_id, text, target)
                return answer(activity, url, text)
    try:
        how, started_at, total, encodings = await _transfer(activity, record_id, url, target, partial, offset or 0,
                                                            browsing)
    except _Interrupted as interrupted:
        on_disk = await disk.size(partial) or 0
        text = texts.text('interrupted', error=interrupted.error, size=on_disk, partial=partial)
        _show(activity, record_id, text, target)
        return answer(activity, url, text)
    size = await disk.size(partial) or 0
    if isinstance(total, int) and size != total:
        text = texts.text('short', got=size, total=total, partial=partial)
        _show(activity, record_id, text, target)
        return answer(activity, url, text)
    if size == 0 and not state.SETTINGS.behavior.zero_size_ok:
        await disk.delete(partial)
        return answer(activity, url, texts.text('empty'))
    await disk.rename(partial, target)
    how_text = texts.text(how, offset=started_at)
    _show(activity, record_id, texts.text('progress_percent', percent=100, done=size, total=size), target)
    text = texts.text('done', path=target, size=size, how=how_text, seconds=int(clock.elapsed))
    if encodings:
        # Непрошенное сжатие или сжатый файл (`.gz`) не снимается (решения владельца 06.11 и 09.11): файл — как прислал
        # сервер; читать — open/fetch или тулы архивов.
        text += ' ' + texts.text('saved_encoded', encoding=', '.join(encodings))
    return answer(activity, url, text)

