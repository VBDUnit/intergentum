# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции модуля работы с файлами (арх §8), заход 1: канонизация пути, известные папки ОС, рабочая
папка, реестр каталогов-алиасов чужих модулей.

Файлы и ОС — только актами: ссылки — `fs.file.link_info` и свой `fs.link.read`, известные папки — свой
`fs.known_dir.get`, существование и создание папок — `fs.file.info` / `fs.dir.create` (затенены этим же модулем — путь
проходит маршрутизатор как у всех). Тексты исключений — по-английски."""
import unicodedata

from kernel.acts import names as act_names
from kernel.notifications import SEVERITY_WARNING
from modules.files import state, vdisks
from modules.files.acts import known_dir as known_dir_act
from modules.files.acts import links as links_act

#: Зарезервированные имена устройств Windows — запрещены с любым расширением (арх §8 `canonize_path`).
WINDOWS_RESERVED = frozenset(('CON', 'PRN', 'AUX', 'NUL') + tuple(f'COM{i}' for i in range(1, 10))
                             + tuple(f'LPT{i}' for i in range(1, 10)))
#: Известные виды папок `get_known_dir` (арх §8).
KNOWN_KINDS = ('documents', 'user_home', 'temp', 'videos', 'pictures', 'music', 'downloads', 'desktop')
WORKING_DIR_VARIABLE = 'working_dir'


class PathEscapesBase(ValueError):
    """Относительный путь выходит за базовый каталог."""


class PathInvalid(ValueError):
    """Путь нельзя развернуть однозначно: зарезервированное имя, поток файла, хвостовые точки и пробелы, `\\\\?\\`."""


class LinkDepthExceeded(ValueError):
    """Развёртка ссылок упёрлась в потолок `[canonize].max_link_depth` (возможная петля ссылок)."""


def _run(name, *args):
    return state.CTX.kernel_get_act_atomic(name).run(*args).value


# --- канонизация ---

def _windows():
    return state.PLATFORM == 'win32'


def split_path(path):
    """→ (корень, компоненты): POSIX `/`, Windows `C:/`, UNC `//сервер/шар`, видимый том с меткой `метка:/`;
    относительный — корень пуст."""
    hit = vdisks.locate(path)
    if hit is not None and not hit[0].mount.startswith('/'):
        return vdisks.root_text(hit[0]) + '/', [part for part in hit[1].split('/') if part]    # `метка:/` тома
    text = path.replace('\\', '/')
    if text.startswith('//'):
        if text.startswith('//?/') or text.startswith('//./'):
            raise PathInvalid(f'device and long-path prefixes are not accepted: {path!r}')
        parts = text[2:].split('/')
        if len(parts) < 2 or not parts[0] or not parts[1]:
            raise PathInvalid(f'UNC path needs a server and a share: {path!r}')
        return '//' + parts[0] + '/' + parts[1], parts[2:]
    if len(text) >= 2 and text[1] == ':' and text[0].isalpha():
        if len(text) == 2 or text[2] != '/':
            raise PathInvalid(f'drive-relative path is ambiguous: {path!r}')
        return text[:2].upper() + '/', text[3:].split('/')
    if text.startswith('/'):
        return '/', text[1:].split('/')
    return '', text.split('/')


def join_path(root, parts):
    """Корень и компоненты → путь: `/` + `a/b`; `C:/` + `a`; UNC `//сервер/шар` + `/a`; без корня — относительный."""
    tail = '/'.join(parts)
    if not root:
        return tail
    if root.endswith('/'):
        return root + tail
    return root + '/' + tail if tail else root


def _check_component(component, path):
    if not _windows():
        return
    if ':' in component:
        raise PathInvalid(f'alternate data streams are not accepted: {path!r}')
    if component.endswith('.') or component.endswith(' '):
        raise PathInvalid(f'trailing dots and spaces are ambiguous on Windows: {path!r}')
    if component.split('.', 1)[0].upper() in WINDOWS_RESERVED:
        raise PathInvalid(f'reserved device name in path: {path!r}')


def _compatible(root, stack, limit_root, limit_parts):
    """Путь обхода ещё может оказаться внутри базы: тот же корень, и пройденное совпадает с началом базы (короче
    базы — только после перехода по абсолютной ссылке, пока её цель не дочитана)."""
    count = min(len(stack), len(limit_parts))
    return root == limit_root and stack[:count] == limit_parts[:count]


def _resolve(root, parts, path, limit_root=None, limit_parts=None):
    """Компонентный обход с развёрткой ссылок по одному и проверкой выхода за базу на каждом шаге."""
    limited = limit_parts is not None
    stack = []
    pending = list(parts)
    depth = 0
    while pending:
        component = pending.pop(0)
        if component in ('', '.'):
            continue
        if component == '..':
            if stack:
                stack.pop()
            if limited and (len(stack) < len(limit_parts) or not _compatible(root, stack, limit_root, limit_parts)):
                raise PathEscapesBase(f'path leaves its base: {path!r}')
            continue
        component = unicodedata.normalize('NFC', component)
        _check_component(component, path)
        candidate = join_path(root, stack + [component])
        found = _run(act_names.FS_FILE_LINK_INFO_ACT_NAME, candidate)
        target = None
        if found is not None and found.kind == 'link':
            depth += 1
            if depth > state.SETTINGS.canonize.max_link_depth:
                state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'files.canonize_link_depth',
                                               {'path': path, 'limit': state.SETTINGS.canonize.max_link_depth})
                raise LinkDepthExceeded(f'link expansion exceeds {state.SETTINGS.canonize.max_link_depth}: {path!r}')
            target = _run(links_act.NAME, candidate)
        if target is None:
            stack.append(component)
            if limited and not _compatible(root, stack, limit_root, limit_parts):
                raise PathEscapesBase(f'path leaves its base: {path!r}')
            continue
        target_root, target_parts = split_path(target)
        if target_root:
            root, stack = target_root, []
        pending = list(target_parts) + pending
        if limited and not _compatible(root, stack, limit_root, limit_parts):
            raise PathEscapesBase(f'link leads out of the base: {path!r}')
    if limited and len(stack) < len(limit_parts):
        raise PathEscapesBase(f'path leaves its base: {path!r}')
    return root, stack


def canonize_path(base, path):
    """Однозначный абсолютный путь (арх §8): база обязательна; относительный — от неё и без выхода за неё; ссылки —
    по одному компоненту; Windows-специфика — отказ; несуществующий хвост — текстом. Прав не проверяет."""
    if not isinstance(base, str) or not isinstance(path, str) or not path:
        raise PathInvalid('base and path must be non-empty strings')
    on_volume = vdisks.canonical(path)
    if on_volume is not None:
        return on_volume                     # путь на видимом виртуальном диске (арх §12 ветка 2): ссылок там нет
    base_root, base_parts = split_path(unicodedata.normalize('NFC', base))
    if not base_root:
        raise PathInvalid(f'base must be absolute: {base!r}')
    base_root, base_parts = _resolve(base_root, base_parts, base)
    root, parts = split_path(unicodedata.normalize('NFC', path))
    if root:
        root, stack = _resolve(root, parts, path)
    else:
        root, stack = _resolve(base_root, list(base_parts) + parts, path, base_root, list(base_parts))
    return join_path(root, stack)


# --- известные папки и рабочая папка ---

def get_known_dir(kind):
    """Путь известной папки ОС (арх §8): нет у ОС — `<документы>/<вид>` с созданием; всегда существующий путь."""
    if kind not in KNOWN_KINDS:
        raise ValueError(f'unknown folder kind {kind!r}; known: {", ".join(KNOWN_KINDS)}')
    path = _run(known_dir_act.NAME, kind)
    if path is not None:
        return path
    documents = _run(known_dir_act.NAME, 'documents')
    if documents is None:
        home = _run(known_dir_act.NAME, 'user_home')
        documents = join_path(*split_path(home)) + '/Documents'
        _run(act_names.FS_DIR_CREATE_ACT_NAME, documents, True)
    if kind == 'documents':
        return documents
    path = documents.rstrip('/\\') + '/' + kind
    _run(act_names.FS_DIR_CREATE_ACT_NAME, path, True)
    return path


def _is_dir(path):
    try:
        return _run(act_names.FS_FILE_INFO_ACT_NAME, path).is_dir
    except FileNotFoundError:
        return False


def set_working_directory_pf(path):
    """Единственный законный способ сменить `{{global.working_dir}}` (арх §8, §14) → прежнее значение."""
    found, previous = state.CTX.kernel_global_try_get_atomic(WORKING_DIR_VARIABLE)
    base = previous if found and isinstance(previous, str) and previous else path
    target = canonize_path(base, path)
    if not _is_dir(target):
        raise FileNotFoundError(f'not a folder: {target}')
    state.CTX.kernel_global_set_atomic(WORKING_DIR_VARIABLE, target)
    from modules.files import tree_scan
    tree_scan.roots_changed()                           # корень дерева файлов в кадрах — новая рабочая папка
    return previous if found else None


def working_dir():
    """Текущая рабочая папка `{{global.working_dir}}` (нет переменной — умолчание)."""
    found, value = state.CTX.kernel_global_try_get_atomic(WORKING_DIR_VARIABLE)
    return value if found and value else default_working_dir()


def default_working_dir():
    """Рабочая папка по умолчанию: `[working_dir].override` либо `<документы>/<default_name>` (создаётся)."""
    override = state.SETTINGS.working_dir.override
    if override:
        return override
    path = get_known_dir('documents').rstrip('/\\') + '/' + state.SETTINGS.working_dir.default_name
    _run(act_names.FS_DIR_CREATE_ACT_NAME, path, True)
    return path


# --- каталоги-алиасы ---

def _caller_module():
    for frame in reversed(state.CTX.kernel_get_action_context_atomic()):
        if frame.module is not None and frame.module != 'files':
            return frame.module
    return None


def register_virtual_alias(prefix, resolver):
    """Виртуальный префикс пути и резолвер «виртуальный путь → реальный» (чистая быстрая функция без ввода-вывода).
    Коллизия префиксов — отказ."""
    if not isinstance(prefix, str) or not prefix.startswith('/') or not callable(resolver):
        raise ValueError('alias needs an absolute prefix and a callable resolver')
    clean = state.CTX.kernel_sanitize_path_atomic(prefix).replace('\\', '/').rstrip('/') or '/'
    for existing in state.ALIASES.keys_snapshot():
        if clean == existing or clean.startswith(existing + '/') or existing.startswith(clean + '/'):
            raise ValueError(f'alias prefix {clean!r} collides with {existing!r}')
    if not state.ALIASES.try_add(clean, (_caller_module(), resolver)):
        raise ValueError(f'alias prefix {clean!r} is taken')
    return clean


def unregister_virtual_alias(prefix):
    """Снять алиас → был ли он."""
    clean = state.CTX.kernel_sanitize_path_atomic(prefix).replace('\\', '/').rstrip('/') or '/'
    removed, _entry = state.ALIASES.try_remove(clean)
    return removed
