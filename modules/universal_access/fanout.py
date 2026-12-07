# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Веер по источникам (арх, справблок §1–§3; ТЗ §3.2–§3.5): классификация → добыча дочерними тулами → извлечение.

Шаги пачки:
1. **Форма строки** (`classify.by_form`): камера — честный отказ (модуля периферии нет); схема `…://` — адрес; полный ID или короткое
   видимое имя чанка беседы — вложение (тело — сам чанк из области родословной вызывающего).
2. **Существует ли путь** — модуль файлов дочерними тулами `get_file_info` / `get_directory_info` (`format=yaml`:
   ответ данными, отказ — `{refused: …}`): файл, папка; нет — последнее имя пути как вложение; нет — «похоже на
   домен» → `https://…`; иначе — поиск.
3. **Добыча** (`[limits].max_parallel_sources` разом, сверх — очередь): адрес → `download_inline` с `compress=false`
   (сырые байты для извлечения, ТЗ §3.5); файл → `read_binary_file`; папка → `list_dir`;
   поиск → тул `web_search` (решение владельца 03.11). Нет тула-поставщика или модуля ролей — плашка по источнику и
   WARNING `universal_access.source_failed`, пачка продолжается.
4. **Извлечение** (`extract.py`) — у адресов, файлов и вложений; листинг папки и выдача поиска — уже единицы.

