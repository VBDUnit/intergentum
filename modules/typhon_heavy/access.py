# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Правила доступа скрипта к путям на один запуск (арх II.6.5 «Что модуль обязан сделать», II.7.2, II.7.7).

Агент объявляет реальные пути аргументом `paths` строками «путь режим» (`r` / `w` / `rw` → режимы слоя правил `ro` /
`wo` / `rw`); роль ограничивает этот аргумент обычным утверждением. Путь проверяется так, как написан: `.` и `..` —
отказ, а не нормализация. Относительный путь достраивается от рабочей папки, зафиксированной при создании
инструментальной активности. Канонизация — текстовая (`kernel_sanitize_path_atomic`): зрячая канонизация со ссылками
живет у модуля файлов.

Встроенные правила ленты выдаются на конкретную активность через модуль files.

Правило папки системных шрифтов ОС (только чтение) модуль ставит сам, рядом с лентовыми точками (решение владельца
03.11, `fonts`): скрипты, рисующие текст, видят шрифты ОС; фильтр двери шрифтов (файл шрифта, без подкаталогов на
Windows и macOS, ссылки — после разыменования) стоит в обработчике канала. Объявил агент ровно этот путь сам — правило
модуля не ставится (двух правил на путь не будет), фильтр двери действует всё равно.

Равные повторы и эквивалентные буквальные поддеревья сворачиваются до передачи воркеру. Конфликты режимов
отклоняются с позициями обеих записей. Библиотека проверяет полученный набор. Пустой набор законен."""
from kernel.acts import names as act_names
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.tools import NotInToolBodyError
from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
from modules.typhon_heavy import state
from modules.typhon_heavy.host import WINDOWS
from modules.typhon_heavy.lib.path_access import BASE_KEY
from modules.typhon_heavy.lib.path_access.tree import declarations, effective_rules, outside_projection, path_key, spell_absolute
from modules.typhon_heavy.schema import SYSTEM_FONTS

FILES_MODULE = 'files'
#: Режим папки системных шрифтов ОС — только чтение (решение владельца 03.11).
FONTS_MODE = 'ro'
WORKING_DIR_VARIABLE = 'working_dir'
ROOT = '/'
#: Потолок поля fs_rules кадра RUN TyphonHeavy 0.11.1. В него входят правила ленты и шрифтов.
MAX_EFFECTIVE_RULES = 256


class PathsError(ValueError):
    """Превышен предел правил файловой системы."""


def working_dir():
    found, value = state.CTX.kernel_global_try_get_atomic(WORKING_DIR_VARIABLE)
    return value if found and isinstance(value, str) and state.CTX.kernel_is_absolute_path_atomic(value) else None


def bind_working_dir(payload):
    activity = state.CTX.kernel_find_activity_atomic(payload.activity_id)
    if activity is not None and activity.tool_owner == 'typhon_heavy' and activity.tool_name in ('run_python', 'run_python_file'):
        activity.meta.set(AREA_SEMILOCAL, BASE_KEY, working_dir())


def _active_base():
    try:
        activity = state.CTX.kernel_get_current_activity_atomic()
    except NotInToolBodyError:
        return working_dir()
    return activity.meta.get(AREA_SEMILOCAL, BASE_KEY)


async def automatic_paths(calls):
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic('files'):
        return None
    if not any(fn.name == 'allowed_working_directory' and fn.function_class == FUNCTION_ASYNC
               for fn in ctx.kernel_get_module_public_functions_atomic('files')):
        return None
    base = _active_base()
    if base and state.FONTS is not None and state.FONTS.covers(base):
        return await ctx.kernel_call_module_function_async('files', 'allowed_working_directory', base, calls,
                                                            read_only=True)
    return await ctx.kernel_call_module_function_async('files', 'allowed_working_directory', base, calls)


def feed_directories():
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(FILES_MODULE):
        return ()
    if not any(fn.name == 'feed_directories' and fn.function_class == FUNCTION_ATOMIC
               for fn in ctx.kernel_get_module_public_functions_atomic(FILES_MODULE)):
        return ()
    return ctx.kernel_call_module_function_atomic(FILES_MODULE, 'feed_directories')


class AttachmentProjectionError(ValueError):
    """The selected inputs no longer correspond to the call's first message."""


