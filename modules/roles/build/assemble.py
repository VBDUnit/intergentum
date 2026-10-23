# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сборка набора сообщений роли — `roles_build` (ТЗ 2.5 §2.6; решения архитектора 22.10, Ро5).

Сборка асинхронная и вне замка, без иллюзий атомарности: GIL может быть выключен, и между любыми двумя строками
реестры тулов, ленты и глобальные меняются — описания в наборе — снимок на момент сборки («цена заморозки»), а
когерентность установки даёт одна атомарная операция ядра у того, кто ставит набор. Сборка ленты не трогает: результат
— свободные сообщения в порядке «права и запреты → проза роли → `additionalmessages`».

Шаги: найти и прочитать файл → развернуть включения в прозе → отрисовать прозу (данные — параметры вызова, глобальные
— да; ненайденный ключ — по `[render].missing_policy`) → права (`rights.py`) и запреты → смертельная триада по
настройке → `additionalmessages` тулов без повторов → мета всем → бюджет токенов."""
import dataclasses
import os

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.includes import IncludeError
from kernel.notifications import SEVERITY_WARNING
from kernel.render import RenderMissingKeyError, TextRenderError, TextRenderOptions
from modules.roles import catalog, schema, state
from modules.roles.build import providers, rights
from modules.roles.build.errors import RoleBuildError
from modules.roles.build.locate import locate_async

TYPE_TOOL = 'tool'
TYPE_SYSTEM = 'system'
ADDITIONAL = 'additionalmessages'
#: Параметры, с которыми роль собрана (полулокальный ключ модуля): «та же роль с теми же параметрами» — повтор
#: назначения ничего не делает (идемпотентность `assign_role`, канон v26.69).
PARAMS_KEY = 'roles.params'
ONLY_DIRECT = 'only_direct_resolution'
INVALID = 'roles.role_file_invalid'
UNKNOWN_TOOL = 'roles.unknown_tool_in_role'
MISSING_KEY = 'roles.render_missing_key'
OVERFLOW = 'roles.grouping_overflow'
_PROSE_STRICT = TextRenderOptions(substitute_globals=True, missing_policy='error')
_PROSE_KEEP = TextRenderOptions(substitute_globals=True, missing_policy='keep')


@dataclasses.dataclass(frozen=True)
class RoleSet:
    """Собранная роль: имя из шапки, абсолютный путь файла, параметры рендера, свободные сообщения набора."""
    name: str
    path: str
    params: dict
    task_in_prose: bool
    messages: tuple


def _notify(ctx, code, text, **fields):
    ctx.kernel_notify_atomic(SEVERITY_WARNING, code, {'text': text, **fields})


async def _prose_async(ctx, role, path, params):
    try:
        prose = await ctx.kernel_expand_includes_async(role.prose, os.path.dirname(path))
    except IncludeError as error:
        raise RoleBuildError(f'the role {role.name}: an include of the prose fails ({error})') from None
    try:
        return await ctx.kernel_render_text_async(prose, params, _PROSE_STRICT)
    except RenderMissingKeyError as error:
        if state.SETTINGS.render.missing_policy == schema.MISSING_ERROR:
            raise RoleBuildError(f'the role {role.name}: the prose names a value nobody gave ({error})') from None
        _notify(ctx, MISSING_KEY, f'роль {role.name} ({path}): в прозе ключ без значения, оставлен как есть: {error}',
                role=role.name, path=path)
    except TextRenderError as error:
        raise RoleBuildError(f'the role {role.name}: the prose does not render ({error})') from None
    return await ctx.kernel_render_text_async(prose, params, _PROSE_KEEP)


def _message(text, kind, role_name, path, params, author):
    message = Message((TextChunk(text),), author=author)
    message.meta.set_many(AREA_GLOBAL, [('type', kind), ('compress.disable', 1), ('no_forward', True)])
    message.meta.set_many(AREA_SEMILOCAL, [('role', role_name), ('role_filepath', path), (PARAMS_KEY, params)])
    return message


def _additional(info):
    for key, value in info.meta:
        if key == ADDITIONAL:
            return (value,) if isinstance(value, str) else tuple(item for item in value if isinstance(item, str))
    return ()


def _check_triad(role_name, kept_by_tool):
    broken = [taboo for taboo in rights.TABOOS if any(taboo not in kept for kept in kept_by_tool.values())]
    if len(broken) == len(rights.TABOOS):
        raise RoleBuildError(f'the role {role_name} is not built: its tools make up the lethal triad (each of '
                             f'{", ".join(rights.TABOOS)} is broken by some tool) and the triad is denied')


@dataclasses.dataclass
class _Rights:
    """Собранные права одного источника (роль или `extra_rights`): тексты по порядку, соблюдённые табу по тулу,
    `additionalmessages` без повторов, имена тулов с `only_direct_resolution`."""
    texts: list = dataclasses.field(default_factory=list)
    kept_by_tool: dict = dataclasses.field(default_factory=dict)
    additional: list = dataclasses.field(default_factory=list)
    only_direct: list = dataclasses.field(default_factory=list)
    unknown: list = dataclasses.field(default_factory=list)


async def _rights_async(ctx, rights_list, source_name, path, missing_owners):
    """Права в формате файла роли → тексты сообщений-прав (`rights.py`); тул, которого нет, — заметка и WARNING;
    мёртвое право — пометка и WARNING. `source_name` и `path` — для оповещений и заметок (у `extra_rights` пути нет)."""
    settings = state.SETTINGS
    language = settings.descriptions.inference_language
    out = _Rights()
    for right in rights_list:
        found = ctx.kernel_find_tool_atomic(right['tool'], True)
        if found is None:
            out.texts.append(rights.unknown_text(source_name, right['tool']))
            out.unknown.append(right['tool'])
            _notify(ctx, UNKNOWN_TOOL, f'роль {source_name} ({path}) даёт право на тул {right["tool"]}, а такого тула '
                                       f'нет', role=source_name, path=path, tool=right['tool'])
            continue
        info = found[0]
        kept = rights.taboo_kept(right, info, settings.taboo.auto_external)
        out.kept_by_tool[info.name] = kept
        text, broken = await rights.right_async(ctx, right, info, language, kept, missing_owners)
        if broken:
            _notify(ctx, INVALID, f'роль {source_name} ({path}): право на тул {right["tool"]} ничего не даст: '
                                  f'{"; ".join(broken)}', role=source_name, path=path, tool=right['tool'])
        if (ONLY_DIRECT, True) in info.meta:
            out.only_direct.append(right['tool'])
        out.texts.append(text)
        out.additional.extend(item for item in _additional(info) if item not in out.additional)
    return out


async def build_async(ctx, role, params=None, *, author=None):
    """Аргумент «роль» (имя или абсолютный путь) и параметры рендера → `RoleSet`; не роль — `RoleBuildError`."""
    if params is not None and not isinstance(params, dict):
        raise RoleBuildError('the role parameters are a dictionary «name → value»')
    settings = state.SETTINGS
    path, parsed = await locate_async(ctx, role)
    params = dict(params or {})
    prose = await _prose_async(ctx, parsed, path, params)
    state.CATALOG = await catalog.scan_async(ctx, True)  # резолвер анонсов ролей берёт готовое (060)
    state.PROVIDERS = providers.collect(ctx)            # и резолвер ключей провайдеров (060)
    built = await _rights_async(ctx, parsed.tools, parsed.name, path, set())
    if settings.taboo.deny_lethal_triad and built.kept_by_tool:
        _check_triad(parsed.name, built.kept_by_tool)
    texts = built.texts + [rights.deny_text(ctx, name) for name in parsed.deny]
    messages = [_message(text, TYPE_TOOL, parsed.name, path, params, author) for text in texts]
    messages.append(_message(prose, TYPE_SYSTEM, parsed.name, path, params, author))
    messages.extend(_message(text, TYPE_SYSTEM, parsed.name, path, params, author) for text in built.additional)
    tokens, _uncounted = ctx.kernel_get_messages_tokens_non_atomic(messages)
    if tokens > settings.grouping.token_budget:
        _notify(ctx, OVERFLOW, f'набор роли {parsed.name} — {tokens} токенов, больше бюджета '
                               f'[grouping].token_budget = {settings.grouping.token_budget}', role=parsed.name,
                tokens=tokens)
    return RoleSet(parsed.name, path, params, parsed.task_in_prose, tuple(messages))


@dataclasses.dataclass(frozen=True)
class ExtraRights:
    """Слабые права `create_agent_extended`: свободные сообщения и тулы, раздача которых бесполезна или невозможна."""
    messages: tuple
    only_direct: tuple
    unknown: tuple


async def extra_rights_async(ctx, rights_list, *, author=None):
    """Доп-права (формат права файла роли, уже проверенный) → сообщения `type=tool` с `extended_tool=true` **без**
    `role` / `role_filepath`: переживают смену роли (задумано). Слабое право работает только при сильном выше по
    родословной — раздать больше, чем есть у раздающего, невозможно по построению (пояс 1 арх модуля)."""
    built = await _rights_async(ctx, rights_list, 'extra_rights', '-', set())
    messages = []
    for text in built.texts:
        message = Message((TextChunk(text),), author=author)
        message.meta.set_many(AREA_GLOBAL, [('type', TYPE_TOOL), ('extended_tool', True), ('compress.disable', 1),
                                            ('no_forward', True)])
        messages.append(message)
    return ExtraRights(tuple(messages), tuple(built.only_direct), tuple(built.unknown))
