# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Скачивание прямо в ответ (арх §7 `download_inline`; концепт «Скачивание inline», FIX v7; ТЗ §2.3).

Результат — **последнее сообщение ленты** (его подхватит пересылка): первая порция рождает его (плашка «внешний
источник» сверху и первый кусок), дальше куски дописываются **буфером** — по `[inline].flush_bytes` или по
`[inline].flush_seconds`, что раньше: каждое дописывание — событие изменения сообщения, на которое синхронно реагируют
подписчики, и тысячи мелких порций сети превратились бы в тысячи событий. Прогресс — **вставкой предпоследним** (перед
результатом), по правилу `[progress]`. Текст или байты — по `Content-Type` (маски `[inline].text_types`); кодировка —
`charset`, иначе определитель ядра по образцу. По завершении бинарные куски **сливаются в один чанк**, сверху и снизу —
плашки; меты: `tool_state=true` (отметка собственного результата — для рестарта с очисткой), `source` — адрес;
`import=network` ставит пересылка по метке тула.

**Сжатие — сам тул, аргументом `compress`** (решение владельца 03.11): `false` — не жать, ТЕКСТ сверх
`[inline].max_bytes_no_compress` — обрезка с плашкой (байты — до `[inline].max_bytes`: порог бережёт контекст от сырого
текста, бинарь идёт в разбор); `only_local` — модель выбирает инференс (умолчание локальное —
оно, иначе первый пригодный провайдер с `placement = "local"`; регулировка `{'provider': имя}`), локального нет или
инференса нет — обрезка с плашкой; `true` — жать моделью по политике сжатия. Модуль сжатия проверяется до и после
скачивания: нет до — качается только до порога без сжатия; исчез между — обрезка (`download.compress_vanished`).
Сжатие, не достигшее цели, — тоже обрезка до порога с плашкой: 30 МБ сырого текста в контекст агента не идут.

