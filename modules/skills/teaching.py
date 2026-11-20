# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Загрузить навык в активность — одна функция под всеми тулами (`load_skill`, `load_skill_for`,
`load_skill_for_interroom`) и под дальней веткой межкомнатного (решение владельца 29.10: «do not repeat yourself»).

`prepare(ctx, entry, target_id)` собирает методичку и применяет права. Результат содержит чанки методички, отчёт
о повторном применении либо причину отказа. Пустой результат означает, что активность уже знает навык.

**Умная идемпотентность** (решение владельца 29.10). Навык у активности есть, только если:
- **проза** — в ленте цели есть сообщение, содержащее тело методички (после развёртки включений) подстрокой; пробелы
  с обеих сторон схлопнуты в один, поэтому шапка «Skill … loaded» и переносы строк не мешают, а обрезанная сжатием
  методичка не совпадёт — навык загрузится заново (законно);
- **права** — машина прав распознавателя (публичные функции по процедуре 060): каждый тул прав навыка разрешён, каждый
  запрет стоит, файл методички в папке навыка читается тулом папки. Ширину права по аргументам без значений не
  проверить: пачку навыка выдаёт Grant-API ролей, и расширение уже имевшегося права метки навыка не несёт — поэтому
  проверяется исход, а не метка. Нет модуля ролей — прав навык не выдаёт, проверять нечего; нет распознавателя — права
  не проверить, решает проза."""
import dataclasses
import os

from kernel.entities.chunks import TextChunk
from kernel.modules import FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
from kernel.notifications import SEVERITY_WARNING
from kernel.includes import IncludeError, IncludeLimitError, IncludeOptions, IncludeOutsideRootError
from modules.skills import grants, providers, state, texts
from modules.skills.shelf import catalog

INCLUDE_OUTSIDE = 'skills.include_outside'
IS_ALLOWED = 'recognizer_is_tool_allowed'


@dataclasses.dataclass(frozen=True)
class Prepared:
    chunks: tuple[str, ...] = ()
    report: str | None = None
    error: str | None = None
    dynamic: bool = False

    @property
    def noop(self):
        return not (self.chunks or self.report or self.error)


async def instruction(ctx, entry, *, notify=True):
    """Методичка с развёрнутыми включениями из папки навыка → `(текст, строки ответа)`; `notify=False` — без
    оповещения о включении наружу (вкладка «Скиллы» спрашивает часто, оповещение — дело загрузки)."""
    strict = IncludeOptions(root=entry.folder)
    try:
        return await ctx.kernel_expand_includes_async(entry.file.instruction, entry.folder, strict), []
    except IncludeOutsideRootError as error:
        if notify:
            ctx.kernel_notify_atomic(SEVERITY_WARNING, INCLUDE_OUTSIDE, f'навык {entry.name}: {error}')
        lines = [texts.text('include_outside', reason=error)]
    except IncludeLimitError as error:
        return entry.file.instruction, [texts.text('include_failed', reason=error)]
    except IncludeError as error:                        # нет файла, цикл: маркер на месте директивы
        lines = [texts.text('include_failed', reason=error)]
    lenient = IncludeOptions(root=entry.folder, on_missing='marker', on_cycle='marker')
    try:
        return await ctx.kernel_expand_includes_async(entry.file.instruction, entry.folder, lenient), lines
    except IncludeError as error:
        return entry.file.instruction, lines + [texts.text('include_failed', reason=error)]


def _flat(text):
    return ' '.join(text.split())


def has_prose(activity, text):
    """В ленте активности есть сообщение, содержащее `text` (пробелы схлопнуты)."""
    needle = _flat(text)
    if not needle:
        return True
    feed = activity.feed
    for index in range(feed.length_atomic()):
        message = feed.get_message_at_atomic(index)
        body = ''.join(chunk.text for chunk in message.chunks_non_atomic() if isinstance(chunk, TextChunk))
        if needle in _flat(body):
            return True
    return False


def _loaded_prose(ctx, entry, target_id):
    """Готовая динамическая проза лежит отдельным чанком помеченной методички."""
    for _message_id, message in ctx.kernel_find_messages_atomic(target_id, grants.SKILL_MARKER, entry.name):
        if message.meta.find_visible('type') == (True, 'tool'):
            continue
        chunks = message.chunks_non_atomic()
        if len(chunks) == 2 and all(isinstance(chunk, TextChunk) for chunk in chunks):
            yield chunks[1].text


def _allowed(ctx, target_id, tool):
    return ctx.kernel_call_module_function_atomic(grants.RECOGNIZER, IS_ALLOWED, target_id, tool).get('allowed')


def has_rights(ctx, entry, target_id):
    """Права навыка у цели на месте (машина прав распознавателя)."""
    if not grants._roles_ready(ctx):
        return True                                      # прав навык не выдаёт — проверять нечего
    found = grants._functions(ctx, grants.RECOGNIZER)
    if found.get(IS_ALLOWED) != FUNCTION_ATOMIC:
        return True                                      # права не проверить — решает проза
    for spec in entry.file.tools:
        info = ctx.kernel_find_tool_atomic(spec['tool'], True)
        if info is not None and dict(info[0].meta).get(grants.ONLY_DIRECT):
            continue                                     # навык его не выдаёт никогда
        if not _allowed(ctx, target_id, spec['tool']):
            return False
    for tool in entry.file.deny:
        if ctx.kernel_tool_exists_atomic(tool) and _allowed(ctx, target_id, tool):
            return False
    settings = state.SETTINGS.grant
    if settings.skill_folder_auto and ctx.kernel_tool_exists_atomic(settings.folder_tool) \
            and found.get(grants.CHECK_CALL) == FUNCTION_NON_ATOMIC:
        verdict = ctx.kernel_call_module_function_non_atomic(
            grants.RECOGNIZER, grants.CHECK_CALL, target_id, settings.folder_tool,
            {settings.folder_argument: os.path.join(entry.folder, catalog.SKILL_FILE)})
        if verdict.get('checked') and not verdict.get('allowed'):
            return False
    return True


async def prepare(ctx, entry, target_id):
    """Подготовить ответ загрузки навыка в активность `target_id`."""
    generation = ctx.kernel_get_feed_generation_atomic(target_id) if entry.file.replace_grants else None
    body, lines = await instruction(ctx, entry)
    try:
        entry, body, dynamic = await providers.resolve(ctx, entry, body, target_id)
    except providers.ProviderError as error:
        return Prepared(error=texts.text('provider_failed', name=entry.name, reason=error))
    target = ctx.kernel_find_activity_atomic(target_id)
    earlier_prose = tuple(_loaded_prose(ctx, entry, target_id)) if dynamic and target is not None else ()
    printed = target is not None and (body in earlier_prose if dynamic else has_prose(target, body))
    reapply = entry.file.replace_grants or (dynamic and state.SETTINGS.grant.reapply_dynamic)
    if printed and not reapply and has_rights(ctx, entry, target_id):
        return Prepared()
    if entry.file.replace_grants:
        try:
            lines += await grants.Granting(ctx, entry, target_id).replace(generation, first_load=not earlier_prose)
        except ValueError as error:
            return Prepared(error=texts.text('provider_failed', name=entry.name, reason=error))
    else:
        lines += await grants.Granting(ctx, entry, target_id).grant()
    if dynamic and printed:
        summary = texts.text('rights_reapplied', name=entry.name, target=target_id.value)
        return Prepared(report='\n'.join([summary] + lines))
    head = '\n'.join([texts.text('loaded', name=entry.name, folder=entry.folder)] + lines) + '\n\n'
    return Prepared(chunks=(head, body) if dynamic else (head + body,), dynamic=dynamic)


async def knows(ctx, entry, activity):
    """Вкладка «Скиллы»: динамическую методичку узнаём по ленте, без вызова владельца."""
    body, _lines = await instruction(ctx, entry, notify=False)
    if entry.file.dynamic_grants or providers.REFERENCE.search(body):
        return next(_loaded_prose(ctx, entry, activity.id), None) is not None
    return has_prose(activity, body) and has_rights(ctx, entry, activity.id)
