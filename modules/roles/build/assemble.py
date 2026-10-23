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
#: Доп-роли установки (полулокальный ключ модуля, на сообщениях основной пачки): пути файлов по порядку — «та же роль»
#: значит и тот же состав доп-ролей.
ADDITIONAL_KEY = 'roles.additional'
#: Подбор детализации (арх модуля v26.53-cf; решение 23.10, В3 — на сообщениях основной пачки): выбранный уровень и
#: остаток бюджета постоянки, токены (только когда окно модели известно).
LOD_KEY = 'roles.lod'
BUDGET_LEFT_KEY = 'roles.budget_left'
LOD_FLOOR = 'roles.lod_floor'
CONVENTION = 'roles.convention'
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
    additional: tuple = ()


def _notify(ctx, code, text, **fields):
    ctx.kernel_notify_atomic(SEVERITY_WARNING, code, {'text': text, **fields})


async def _prose_async(ctx, role, path, params, detail):
    try:
        prose = await ctx.kernel_expand_includes_async(role.prose, os.path.dirname(path))
    except IncludeError as error:
        raise RoleBuildError(f'the role {role.name}: an include of the prose fails ({error})') from None
    strict = dataclasses.replace(_PROSE_STRICT, lod=detail.lod)
    detail.counts.extend(ctx.kernel_get_template_lod_branch_counts_non_atomic(prose, strict))
    try:
        return await ctx.kernel_render_text_async(prose, params, strict)
    except RenderMissingKeyError as error:
        if state.SETTINGS.render.missing_policy == schema.MISSING_ERROR:
            raise RoleBuildError(f'the role {role.name}: the prose names a value nobody gave ({error})') from None
        if not detail.quiet:
            _notify(ctx, MISSING_KEY, f'роль {role.name} ({path}): в прозе ключ без значения, оставлен как есть: '
                                      f'{error}', role=role.name, path=path)
    except TextRenderError as error:
        raise RoleBuildError(f'the role {role.name}: the prose does not render ({error})') from None
    return await ctx.kernel_render_text_async(prose, params, dataclasses.replace(_PROSE_KEEP, lod=detail.lod))


@dataclasses.dataclass
class _Detail:
    """Проход сборки на уровне детализации `lod`: число веток блоков `{{#lod}}` всех шаблонов прохода — в `counts`;
    `quiet` — проход спуска (первый проход уже предупредил оператора о битых правах и ключах)."""
    lod: float = 1.0
    quiet: bool = False
    counts: list = dataclasses.field(default_factory=list)


def _message(text, kind, role_name, path, *, params, author, additional=None):
    message = Message((TextChunk(text),), author=author)
    message.meta.set_many(AREA_GLOBAL, [('type', kind), ('compress.disable', 1), ('no_forward', True)])
    pairs = [('role', role_name), ('role_filepath', path), (PARAMS_KEY, params)]
    if additional is not None:
        pairs.append((ADDITIONAL_KEY, list(additional)))
    message.meta.set_many(AREA_SEMILOCAL, pairs)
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


async def _rights_async(ctx, rights_list, source_name, path, missing_owners, detail=None):
    """Права в формате файла роли → тексты сообщений-прав (`rights.py`); тул, которого нет, — заметка и WARNING;
    мёртвое право — пометка и WARNING. `source_name` и `path` — для оповещений и заметок (у `extra_rights` пути нет)."""
    settings = state.SETTINGS
    language = settings.descriptions.inference_language
    detail = detail or _Detail()
    out = _Rights()
    for right in rights_list:
        found = ctx.kernel_find_tool_atomic(right['tool'], True)
        if found is None:
            out.texts.append(rights.unknown_text(source_name, right['tool']))
            out.unknown.append(right['tool'])
            if not detail.quiet:
                _notify(ctx, UNKNOWN_TOOL, f'роль {source_name} ({path}) даёт право на тул {right["tool"]}, а такого '
                                           f'тула нет', role=source_name, path=path, tool=right['tool'])
            continue
        info = found[0]
        kept = rights.taboo_kept(right, info, settings.taboo.auto_external)
        out.kept_by_tool[info.name] = kept
        text, broken = await rights.right_async(ctx, right, info, language, kept, missing_owners, lod=detail.lod,
                                                counts=detail.counts)
        if broken and not detail.quiet:
            _notify(ctx, INVALID, f'роль {source_name} ({path}): право на тул {right["tool"]} ничего не даст: '
                                  f'{"; ".join(broken)}', role=source_name, path=path, tool=right['tool'])
        if (ONLY_DIRECT, True) in info.meta:
            out.only_direct.append(right['tool'])
        out.texts.append(text)
        out.additional.extend(item for item in _additional(info) if item not in out.additional)
    return out


