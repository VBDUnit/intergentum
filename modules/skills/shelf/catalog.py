# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Каталог навыков (ТЗ 2.7 §1.1; решение владельца 29.10 — «как модуль ролей: `.skills` себя и других модулей»).

Полки — папки `.skills` модулей системы, и только они: навык выдаёт права на тулы, а папка модуля — доверенный код под
md5 табеля; рабочая папка и прочие каталоги — никогда. Модули — все найденные ядром (справка несёт путь папки), не
только уже загруженные: каталог не зависит от того, когда грузится модуль навыков. Порядок — порядок загрузки (для
загруженных), затем найденные, которые ещё грузятся; модули, которые не загрузились, отключены или выгружены, — мимо.

Навык — подпапка полки с `SKILL.md`. Имя однозначно (без учёта регистра): из двух навыков с одним именем берётся
найденный раньше, второй не загружается — WARNING `skills.name_collision` с обоими путями. Битый файл —
WARNING `skills.scan_error`, папка пропускается; битый блок прав — тот же код, навык без прав; права на невыдаваемые
тулы — WARNING `skills.manifest_forbidden_grant`. Каждое предупреждение — раз на пару «путь, время изменения».

Обход написан один раз — генератором запросов к файловой системе; синхронный исполнитель (`init`, вне замка) и
асинхронный (задачи пересканирования) — два исполнителя одного обхода актами `fs.*` и их асинхронными двойниками.
Неизменившийся `SKILL.md` (путь, размер, время изменения) не перечитывается.

