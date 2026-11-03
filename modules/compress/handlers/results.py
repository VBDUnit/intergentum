# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сжатие ответов тулов по пометке `compress.result_prompt` (арх §8, `compress_text`, «декларативный путь»; 044 §5;
ТЗ `module_compress` С5).

Как вплетено (решение архитектора 28.10): синхронные подписки на «перед созданием инструментальной активности» и
«восстанавливается инструментальная активность» — ядро несёт в нагрузке тело запуска подменяемым. У тула с пометкой
обработчик отдаёт обёртку над этим телом; без пометки — ничего не делает. Ядро не знает, зачем подменяют.

Обёртка: тело отвечает → шаблон пометки рендерится аргументами этого вызова (текст — значением, чанки — видимыми
именами, секретные — заглушкой; глобальные не подставляются; неизвестный ключ — ошибка рендера) → ответ жмётся
`compress_chunks` политикой по умолчанию, отрендеренный промпт — контекст вызова (`{{chunk.meta.result_prompt}}` в
шаблонах и параметрах политики). Сжатие идёт задачей модуля сжатия (акты — его, не тула). Пустой шаблон пометки — `[result].default_prompt` настроек. Ключ шаблона, которого нет
среди аргументов тула, — WARNING `compress.result_prompt_bad_template` (раз на тул и шаблон) и ответ как есть.
Политика не достигла целей или обёртка упала — ответ как есть (падение — доклад ядру). Ответ-сообщение (`Message`)
жмётся, если вся его мета — глобальные ключи из `[result].carry_meta` (`import`, `export`, `source`: метки
происхождения переезжают на сжатый ответ — решение владельца 03.11); иная мета — ответ как есть; пустой — как есть."""
import asyncio
import dataclasses

from kernel.activities import ToolCreatePayload
from kernel.entities.chunks import Chunk, TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.events import HandlerResult
from kernel.notifications import SEVERITY_WARNING
from kernel.render import RenderMissingKeyError, TextRenderError, TextRenderOptions
from kernel.tools import SECRET_PLACEHOLDER, ToolNotFoundError
from modules.compress import state

PROMPT_KEY = 'compress.result_prompt'
#: Ключ меты контекста вызова, под которым отрендеренный промпт виден правилам политики.
CONTEXT_KEY = 'result_prompt'
BAD_TEMPLATE = 'compress.result_prompt_bad_template'
CHUNKS_KIND = 'chunks'
_PROMPT_OPTIONS = TextRenderOptions(substitute_globals=False, lod=1.0, missing_policy='error')


@dataclasses.dataclass(frozen=True)
class _Marked:
    """Тул с пометкой: имя, шаблон промпта, свой ли шаблон (не умолчание настроек), аргументы регистрации."""
    name: str
    template: str
    own: bool
    arguments: tuple


def _marked(tool_name):
    if not tool_name:
        return None
    try:
        info = state.CTX.kernel_get_tool_info_atomic(tool_name)
    except ToolNotFoundError:
        return None
    for key, value in info.meta:
        if key == PROMPT_KEY and isinstance(value, str):
            return _Marked(info.name, value or state.SETTINGS.result.default_prompt, bool(value),
                           tuple(info.arguments))
    return None


def on_tool_creating(payload):
    """«Перед созданием инструментальной активности»: тул с пометкой — тело в обёртку (аргументы — у вызова).

    Вливание снимка выпускает то же событие для восстанавливаемых активностей нагрузкой `ActivityPayload`
    (`restored=True`) — без тела: тело воскрешения оборачивает `on_tool_restoring`. Здесь такую нагрузку пропускаем
    (найдено перемоткой 03.11: `payload.body` у `ActivityPayload` нет — падение критического модуля роняло систему)."""
    if payload.restored or not isinstance(payload, ToolCreatePayload):
        return None
    marked = _marked(getattr(payload.params, 'tool_name', None))
    if marked is None or payload.body is None:
        return None
    original = payload.body

    async def wrapped(**arguments):
        return await _compress_answer(marked, await original(**arguments), arguments)
    return HandlerResult.substitute(body=wrapped)


def on_tool_restoring(payload):
    """«Восстанавливается инструментальная активность»: та же обёртка над телом воскрешения (аргументы — из записи,
    секретные в ней уже заглушкой)."""
    marked = _marked(payload.tool_name)
    if marked is None or payload.body is None:
        return None
    original = payload.body
    arguments = dict(payload.arguments)

    async def wrapped():
        return await _compress_answer(marked, await original(), arguments)
    return HandlerResult.substitute(body=wrapped)


def _chunks(answer):
    if isinstance(answer, str):
        return (TextChunk(answer),) if answer else ()
    if isinstance(answer, Chunk):
        return (answer,)
    if isinstance(answer, (tuple, list)) and all(isinstance(item, (str, Chunk)) for item in answer):
        return tuple(TextChunk(item) if isinstance(item, str) else item for item in answer)
    return ()


def _data(marked, arguments):
    """Аргументы вызова для шаблона: текст — значением, чанки — видимыми именами, секретные — заглушкой; объявленный,
    но не переданный — пустой строкой (необязательный аргумент — не ошибка шаблона)."""
    kinds = {argument.name: argument for argument in marked.arguments}
    placeholder = SECRET_PLACEHOLDER.get(_language(), SECRET_PLACEHOLDER['en'])
    data = {name: '' for name in kinds}
    for name, value in arguments.items():
        argument = kinds.get(name)
        if argument is not None and argument.secret:
            data[name] = placeholder
        elif argument is not None and argument.kind == CHUNKS_KIND and isinstance(value, (tuple, list)):
            data[name] = ', '.join(getattr(chunk, 'visible_name', str(chunk)) for chunk in value)
        else:
            data[name] = value
    return data


def _language():
    found, value = state.CTX.kernel_global_try_get_atomic('kernel_language')
    return value if found and isinstance(value, str) else 'en'


def _warn_template(marked, reason):
    if state.WARNED.try_add((BAD_TEMPLATE, marked.name, marked.template), True):
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, BAD_TEMPLATE, {
            'text': f'шаблон сжатия ответа тула «{marked.name}» не годится ({reason}) — ответы этого тула не жмутся',
            'tool': marked.name})


async def _prompt(marked, arguments):
    """Отрендеренный промпт либо `None` (шаблон плох — предупреждение). Свой шаблон тула сверяется заранее: ключ, которого
    нет среди аргументов, — ошибка автора; шаблон по умолчанию — нет (`{{context|…}}` честно уходит в запасной текст)."""
    ctx = state.CTX
    names = {argument.name for argument in marked.arguments}
    unknown = sorted({name.split('.')[0] for name in ctx.kernel_get_template_data_names_non_atomic(marked.template)
                      if name.split('.')[0] not in names}) if marked.own else ()
    if unknown:
        _warn_template(marked, f'ключи {unknown} — не аргументы тула')
        return None
    try:
        return await ctx.kernel_render_text_async(marked.template, _data(marked, arguments), _PROMPT_OPTIONS)
    except (RenderMissingKeyError, TextRenderError) as error:
        _warn_template(marked, str(error))
        return None


async def _compress_task(marked, chunks, arguments):
    """Работа сжатия ответа — задачей модуля сжатия, не в теле чужого тула: политики и дополнения читаются актами
    `fs.*`, а тулу без флага внешнего взаимодействия ядро акты не даёт (и давать не должно — это работа модуля)."""
    prompt = await _prompt(marked, arguments)
    if prompt is None:
        return None
    from modules.compress.public import api
    compressed, report = await api.compress_chunks(chunks, None, {CONTEXT_KEY: prompt})
    return tuple(compressed) if report['success'] else None


def _carried(message):
    """Ответ-сообщение → `(чанки, переносимые метки)` или `None`. Сжатие переносит на сжатый ответ только глобальные
    метки из `[result].carry_meta` (решение владельца 03.11: происхождение — `import` / `export` / `source` — не
    теряется); у сообщения есть иная мета — не жмём, как прежде (мету вне списка сжатие не переносит)."""
    wanted = {name.casefold() for name in state.SETTINGS.result.carry_meta}
    carried = []
    for key in message.meta.keys():
        if key.area != AREA_GLOBAL or key.name not in wanted:
            return None
        carried.append((key.name, message.meta.get(AREA_GLOBAL, key.name)))
    chunks = tuple(message.chunks_non_atomic())
    return (chunks, tuple(carried)) if chunks else None


async def _compress_answer(marked, answer, arguments):
    carried = ()
    if isinstance(answer, Message):
        found = _carried(answer)
        if found is None:
            return answer
        chunks, carried = found
    else:
        chunks = _chunks(answer)
    if not chunks:
        return answer
    ctx = state.CTX
    handle = ctx.kernel_spawn_task_non_atomic(_compress_task, marked, chunks, arguments,
                                              name=f'compress.result:{marked.name}', awaited=True)
    try:
        compressed = await handle.result_async(lambda: ctx.is_alive)
    except asyncio.CancelledError:
        handle.cancel()              # тул отменили — сжатие его ответа никому не нужно
        raise
    except Exception as error:      # канон арх §8: падение обёртки — доклад и ответ как есть (тул не ломается)
        ctx.kernel_report_error_non_atomic(error, 'tool_body_error')
        return answer
    if compressed is None:
        return answer
    if isinstance(answer, Message):
        result = Message(compressed, author=answer.author)
        for name, value in carried:
            result.meta.set(AREA_GLOBAL, name, value)
        return result
    return compressed