async def build_async(ctx, role, params=None, *, author=None, additional=(), window=None):
    """Аргумент «роль» (имя или абсолютный путь), параметры рендера и доп-роли → `RoleSet`; не роль (основная или любая
    доп-) — `RoleBuildError`. `window` — окно модели агента (`build/window.py`): подбор детализации (арх модуля,
    v26.53-cf) — постоянка на lod=1 больше `[lod].budget_fraction` окна → спуск шагом 1 / наибольшее число веток
    `{{#lod}}`; дно не влезло — минимум и WARNING `roles.lod_floor`. Окна нет — lod=1 без остатка."""
    if params is not None and not isinstance(params, dict):
        raise RoleBuildError('the role parameters are a dictionary «name → value»')
    settings = state.SETTINGS
    path, parsed = await locate_async(ctx, role)
    params = dict(params or {})
    state.CATALOG = await catalog.scan_async(ctx, True)  # резолвер анонсов ролей берёт готовое (060)
    state.PROVIDERS = providers.collect(ctx)            # и резолвер ключей провайдеров (060)
    extras = await _extras_async(ctx, additional, path)
    found = dict(parsed=parsed, path=path, params=params, author=author, extras=extras, missing=set())
    _check_convention(ctx, parsed, path, extras)
    detail = _Detail()
    messages, main_count = await _assemble_async(ctx, detail, **found)
    tokens, _uncounted = ctx.kernel_get_messages_tokens_non_atomic(messages)
    left = None
    if window is not None:
        budget = int(window * settings.lod.budget_fraction)
        widest = max(detail.counts, default=1)
        while tokens > budget and widest > 1 and detail.lod > 0:
            detail = _Detail(max(0.0, round(detail.lod - 1 / widest, 9)), quiet=True)
            messages, main_count = await _assemble_async(ctx, detail, **found)
            tokens, _uncounted = ctx.kernel_get_messages_tokens_non_atomic(messages)
        if tokens > budget:
            _notify(ctx, LOD_FLOOR, f'набор роли {parsed.name} — {tokens} токенов и на наименьшей детализации '
                                    f'(lod={detail.lod}) не влез в {budget} ([lod].budget_fraction окна {window}): '
                                    f'качество хуже — роль меньше расписана', role=parsed.name, tokens=tokens,
                    budget=budget)
        left = max(0, budget - tokens)
    for message in messages[:main_count]:          # мета детализации — на основной пачке (решение 23.10, В3)
        message.meta.set(AREA_SEMILOCAL, LOD_KEY, float(detail.lod))
        if left is not None:
            message.meta.set(AREA_SEMILOCAL, BUDGET_LEFT_KEY, left)
    if tokens > settings.grouping.token_budget:
        _notify(ctx, OVERFLOW, f'набор роли {parsed.name} — {tokens} токенов, больше бюджета '
                               f'[grouping].token_budget = {settings.grouping.token_budget}', role=parsed.name,
                tokens=tokens)
    return RoleSet(parsed.name, path, params, parsed.task_in_prose, tuple(messages),
                   tuple(extra_path for extra_path, _extra in extras))


def _check_convention(ctx, parsed, path, extras):
    """Конвенция ролей (решение архитектора 23.10): у каждой роли — право написать родителю, у верхней вместо него —
    спросить человека; создание агентов и «написать детям» — парой. Мягко: WARNING `roles.convention`, роль ставится;
    раз на состав прав (права доп-ролей — тоже права агента). Имена тулов — `[convention]`."""
    rule = state.SETTINGS.convention
    denied = set(parsed.deny).union(*(extra.deny for _path, extra in extras))
    granted = {right['tool'] for right in parsed.tools}.union(*({right['tool'] for right in extra.tools}
                                                               for _path, extra in extras)) - denied
    gaps = []
    if not granted & set(rule.parent_tools) and not granted & set(rule.user_tools):
        gaps.append(f'нет права написать родителю ({", ".join(rule.parent_tools)}) — и нет права спросить человека '
                    f'({", ".join(rule.user_tools)}), как у верхней роли')
    spawns, children = granted & set(rule.spawn_tools), granted & set(rule.child_tools)
    if spawns and not children:
        gaps.append(f'создаёт агентов ({", ".join(sorted(spawns))}), но не может им писать '
                    f'({", ".join(rule.child_tools)})')
    if children and not spawns:
        gaps.append(f'пишет детям ({", ".join(sorted(children))}), но не создаёт агентов ({", ".join(rule.spawn_tools)})')
    if gaps and state.WARNED.try_add(('convention', path, frozenset(granted)), True):
        _notify(ctx, CONVENTION, f'роль {parsed.name} ({path}) — вне конвенции ролей: {"; ".join(gaps)}',
                role=parsed.name, path=path)