Пачки прав в блоке `tool-grants` (ТЗ «Пачки прав» §5) разворачивает модуль ролей (`roles_expand_rights_packs`) —
третьим видом запроса обхода. Синхронному исполнителю (`init`) включения ядра не под силу: права такого навыка «не
готовы» до асинхронного перескана на «все модули загружены» (решение владельца 04.11, В2)."""
import dataclasses
import os

from kernel.acts import names as act_names
from kernel.modules import FUNCTION_ASYNC, STATE_DISCOVERED, STATE_LOADED, STATE_LOADING
from kernel.notifications import SEVERITY_WARNING
from modules.skills import state
from modules.skills.shelf import skillfile

FOLDER = '.skills'
SKILL_FILE = 'SKILL.md'
#: Вид полки: папка модуля (доверенный код). Иных полок сейчас нет; навык не из папки модуля несёт метку `import`.
KIND_MODULE = 'module'
SCAN_ERROR = 'skills.scan_error'
COLLISION = 'skills.name_collision'
FORBIDDEN = 'skills.manifest_forbidden_grant'
#: Состояния модулей, чьи полки в каталоге: загружен и ещё грузятся (первичный скан в `init` идёт посреди загрузки).
_LIVE = (STATE_LOADED, STATE_LOADING, STATE_DISCOVERED)

_LIST, _READ, _INFO = act_names.FS_DIR_LIST_ACT_NAME, act_names.FS_FILE_READ_ACT_NAME, act_names.FS_FILE_INFO_ACT_NAME
#: Запрос обхода «развернуть пачки прав блока» — `(путь SKILL.md, текст блока)`; ответ — исход `(вид, значение)`.
_EXPAND = 'skills.expand_packs'
EXPANDED, EXPAND_FAILED, EXPAND_PENDING = 'expanded', 'failed', 'pending'
ROLES = 'roles'
EXPAND_PACKS = 'roles_expand_rights_packs'


@dataclasses.dataclass(frozen=True)
class SkillEntry:
    """Навык каталога: имя, модуль-владелец полки, вид полки, папка навыка, путь `SKILL.md` и разобранный файл."""
    name: str
    module: str
    kind: str
    folder: str
    path: str
    file: skillfile.SkillFile

    @property
    def description(self):
        return self.file.description


class Catalog:
    """Навыки одного скана — неизменяемый снимок."""

    __slots__ = ('skills', 'modules', '_by_name')

    def __init__(self, skills, modules):
        self.skills = skills
        self.modules = modules                      # модули, чьи полки просмотрены (наблюдатели ставятся на них)
        self._by_name = {entry.name.casefold(): entry for entry in skills}

    def find(self, name):
        """Навык по имени без учёта регистра; нет — `None`."""
        if not isinstance(name, str):
            return None
        return self._by_name.get(name.strip().casefold())


EMPTY = Catalog((), ())


def shelves(ctx, loaded_only):
    """Полки по порядку: `(модуль, папка .skills)`. `loaded_only` — только загруженные (сверка после загрузки)."""
    order = list(ctx.kernel_get_module_names_atomic())
    if not loaded_only:
        known = set(order)
        order += [info.name for info in ctx.kernel_get_modules_atomic()
                  if info.state in _LIVE and info.name not in known]
    out = []
    for name in order:
        info = ctx.kernel_get_module_info_atomic(name)
        if info.state in _LIVE:
            out.append((name, os.path.join(info.path, FOLDER)))
    return tuple(out)


def _warn(ctx, code, path, stamp, text):
    if state.WARNED.try_add((code, path, stamp), True):
        ctx.kernel_notify_atomic(SEVERITY_WARNING, code, text)


def _parse(ctx, path, folder_name, size, stamp, text, expansion=None):
    """Разбор `SKILL.md`; `expansion` — исход разворота пачек блока прав `(вид, значение)` или `None` (пачек нет).
    Разбор с пачками не кешируется: пачка живёт в чужой папке, и её правка `SKILL.md` не меняет."""
    kind, value = expansion if expansion is not None else (None, None)
    try:
        parsed = skillfile.parse(ctx, text, folder_name, state.SETTINGS.grant.forbidden,
                                 block=value if kind == EXPANDED else None,
                                 block_error=value if kind == EXPAND_FAILED else None, pending=kind == EXPAND_PENDING)
    except skillfile.SkillFileError as error:
        _warn(ctx, SCAN_ERROR, path, stamp, f'навык {path} не принят: {error}')
        parsed = str(error)
    else:
        if parsed.grants_error is not None:
            _warn(ctx, SCAN_ERROR, path, stamp, f'навык {path}: права не приняты — {parsed.grants_error}; навык '
                                                f'загружается без прав')
        if parsed.dropped:
            _warn(ctx, FORBIDDEN, path, stamp, f'навык {path}: права на {", ".join(parsed.dropped)} навык не выдаёт '
                                               f'([grant].forbidden) — отброшены, навык остаётся')
    if expansion is None:
        state.PARSED.set(path, (size, stamp, parsed))
    return parsed


def _grants_block(text):
    """Блок прав навыка или `None` (битый файл и лишний блок — их честно опишет разбор)."""
    try:
        return skillfile.grants_block(skillfile.body_of(text))
    except (skillfile.SkillFileError, skillfile.GrantsBlockError):
        return None


async def _expand_async(ctx, path, block):
    """Пачки блока прав — публичной функцией модуля ролей по процедуре 060 → исход `(вид, значение)`."""
    functions = ({item.name: item.function_class for item in ctx.kernel_get_module_public_functions_atomic(ROLES)}
                 if ctx.kernel_module_exists_atomic(ROLES) else {})
    if functions.get(EXPAND_PACKS) != FUNCTION_ASYNC:
        return EXPAND_FAILED, 'the roles module is not loaded: the rights packs of the skill cannot be expanded'
    try:
        return EXPANDED, await ctx.kernel_call_module_function_async(ROLES, EXPAND_PACKS, block, path)
    except ValueError as error:
        return EXPAND_FAILED, str(error)


def _walk(ctx, folders):
    """Обход: отдаёт запросы `(акт, путь)`, получает значения (или исключение «нет такого»); итог — навыки по порядку."""
    found = []
    seen = {}
    for module, folder in folders:
        try:
            entries = yield _LIST, folder
        except (FileNotFoundError, NotADirectoryError):
            continue
        for entry in sorted(entries, key=lambda item: item.name):
            if not entry.is_dir:
                continue
            path = os.path.join(folder, entry.name, SKILL_FILE)
            try:
                info = yield _INFO, path
            except (FileNotFoundError, NotADirectoryError):
                continue                                 # папка без SKILL.md — не навык (справочники и т. п.)
            if not info.is_file:
                continue
            cached = state.PARSED.try_get(path)
            if cached[0] and cached[1][:2] == (info.size, info.modified):
                parsed = cached[1][2]
            else:
                try:
                    data = yield _READ, path
                except FileNotFoundError:
                    continue                             # файл исчез между перечнем и чтением: его нет
                try:
                    text = data.decode('utf-8')
                except UnicodeDecodeError:
                    _warn(ctx, SCAN_ERROR, path, info.modified, f'навык {path} не принят: не текст UTF-8')
                    state.PARSED.set(path, (info.size, info.modified, 'not UTF-8'))
                    continue
                expansion = None
                block = _grants_block(text)
                if block is not None and skillfile.has_packs(block):
                    expansion = yield _EXPAND, (path, block)
                parsed = _parse(ctx, path, entry.name, info.size, info.modified, text, expansion)
            if isinstance(parsed, str):
                continue
            key = parsed.name.casefold()
            if key in seen:
                _warn(ctx, COLLISION, path, info.modified,
                      {'text': f'дубль навыка {parsed.name}: {seen[key]} и {path} называют один навык (имя без учёта '
                               f'регистра); взят {seen[key]} — найден раньше (модуль раньше в порядке загрузки), {path} '
                               f'не загружен. Дайте одному из них другое имя', 'name': parsed.name,
                       'kept': seen[key], 'skipped': path})
                continue
            seen[key] = path
            found.append(SkillEntry(parsed.name, module, KIND_MODULE, os.path.dirname(path), path, parsed))
    return found


def scan(ctx, loaded_only=False):
    """Скан синхронными актами (вне замка ядра: `init`) → `Catalog`."""
    folders = shelves(ctx, loaded_only)
    walk = _walk(ctx, folders)
    reply = error = None
    while True:
        try:
            act, path = walk.throw(error) if error is not None else walk.send(reply)
        except StopIteration as stop:
            return Catalog(tuple(stop.value), tuple(module for module, _ in folders))
        reply = error = None
        if act == _EXPAND:
            reply = (EXPAND_PENDING, None)               # включения ядра — только асинхронно: права «не готовы»
            continue
        try:
            reply = ctx.kernel_get_act_atomic(act).run(path).value
        except (FileNotFoundError, NotADirectoryError) as missing:
            error = missing


async def scan_async(ctx, loaded_only=False):
    """Скан асинхронными двойниками актов (задачи пересканирования) → `Catalog`."""
    folders = shelves(ctx, loaded_only)
    walk = _walk(ctx, folders)
    reply = error = None
    while True:
        try:
            act, path = walk.throw(error) if error is not None else walk.send(reply)
        except StopIteration as stop:
            return Catalog(tuple(stop.value), tuple(module for module, _ in folders))
        reply = error = None
        if act == _EXPAND:
            reply = await _expand_async(ctx, *path)
            continue
        try:
            reply = (await ctx.kernel_get_act_atomic(act_names.async_twin(act)).run_async(path)).value
        except (FileNotFoundError, NotADirectoryError) as missing:
            error = missing
