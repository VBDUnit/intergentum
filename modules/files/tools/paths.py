# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пути тулов (арх §7): каждый аргумент-путь — рендер `{{global.*}}`, канонизация от `{{global.working_dir}}`
(`canonize_path`, §8), отказ на файлах настроек модулей и ядра; затем — нечёткое попадание по виду тула.

Виды (арх §7 «Нечёткое попадание», пункт «путь»):
- `READ` — читающие и листающие: несуществующий путь ищется по компонентам среди содержимого родительской папки;
  однозначно похожий подставляется с отчётом «файла X нет; прочитан Y (сходство N%)»;
- `EXISTING` — пишущие по существующему и проверяющие существование: не подставляют, отвечают «не найден; похожие»;
- `NEW` — новый путь: имя не сравнивается, но родительская папка обязана быть (иначе — похожие папки).

Подставленный путь проходит канонизацию и ПРАВА заново, как если бы его передал агент: тул прав не знает, поэтому
спрашивает распознаватель (`recognizer_check_tool_call`, обязательная процедура 060) — вызов от имени вызвавшего
агента с подставленным аргументом. Нет распознавателя — правил в системе нет; «не проверено» (асинхронные узлы) —
не подставляем. Кандидаты — листингом через затенённые акты от имени вызывающего: видно только видимое ему.