async def _assemble_async(ctx, detail, *, parsed, path, params, author, extras, missing):
    """Один проход сборки на уровне `detail.lod` → `(сообщения, сколько из них — основная пачка)`; `missing` —
    владельцы без резолвера описаний, общие на все проходы (оповещение — раз за сборку)."""
    settings = state.SETTINGS
    prose = await _prose_async(ctx, parsed, path, params, detail)
    built = await _rights_async(ctx, parsed.tools, parsed.name, path, missing, detail)
    extras_built = [(extra_path, extra, await _rights_async(ctx, extra.tools, extra.name, extra_path, missing, detail))
                    for extra_path, extra in extras]
    if settings.taboo.deny_lethal_triad and not detail.quiet:
        kept = {(parsed.name, tool): value for tool, value in built.kept_by_tool.items()}
        for _extra_path, extra, extra_built in extras_built:
            kept.update(((extra.name, tool), value) for tool, value in extra_built.kept_by_tool.items())
        if kept:
            _check_triad(parsed.name, kept)
    texts = built.texts + [rights.deny_text(ctx, name) for name in parsed.deny]
    main = dict(params=params, author=author, additional=tuple(extra_path for extra_path, _extra in extras))
    messages = [_message(text, TYPE_TOOL, parsed.name, path, **main) for text in texts]
    messages.append(_message(prose, TYPE_SYSTEM, parsed.name, path, **main))
    messages.extend(_message(text, TYPE_SYSTEM, parsed.name, path, **main) for text in built.additional)
    main_count = len(messages)
    seen = list(built.additional)
    for extra_path, extra, extra_built in extras_built:
        # Доп-роль — только права и запреты (проза — нет: идентичность одна, арх §8 v26.53-d), своей пачкой.
        pack = dict(params={}, author=author)
        texts = extra_built.texts + [rights.deny_text(ctx, name) for name in extra.deny]
        messages.extend(_message(text, TYPE_TOOL, extra.name, extra_path, **pack) for text in texts)
        fresh = [item for item in extra_built.additional if item not in seen]
        seen.extend(fresh)
        messages.extend(_message(text, TYPE_SYSTEM, extra.name, extra_path, **pack) for text in fresh)
    return messages, main_count


async def _extras_async(ctx, additional, main_path):
    """Доп-роли по порядку без повторов (по пути файла) и без основной → кортеж `(путь, разбор)`; не роль —
    `RoleBuildError` всей установке."""
    out, seen = [], {main_path}
    for item in additional or ():
        found = await locate_async(ctx, item)
        if found[0] not in seen:
            seen.add(found[0])
            out.append(found)
    return tuple(out)


@dataclasses.dataclass(frozen=True)
class ExtraRights:
    """Слабые права `create_agent_extended`: свободные сообщения и тулы, раздача которых бесполезна или невозможна."""
    messages: tuple
    only_direct: tuple
    unknown: tuple


async def extra_rights_async(ctx, rights_list, *, author=None, strong=False, source='extra_rights'):
    """Права вне роли (формат права файла роли, уже проверенный) → сообщения `type=tool` **без** `role` /
    `role_filepath`: переживают смену роли (задумано). По умолчанию слабые (`extended_tool=true`, доп-права
    `create_agent_extended`): слабое работает только при сильном выше по родословной — раздать больше, чем есть у
    раздающего, невозможно по построению (пояс 1 арх модуля). `strong` — сильные: их кладёт в свою ленту сам доверенный
    код инструментальной активности (110 §4; `roles_build_rights`, решение 23.10)."""
    built = await _rights_async(ctx, rights_list, source, '-', set())
    labels = [('type', TYPE_TOOL)] + ([] if strong else [('extended_tool', True)])
    messages = []
    for text in built.texts:
        message = Message((TextChunk(text),), author=author)
        message.meta.set_many(AREA_GLOBAL, labels + [('compress.disable', 1), ('no_forward', True)])
        messages.append(message)
    return ExtraRights(tuple(messages), tuple(built.only_direct), tuple(built.unknown))