Права: на каждый дочерний тул — одно сильное право на всю пачку (`calls.grant`), до первого вызова этого тула.
Поэтому шаги идут фазами: сначала все проверки путей (право на проверку знает все пути пачки), потом вся добыча
(право на добычу знает все адреса, пути и запросы)."""
import asyncio
import dataclasses

from kernel.entities.chunks import BinaryChunk, TextChunk, binary_attachment_reference_value
from kernel.notifications import SEVERITY_WARNING
from modules.universal_access import calls, classify, extract, sections, state, texts
from modules.universal_access.assemble import Section
from sync.async_floor import AsyncSemaphore

SOURCE_FAILED = 'universal_access.source_failed'

FILE_INFO = 'get_file_info'
DIRECTORY_INFO = 'get_directory_info'
DOWNLOAD_INLINE = 'download_inline'
READ_BINARY = 'read_binary_file'
LIST_DIR = 'list_dir'
WEB_SEARCH = 'web_search'
YAML = 'yaml'
#: `download_inline` из `open`/`fetch` — без сжатия (решение владельца 03.11, ТЗ §3.5): извлекателю нужны сырые байты,
#: итог целиком жмёт обёртка `compress.result_prompt` самого `open`/`fetch`.
NO_COMPRESS = 'false'
SOURCE_KEY = 'source'
REFUSED = 'refused'

#: Какими тулами добывается вид источника и под каким словом он «недоступен» (арх §3: деградация по поставщикам).
SUPPLIERS = {classify.KIND_URL: ((DOWNLOAD_INLINE,), 'what_url'),
             classify.KIND_FILE: ((READ_BINARY,), 'what_local'),
             classify.KIND_DIRECTORY: ((LIST_DIR,), 'what_local'),
             classify.KIND_SEARCH: ((WEB_SEARCH,), 'what_search')}


@dataclasses.dataclass
class Job:
    """Источник по ходу пачки: как написан, вид, адрес; чанк вложения; добытое; плашки; причина провала."""
    number: int
    text: str
    kind: str = classify.KIND_UNKNOWN
    address: str = ''
    chunk: object = None
    chunks: tuple = ()
    planks: list = dataclasses.field(default_factory=list)
    failure: str | None = None
    #: Язык, на котором просить страницы (аргумент `language` тула; решения владельца 09.11) — `download_inline`.
    language: str = ''

    def fail(self, reason):
        self.failure = reason
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, SOURCE_FAILED, {'source': self.number, 'kind': self.kind})

    def section(self):
        return Section(self.number, self.kind, self.address or self.text, tuple(self.chunks), self.planks,
                       self.failure)


async def each(items, work):
    """`work(item)` по каждому, не больше `[limits].max_parallel_sources` разом; сверх — очередь семафора слоя."""
    gate = AsyncSemaphore(state.SETTINGS.limits.max_parallel_sources, name='universal_access.sources')

    async def one(item):
        async with gate.held(state.alive):
            await work(item)
    async with asyncio.TaskGroup() as group:
        for item in items:
            group.create_task(one(item))


def _tool_missing(tool):
    return not state.CTX.kernel_tool_exists_atomic(tool)


async def _grant(activity, tools, values, what):
    """Права на тулы поставщика → `None` (выданы) или текст, почему поставщик недоступен (`what` — ключ текста
    «сетевые / локальные источники / поисковые запросы»)."""
    missing = next((tool for tool in tools if _tool_missing(tool)), None)
    if missing is not None:
        return texts.text('no_tool', what=texts.text(what), tool=missing)
    for tool in tools:
        try:
            await calls.grant(activity, [(tool, values(tool))])
        except calls.RolesMissing:
            return texts.text('no_roles', what=texts.text(what), tool=tool)
        except calls.ChildRefusal as refusal:
            return texts.text('not_started', tool=tool, answer=str(refusal))
    return None


# --- шаг 1–2: классификация ---

def _by_form(activity, job):
    limit = state.SETTINGS.limits.source_max_chars
    if len(job.text) > limit:
        job.fail(texts.text('too_long', limit=limit))
        return
    job.kind = classify.by_form(job.text)
    job.address = job.text
    if job.kind == classify.KIND_CAMERA:
        job.fail(texts.text('camera'))
    elif job.kind == classify.KIND_INLINE:
        reference = binary_attachment_reference_value(job.text)
        result = state.CTX.kernel_resolve_binary_chunk_atomic(activity.emitter_id or activity.id, reference)
        if result.ambiguous:
            job.fail(texts.text('ambiguous_id', name=reference))
            return
        job.chunk = result.chunk
        if job.chunk is None and reference == job.text:
            job.chunk = classify.find_inline(state.CTX, activity, job.text, text_id=reference.partition('.')[0])
        if job.chunk is None:
            job.fail(texts.text('missing_id', name=reference))
    elif job.kind == classify.KIND_PATH and not classify.has_path_separator(job.text):
        chunk = classify.find_inline(state.CTX, activity, job.text)
        if chunk is not None:
            job.kind, job.chunk = classify.KIND_INLINE, chunk


def _data(answer):
    """Ответ тула файлов с `format=yaml` → словарь или `None` (отказ, не данные)."""
    try:
        value = state.CTX.kernel_load_yaml_non_atomic(answer.text())
    except ValueError:
        return None
    return value if isinstance(value, dict) and REFUSED not in value else None


async def _probe(activity, job, probing):
    if probing:
        try:
            found = _data(await calls.call(activity, FILE_INFO, (('path', job.text), ('format', YAML))))
            if found is not None:
                job.kind, job.address = classify.KIND_FILE, str(found.get('path') or job.text)
                return
            found = _data(await calls.call(activity, DIRECTORY_INFO, (('path', job.text), ('format', YAML))))
            if found is not None:
                job.kind, job.address = classify.KIND_DIRECTORY, str(found.get('path') or job.text)
                return
        except calls.ChildRefusal:
            pass                       # проверить путь нельзя — дальше по канону: вложение, домен, поиск
    chunk = classify.find_inline(state.CTX, activity, classify.basename(job.text))
    if chunk is not None:
        job.kind, job.chunk = classify.KIND_INLINE, chunk
    elif classify.looks_like_path(job.text):
        # Путь, которого нет, — не запрос в сеть (решение владельца 03.11): локальное имя в поиск не утекает.
        job.kind = classify.KIND_FILE
        job.fail(texts.text('no_such_path', path=job.text))
    elif classify.looks_like_domain(job.text):
        job.kind, job.address = classify.KIND_URL, classify.as_url(job.text)
    else:
        job.kind = classify.KIND_SEARCH


async def classify_all(activity, jobs):
    for job in jobs:
        _by_form(activity, job)
    pending = [job for job in jobs if job.failure is None and job.kind == classify.KIND_PATH]
    if not pending:
        return
    paths = [job.text for job in pending]
    refused = await _grant(activity, (FILE_INFO, DIRECTORY_INFO), lambda tool: {'path': paths, 'format': [YAML]},
                           'what_local')

    async def probe(job):
        await _probe(activity, job, refused is None)
        if refused is not None and job.kind == classify.KIND_FILE and job.failure is not None:
            job.failure = refused  # путь нечем проверить (нет модуля файлов или права): причина — поставщик недоступен
    await each(pending, probe)


# --- шаг 3–4: добыча и извлечение ---

def _arguments(job):
    # CANON-QUESTION: ветка «сервер заявил размер больше потолка inline → `download` во временный файл в temp/ запуска»
    # (ТЗ §3.3) не сделана: temp/ ребёнка — его собственная лента и умирает с ним; размер сервера тул узнаёт
    # только текстом `get_size`. Обрезки текста на 16 КиБ больше нет: длинный текст `download_inline` отдаёт вложением
    # целиком (решения владельца 06.11) — до `[inline].max_bytes` (30 МиБ). Отчёт захода, «Вопросы архитектору».
    if job.kind == classify.KIND_URL:
        language = (('language', job.language),) if job.language else ()
        return {DOWNLOAD_INLINE: (('url', job.address), ('compress', NO_COMPRESS)) + language}
    if job.kind == classify.KIND_FILE:
        return {READ_BINARY: (('path', job.address),)}
    if job.kind == classify.KIND_DIRECTORY:
        return {LIST_DIR: (('path', job.address),)}
    if job.kind == classify.KIND_SEARCH:
        return {WEB_SEARCH: (('query', job.address),)}
    return {}


async def _grant_fetch(activity, jobs):
    """Права на добычу — по тулу на всю пачку; поставщик недоступен — провал его источников."""
    for kind, (tools, what) in SUPPLIERS.items():
        mine = [job for job in jobs if job.failure is None and job.kind == kind]
        if not mine:
            continue

        def values(tool, mine=mine):
            out = {}
            for job in mine:
                for name, value in _arguments(job).get(tool, ()):
                    out.setdefault(name, []).append(value)
            return out
        refused = await _grant(activity, tools, values, what)
        if refused is not None:
            for job in mine:
                job.fail(refused)


async def _extracted(job, chunks, multimodal, cap):
    """Добытые чанки → извлечённые. Плашка поставщика о вложении (скачивание: «отдан вложением X, прочитать open/fetch»;
    «прислано сжатым — вложением X») к ответу не относится, если само вложение здесь же разобрано: агенту открывать
    нечего. Такая плашка — текст без подсказки типа с видимым именем разобранного чанка (имя — идентификатор чанка,
    другого текста с ним в ответе поставщика нет)."""
    out = []
    taken = set()
    for chunk in chunks:
        if isinstance(chunk, BinaryChunk) or isinstance(chunk, TextChunk) and chunk.type_hint:
            base = job.address if job.kind == classify.KIND_URL else ''
            made, planks = await extract.extract(chunk, multimodal, cap, base)
            if isinstance(chunk, BinaryChunk) and chunk not in made:
                taken.add(chunk.visible_name)
            out.extend(made)
            job.planks.extend(planks)
        else:
            out.append(chunk)
    if taken:
        out = [chunk for chunk in out if not (isinstance(chunk, TextChunk) and not chunk.type_hint
                                              and any(name in chunk.text for name in taken))]
    return tuple(out)


async def _fetch(activity, job, multimodal, cap, scan):
    if job.kind == classify.KIND_INLINE:
        job.chunks = await _extracted(job, (job.chunk,), multimodal, cap)
        return
    try:
        answers = [(tool, await calls.call(activity, tool, arguments))
                   for tool, arguments in _arguments(job).items()]
    except calls.ChildRefusal as refusal:
        job.fail(str(refusal))
        return
    tool, first = answers[0]
    if job.kind == classify.KIND_URL and SOURCE_KEY not in first.meta:
        job.fail(texts.text('tool_said', tool=tool, answer=first.text() or '—'))
    elif job.kind == classify.KIND_FILE and not any(isinstance(chunk, BinaryChunk) for chunk in first.chunks):
        job.fail(texts.text('tool_said', tool=tool, answer=first.text() or '—'))
    elif scan is not None:
        chunk = next(chunk for chunk in first.chunks if isinstance(chunk, BinaryChunk))
        job.chunks = await sections.read(chunk, cap, scan, (job.address,))
        job.planks.extend(scan.notes)
    elif job.kind in (classify.KIND_URL, classify.KIND_FILE):
        job.chunks = await _extracted(job, first.chunks, multimodal, cap)
    else:
        job.chunks = tuple(chunk for _tool, answer in answers for chunk in answer.chunks)


async def fetch_all(activity, jobs, multimodal, cap, *, scan=None):
    """Добыча и извлечение; `cap` — потолок байтов ответа (текст из байтов читается не дальше него)."""
    await _grant_fetch(activity, jobs)
    alive = [job for job in jobs if job.failure is None]
    await each(alive, lambda job: _fetch(activity, job, multimodal, cap, scan))