def checked_input_filenames(attachments):
    """Check selected IDs in this call and get one Files name per distinct binary input."""
    ctx = state.CTX
    texts = {chunk.id for chunk in attachments if isinstance(chunk, TextChunk)}
    if texts:
        # Text inputs have no Files projection. Check only this call, without resolving a lost ID in an ancestor.
        activity = ctx.kernel_get_current_activity_atomic()
        messages = ctx.kernel_get_feed_messages_non_atomic(activity.id, max_count=1)
        present = {chunk.id for message in messages for chunk in message.chunks_non_atomic()
                   if isinstance(chunk, TextChunk) and chunk.identifier_generated}
        if not texts.issubset(present):
            raise AttachmentProjectionError('Selected inputs no longer match the text attachments of this call')
    sources = {chunk.id: chunk for chunk in attachments if isinstance(chunk, BinaryChunk)}
    if not sources:
        return {}
    if not ctx.kernel_module_exists_atomic(FILES_MODULE) or not any(
            fn.name == 'feed_input_files' and fn.function_class == FUNCTION_NON_ATOMIC
            for fn in ctx.kernel_get_module_public_functions_atomic(FILES_MODULE)):
        raise AttachmentProjectionError('Files cannot report the selected attachment filenames')
    files = ctx.kernel_call_module_function_non_atomic(FILES_MODULE, 'feed_input_files')
    placed = {chunk.id: (chunk, name) for chunk, name in files}
    if (len(placed) != len(files) or placed.keys() != sources.keys()
            or any(chunk.body_token != sources[key].body_token or chunk.extension != sources[key].extension
                   for key, (chunk, _) in placed.items())):
        raise AttachmentProjectionError('Selected inputs no longer match their placement in the attachment directory')
    return {chunk.attachment_reference: placed[key][1] for key, chunk in sources.items()}


def _declared(paths_text, base_dir, fold=False, *, corrections=None):
    ctx = state.CTX
    return declarations(paths_text, lambda entry: spell_absolute(entry, base_dir, ctx.kernel_is_absolute_path_atomic,
                                                                 ctx.kernel_sanitize_path_atomic),
                        fold=fold, corrections=corrections)


class FontWriteError(ValueError):
    """A declaration asks to write into the protected system font tree."""


def font_rule(declared, fold):
    """Правило папки шрифтов ОС «только чтение» (`[]` — папка этой ОС неизвестна или агент объявил тот же путь сам)."""
    gate = state.FONTS
    if gate is None:
        return []
    for item in declared.values():
        if gate.covers(item.path) and item.mode != 'ro':
            entry = item.source
            raise FontWriteError(f'paths, line {entry.line}, column {entry.column}: '
                                 'System fonts are read-only. Change this paths entry to r.')
    if not state.SETTINGS.scripts.auto_system_fonts:
        return []
    root = state.CTX.kernel_sanitize_path_atomic(gate.root)
    if path_key(root, fold) in declared:
        return []
    return [(root, FONTS_MODE)]


def link_exceptions():
    """Папки-исключения из запрета ссылок (`[links]`, решение владельца 12.11; TyphonHeavy 0.11.1) → список библиотеки
    либо `None` (режим не `deny_except`: библиотека отвергает список при другом режиме). `system_fonts` — папка, которую
    показывает дверь шрифтов этой ОС, тем же видом, что её правило (папки этой ОС нет — запись выпадает); остальные —
    как написаны: абсолютность и отсутствие шаблонов проверяет библиотека при сборке громким отказом."""
    settings = state.SETTINGS.links
    if settings.mode != 'deny_except':
        return None
    found = []
    for entry in settings.exceptions:
        if entry == SYSTEM_FONTS:
            if state.FONTS is not None:
                found.append(state.CTX.kernel_sanitize_path_atomic(state.FONTS.root).rstrip('/'))
        else:
            found.append(entry)
    return found


def rules_for(paths_text, directories=None, *, corrections=None):
    """Правила файловой системы и база относительных путей скрипта."""
    if directories is None:
        directories = feed_directories()
    base_dir = _active_base()
    fold = bool(paths_text) and state.CTX.kernel_get_act_atomic(act_names.PLATFORM_ACT_NAME).run().value.system == WINDOWS
    declared = _declared(paths_text, base_dir, fold, corrections=corrections)
    mounts = []
    if len(directories) > 1:
        root = directories[0]
        mounts = [(root, 'ro')]
        declared = outside_projection(declared, root, fold=fold)
    rules = effective_rules(declared, mounts + font_rule(declared, fold), fold=fold)
    if len(rules) > MAX_EFFECTIVE_RULES:
        raise PathsError()
    base = base_dir or (directories[1] if mounts else ROOT)
    return [list(rule) for rule in rules] or [[ROOT, "hide_and_deny"]], base