Канонизация и попадание — синхронные акты по компоненту пути (ссылки, листинг родительской папки): из тела тула —
`locate_async`, в пуле потоков слоя (контекст действия едет с ним — акты знают тул, скоупы те же)."""
import dataclasses

from kernel.acts import names as act_names
from kernel.settings import KERNEL_DEFAULTS_PATH
from modules.files import fuzzy, router, state, texts
from modules.files.public import api
from modules.files.tools.common import refuse
from sync.threads import run_blocking

READ = 'read'
EXISTING = 'existing'
NEW = 'new'
#: Новый путь, недостающие папки которого создаёт тул (`write_file`, `write_binary_file`). Права тул не судит: путь
#: файла уже пропустил распознаватель, а папки этого же пути — меньше, чем запись файла в них (письмо головной сессии
#: 07.11, решение владельца).
NEW_WITH_PARENTS = 'new_with_parents'
SETTINGS_FILE = 'settings.toml'


@dataclasses.dataclass(frozen=True)
class Located:
    """Путь цели (для нового пути — какие папки тул создаст)."""
    path: str
    #: Недостающая родительская папка, которую тул создаст перед записью (`NEW_WITH_PARENTS`), иначе `None`.
    make_parent: str | None = None
    #: Верхняя из недостающих папок (с неё создаётся цепочка до `make_parent`).
    first_missing: str | None = None


def _act(name):
    return state.CTX.kernel_get_act_atomic(name)


def _same(left, right):
    if state.PLATFORM == 'win32':
        return left.casefold() == right.casefold()
    return left == right


def _settings_files():
    """Файлы и папки настроек: умолчания модулей и ядра в поставке, файл политик ошибок, папка настроек пользователя
    целиком — текущие файлы, защищённые хранилища, главный ключ (ТЗ `TZ_kernel_settings_storage_and_timers` §1)."""
    files = [module.path.replace('\\', '/').rstrip('/') + '/' + SETTINGS_FILE
             for module in state.CTX.kernel_get_modules_atomic()]
    files.append(KERNEL_DEFAULTS_PATH.replace('\\', '/'))
    folder = state.CTX.kernel_get_settings_dir_atomic()
    if folder is not None:
        files.append(folder.replace('\\', '/').rstrip('/'))
    launch = state.CTX.kernel_get_launch_configuration_atomic()
    if launch is not None and launch.error_processing_path:
        files.append(launch.error_processing_path.replace('\\', '/'))
    return files


def canonical(text):
    """Путь агента → абсолютный канонический путь; отказ — `Refusal` с текстом для агента."""
    if not isinstance(text, str) or not text.strip():
        raise refuse('path_empty')
    rendered, _clean = router.normalize(text)
    base = api.working_dir()
    try:
        path = api.canonize_path(base, rendered)
    except api.PathEscapesBase:
        raise refuse('path_escapes', path=text, base=base) from None
    except api.LinkDepthExceeded:
        raise refuse('path_link_loop', path=text) from None
    except api.PathInvalid as error:
        raise refuse('path_invalid', path=text, reason=str(error)) from None
    for settings in _settings_files():
        if inside(path, settings):
            raise refuse('settings_file', path=path)
    return path


def guard_tree(path):
    """Папка, внутри которой лежит файл настроек, — не цель удаления, переноса и перезаписи целиком: иначе файл
    настроек ушёл бы мимо отказа «это файл настроек» вместе с папкой."""
    for settings in _settings_files():
        if inside(settings, path):
            raise refuse('holds_settings', path=path, settings=settings)


def inside(path, folder):
    """Лежит ли `path` внутри папки `folder` (или совпадает с ней) — по каноническим путям."""
    if _same(path, folder):
        return True
    prefix = folder.rstrip('/') + '/'
    return path.casefold().startswith(prefix.casefold()) if state.PLATFORM == 'win32' else path.startswith(prefix)


def case_twin(path):
    """Регистровый двойник по компонентам канонического пути (арх §13 `deny_case_twins`) → (компонент, двойник) или
    `None`. На Windows двойников не бывает (имена регистронезависимы) — не листаем."""
    if state.PLATFORM == 'win32':
        return None
    root, parts = api.split_path(path)
    for index, part in enumerate(parts):
        names = _names(api.join_path(root, parts[:index]), dirs_only=False)
        folded = part.casefold()
        for name in names:
            if name != part and name.casefold() == folded:
                return part, name
    return None


def _refuse_twins(path):
    if state.SETTINGS.real_fs.deny_case_twins:
        twin = case_twin(path)
        if twin is not None:
            raise refuse('case_twin', path=path, part=twin[0], twin=twin[1])


def info(path):
    """`FileInfo` пути либо `None` — его нет (ответ мира «нет такого»), прочее — как есть."""
    try:
        return _act(act_names.FS_FILE_INFO_ACT_NAME).run(path).value
    except (FileNotFoundError, NotADirectoryError):
        return None


def entries(path):
    return _act(act_names.FS_DIR_LIST_ACT_NAME).run(path).value


def _names(folder, dirs_only):
    try:
        listed = entries(folder)
    except (FileNotFoundError, NotADirectoryError, PermissionError):
        return ()
    return tuple(entry.name for entry in listed if entry.is_dir or not dirs_only)


def _pick(name, candidates):
    settings = state.SETTINGS.fuzzy
    return fuzzy.pick(name, candidates, settings.threshold, settings.margin, settings.suggest_count)


def _similar_text(key, path, similar):
    if similar:
        return refuse(key + '_similar', path=path, names=', '.join(f'«{name}»' for name in similar))
    return refuse(key, path=path)


def _walk(path):
    """Компоненты пути по очереди: есть — дальше; первого нет — отказ «не найден» с похожими из его папки. Похожее
    не подставляется: путь, который тул прочитал бы вместо названного, распознаватель не проверял (права судит он —
    один раз, на фактический вызов); агент повторит вызов с верным именем (решение владельца 09.11)."""
    root, parts = api.split_path(path)
    for index, part in enumerate(parts):
        candidate = api.join_path(root, parts[:index + 1])
        if info(candidate) is not None:
            continue
        names = _names(api.join_path(root, parts[:index]), dirs_only=index < len(parts) - 1)
        chosen = _pick(part, names)
        raise _similar_text('not_found', candidate, chosen.similar)
    return Located(path)


def locate(text, mode):
    """Путь агента для тула вида `mode` (`READ` / `EXISTING` / `NEW` / `NEW_WITH_PARENTS`)."""
    located = _locate(text, mode)
    if router.target_of(located.path).place is None:
        _refuse_twins(located.path)
    return located


def _locate(text, mode):
    path = canonical(text)
    if mode in (NEW, NEW_WITH_PARENTS):
        root, parts = api.split_path(path)
        if len(parts) > 1:
            parent = api.join_path(root, parts[:-1])
            found = info(parent)
            if found is None:
                if mode == NEW_WITH_PARENTS:
                    return Located(path, make_parent=parent, first_missing=_first_missing(root, parts[:-1]))
                grand_root, grand_parts = api.split_path(parent)
                names = _names(api.join_path(grand_root, grand_parts[:-1]), dirs_only=True)
                raise _similar_text('no_parent', parent, _pick(grand_parts[-1], names).similar if grand_parts else ())
            if not found.is_dir:
                raise refuse('not_a_dir', path=parent)
        return Located(path)
    if info(path) is not None:
        return Located(path)
    return _walk(path)


def _first_missing(root, folders):
    """Верхняя недостающая папка пути `folders` (`folders` целиком уже не существует): ближайшее существующее звено
    снизу вверх — папка, иначе отказ «не папка» (файл на месте папки)."""
    for depth in range(len(folders) - 1, 0, -1):
        folder = api.join_path(root, folders[:depth])
        found = info(folder)
        if found is not None:
            if not found.is_dir:
                raise refuse('not_a_dir', path=folder)
            return api.join_path(root, folders[:depth + 1])
    return api.join_path(root, folders[:1])


async def locate_async(text, mode):
    """`locate` из тела тула: в пуле потоков слоя, цикл событий не ждёт файловую систему."""
    return await run_blocking(locate, text, mode, sanity=state.alive)


async def canonical_async(text):
    """`canonical` из тела тула (канонизация ходит актами по компонентам пути) — в пуле потоков слоя."""
    return await run_blocking(canonical, text, sanity=state.alive)


async def guard_tree_async(path):
    await run_blocking(guard_tree, path, sanity=state.alive)