Снапшот-контракт — РЕСТАРТ с очисткой: тело начинает с удаления своего недокачанного результата (сообщения с отметкой
модуля) и качает заново."""
import codecs
import dataclasses

from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC
from kernel.notifications import SEVERITY_WARNING
from modules.download import http_stream, state, texts, urls
from modules.download.common import Refusal, checked_url, me, own_states, state_message, text_message
from modules.download.progress import Progress
from modules.download.schema import COMPRESS_MODES

COMPRESS = 'compress'
COMPRESS_CHUNKS = 'compress_chunks'
INFERENCE = 'inference'
PROVIDER_LIST = 'inference_get_provider_list'
LOCAL = 'local'
#: Ключ меты контекста вызова, под которым промпт виден правилам политики сжатия (`{{chunk.meta.result_prompt}}`,
#: модуль сжатия, обёртка ответов тулов).
PROMPT_KEY = 'result_prompt'
VANISHED = 'download.compress_vanished'
#: Образец для определителя кодировки ядра — до 2 КБ (`kernel_detect_text_encoding_non_atomic`).
SAMPLE_BYTES = 2048
DEFAULT_ENCODING = 'utf-8'


@dataclasses.dataclass(frozen=True)
class Plan:
    """Решение о сжатии до скачивания: жать ли, регулировка модели, плашка обрезки, если не жмём."""
    compress: bool
    selector: dict | None
    plank: str


def _cap(value):
    ceiling = state.SETTINGS.inline.max_bytes
    if value is None or not str(value).strip():
        return ceiling
    text = str(value).strip()
    if not text.isdigit() or int(text) <= 0:
        raise Refusal(texts.text('bad_number', name='max_bytes', value=value))
    return min(int(text), ceiling)


def _mode(value):
    mode = (value or state.SETTINGS.inline.compress).strip().lower()
    if mode not in COMPRESS_MODES:
        raise Refusal(texts.text('bad_compress', options=', '.join(COMPRESS_MODES), value=value))
    return mode


def _compress_ready():
    """Модуль сжатия загружен и функция `compress_chunks` есть с ожидаемым классом (шаги 1–2 процедуры 060)."""
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(COMPRESS):
        return False
    return any(item.name == COMPRESS_CHUNKS and item.function_class == FUNCTION_ASYNC
               for item in ctx.kernel_get_module_public_functions_atomic(COMPRESS))


def _local_selector():
    """Регулировка локальной модели для сжатия или `None`: умолчание инференса локальное — оно; иначе первый пригодный
    провайдер с `placement = "local"`; инференса или функции нет — `None`."""
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(INFERENCE):
        return None
    if not any(item.name == PROVIDER_LIST and item.function_class == FUNCTION_ATOMIC
               for item in ctx.kernel_get_module_public_functions_atomic(INFERENCE)):
        return None
    providers = ctx.kernel_call_module_function_atomic(INFERENCE, PROVIDER_LIST)
    local = [item for item in providers if item.get('placement') == LOCAL and item.get('name')]
    chosen = next((item for item in local if item.get('default')), local[0] if local else None)
    return None if chosen is None else {'provider': chosen['name']}


def _plan(mode):
    if mode == 'false' or not _compress_ready():
        return Plan(False, None, 'plank_truncated')
    if mode == 'true':
        return Plan(True, None, 'plank_truncated')
    selector = _local_selector()
    if selector is None:
        return Plan(False, None, 'plank_no_local')
    return Plan(True, selector, 'plank_truncated')


def _is_text(media_type):
    if not media_type:
        return False
    match = state.CTX.kernel_match_wildcard_atomic
    return any(match(pattern, media_type, case_sensitive=False) for pattern in state.SETTINGS.inline.text_types)


def _codec(name):
    if not name:
        return None
    try:
        return codecs.lookup(name).name
    except LookupError:
        return None


def _clean(activity):
    """Рестарт с очисткой: недокачанный результат прошлой жизни (отметка модуля в своей ленте) — удалить."""
    for snapshot in own_states(activity):
        activity.feed.remove_message_atomic(snapshot.id)


def _insert_before(activity, anchor_id, message):
    """Вставить сообщение предпоследним — сразу перед результатом: после сообщения, что сейчас стоит перед ним
    (первое сообщение активности пишет ядро — предшественник есть всегда). Чужая вставка в тот же промежуток только
    сдвигает нашу выше: результат остаётся последним."""
    ids = [item.id for item in activity.feed.snapshot_non_atomic(light=True).messages]
    index = ids.index(anchor_id)
    if index == 0:
        activity.feed.insert_message_at_atomic(0, message)
        return
    activity.feed.insert_message_after_atomic(ids[index - 1], message)


class _Job:
    """Одно скачивание в ответ: приём порций, буфер, результат в ленте, финал."""

    def __init__(self, activity, url, context, head, limit):
        settings = state.SETTINGS
        self.ctx = state.CTX
        self.activity = activity
        self.url = url
        self.context = context
        self.limit = limit
        self.media_type = head.media_type
        self.text = _is_text(self.media_type)
        self.encoding = _codec(head.charset) if self.text else None
        self.decoder = None
        self.pending = bytearray()           # текст без charset — до образца для определителя
        self.buffer = bytearray()            # байты ждут дописывания
        self.text_buffer = []                # раскодированный текст ждёт дописывания
        self.buffered = 0
        self.received = 0
        self.truncated = False
        self.interrupted = None
        self.result_id = None
        self.type_hint = self.media_type or ('text/plain' if self.text else None)
        self.extension = urls.extension_of(url) or ('txt' if self.text else 'bin')
        self.flush_bytes = settings.inline.flush_bytes
        self.flush_seconds = settings.inline.flush_seconds
        self.flush_clock = self.ctx.kernel_create_stopwatch_atomic(None)
        self.progress = Progress(head.length)

    # --- приём ---

    def _decode(self, data, final=False):
        if self.decoder is None:
            self.pending += data
            if self.encoding is None and len(self.pending) < SAMPLE_BYTES and not final:
                return
            if self.encoding is None:
                found = self.ctx.kernel_detect_text_encoding_non_atomic(bytes(self.pending[:SAMPLE_BYTES]))
                self.encoding = _codec(found[0] if found else None) or DEFAULT_ENCODING
            self.decoder = codecs.getincrementaldecoder(self.encoding)(errors='replace')
            data, self.pending = bytes(self.pending), bytearray()
        piece = self.decoder.decode(data, final)
        if piece:
            self.text_buffer.append(piece)

    def _take(self, data, final=False):
        if self.text:
            self._decode(data, final)
        else:
            self.buffer += data
        self.buffered += len(data)

    def _flush_due(self):
        return (self.result_id is None or self.buffered >= self.flush_bytes
                or self.flush_clock.elapsed >= self.flush_seconds)

    def _flush(self):
        """Дописать накопленное в результат одной операцией; первая порция рождает результат."""
        if self.text:
            chunk = TextChunk(''.join(self.text_buffer), type_hint=self.type_hint, extension=self.extension) \
                if self.text_buffer and any(self.text_buffer) else None
            self.text_buffer = []
        else:
            chunk = self.ctx.kernel_create_binary_chunk_from_bytes_atomic(
                bytes(self.buffer), type_hint=self.type_hint, extension=self.extension) if self.buffer else None
            self.buffer = bytearray()
        self.buffered = 0
        self.flush_clock.restart()
        if chunk is None:
            return
        if self.result_id is None:
            self.result_id = self.activity.feed.add_message_atomic(
                state_message((TextChunk(self._top()), chunk), self.activity.id, self.url))
            return
        self.ctx.kernel_append_chunk_atomic(self.activity.id, self.result_id, chunk, concatenate=self.text)

    async def receive(self, stream):
        """Порции ответа до конца, до потолка или до обрыва; пауза мира — на границе пакета (арх §8б)."""
        while True:
            if self.ctx.kernel_is_world_paused_atomic():
                await self.ctx.kernel_wait_world_resumed_async()
            try:
                data, done = await stream.next()
            except OSError as error:
                self.interrupted = error
                return
            if data:
                room = self.limit - self.received
                if len(data) > room:
                    data, self.truncated = data[:room], True
                self.received += len(data)
                self.progress.add(len(data))
                self._take(data)
                if self._flush_due():
                    self._flush()
            if self.result_id is not None and self.progress.due():
                _insert_before(self.activity, self.result_id, text_message(self.progress.text(), self.activity.id))
                self.progress.shown()
            if done or self.truncated:
                return

    # --- финал ---

    def _top(self):
        purpose = texts.text('plank_purpose', context=self.context.strip()) if self.context and \
            self.context.strip() else ''
        return texts.text('plank_top', url=self.url, purpose=purpose)

    async def _content(self):
        """Чанки содержимого результата (без плашки сверху), бинарные — слитые в один."""
        if self.result_id is None:
            return ()
        chunks = self.activity.feed.get_message_atomic(self.result_id).chunks_non_atomic()[1:]
        if self.text:
            text = ''.join(chunk.text for chunk in chunks if isinstance(chunk, TextChunk))
            return (TextChunk(text, type_hint=self.type_hint, extension=self.extension),) if text else ()
        parts = [bytes(await chunk.read_all_async()) for chunk in chunks if isinstance(chunk, BinaryChunk)]
        if not parts:
            return ()
        if len(parts) == 1 and len(chunks) == 1:
            return tuple(chunks)
        return (self.ctx.kernel_create_binary_chunk_from_bytes_atomic(b''.join(parts), type_hint=self.type_hint,
                                                                      extension=self.extension),)

    async def _cut(self, content, limit):
        """Содержимое (один чанк) → не больше `limit` байт; `(чанки, обрезано ли)`."""
        if not content:
            return content, False
        chunk = content[0]
        if isinstance(chunk, TextChunk):
            raw = chunk.text.encode('utf-8')
            if len(raw) <= limit:
                return content, False
            return (TextChunk(raw[:limit].decode('utf-8', 'ignore'), type_hint=self.type_hint,
                              extension=self.extension),), True
        if chunk.size <= limit:
            return content, False
        data = bytes(await chunk.read_async(0, limit))
        return (self.ctx.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=self.type_hint,
                                                                      extension=self.extension),), True

    async def _compress(self, content, plan):
        """Сжать содержимое модулем сжатия (обязательная процедура 060; функция асинхронная) → `(чанки, удалось)`."""
        context = (self.context or '').strip()
        prompt = (texts.text('compress_prompt', url=self.url, context=context) if context
                  else texts.text('compress_prompt_plain', url=self.url))
        compressed, report = await self.ctx.kernel_call_module_function_async(
            COMPRESS, COMPRESS_CHUNKS, tuple(content), None, {PROMPT_KEY: prompt}, plan.selector)
        if isinstance(report, dict) and report.get('success'):
            return tuple(compressed), True
        return content, False

    async def finish(self, plan):
        if self.text:
            self._decode(b'', final=True)
        self._flush()
        if self.result_id is None:
            self.result_id = self.activity.feed.add_message_atomic(
                state_message((TextChunk(self._top()),), self.activity.id, self.url))
        content = await self._content()
        planks = []
        no_compress = state.SETTINGS.inline.max_bytes_no_compress
        if plan.compress and content and self.text:
            if _compress_ready():
                content, done = await self._compress(content, plan)
                if not done:
                    content, cut = await self._cut(content, no_compress)
                    if cut:
                        planks.append(texts.text('plank_not_compressed', limit=no_compress))
            else:
                self.ctx.kernel_notify_atomic(SEVERITY_WARNING, VANISHED, {'size': self.received, 'limit': no_compress})
                content, cut = await self._cut(content, no_compress)
                if cut:
                    planks.append(texts.text('plank_vanished', limit=no_compress))
        if self.truncated:
            planks.insert(0, texts.text(plan.plank, limit=self.limit))
        if self.interrupted is not None:
            planks.append(texts.text('plank_interrupted', error=self.interrupted))
        if not content:
            content = (TextChunk(texts.text('plank_empty')),)
        final = (TextChunk(self._top()), *content, *(TextChunk(plank) for plank in planks),
                 TextChunk(texts.text('plank_bottom', url=self.url)))
        self.ctx.kernel_exchange_message_content_atomic(self.activity.id, self.result_id, final)
        _insert_before(self.activity, self.result_id,
                       text_message(texts.text('finished', size=self.received), self.activity.id))


async def download_inline_body(url, max_bytes=None, context=None, compress=None):
    """Тело `download_inline`: void — ответ эмерджентно последнее сообщение ленты (результат); отказ — текстом."""
    activity = me()
    url = checked_url(url)
    limit_cap = _cap(max_bytes)
    plan = _plan(_mode(compress))
    _clean(activity)
    try:
        stream = await http_stream.open_stream(url)
    except OSError as error:
        return texts.text('network', error=error)
    try:
        if not 200 <= stream.status < 300:
            return texts.text('http_status', status=stream.status)
        # Порог «без сжатия» бережёт контекст агента от сырого ТЕКСТА; к байтам он не относится — бинарь отдаётся до
        # общего потолка (решение владельца 03.11: `fetch` берёт pdf и картинки целиком на разбор).
        text = _is_text(stream.head.media_type)
        limit = limit_cap if plan.compress or not text else min(limit_cap,
                                                                 state.SETTINGS.inline.max_bytes_no_compress)
        job = _Job(activity, url, context, stream.head, limit)
        await job.receive(stream)
    finally:
        await stream.finish()
    await job.finish(plan)
    return None
