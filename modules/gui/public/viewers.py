# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Реестр просмотрщиков чанков (арх gui §4 «скан `.gui/viewers/`», §8 публичные функции; ТЗ gui Э9).

Просмотрщик — лицо типа контента в окне: песочная страница (фронт-часть: `index.html` + `*.js` / `*.css` + `assets/`) и,
по желанию, бекенд-часть, которая рендерит для показа: публичная функция модуля-поставщика (`backend`; работает от
имени своего модуля, со своим контекстом — решение владельца 28.10). Поставщик о GUI не знает, GUI о типах не знает.

Два пути регистрации, одна запись: скан `.gui/viewers/<имя>/viewer.toml` всех модулей (основной механизм; от имени
модуля-владельца папки) и публичная функция `gui_register_chunk_viewer(content_type, viewer_dir, options)` (вызывающий
модуль — владелец). Тип занят другим модулем — `ViewerTypeTakenError`. Обе функции — атомарно-быстрые: запись в реестр;
файлы читаются лениво, при первом запросе страницы.

Id просмотрщика — `<модуль>.<имя папки>`: имя папки уникально в модуле, модуль — в системе.

Реестр — кухня модуля, невосстановимая наблюдением (поставщики регистрируют при старте, а после вливания снимка старта
нет): едет в снимок I-состоянием модуля (`get_i_state`), восстанавливается в `restore_state`."""
import dataclasses
import os

from kernel.modules import FUNCTION_ATOMIC, ModuleNotLoadedError, ModuleUnloadingError, PublicFunctionNotFoundError
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict

from modules.gui import state

MODULE = 'gui'
OPTION_KEYS = ('interactive', 'wants_wheel', 'event_tool', 'view', 'inline')
#: Свободный раздел `view` (решение архитектора 27.10): числа и слова просмотрщика, gui его не разбирает, а целиком отдаёт
#: кадру (`viewer.options`). Только простые значения — раздел не канал для кода; пределы — чтобы не стал хранилищем.
VIEW_MAX_KEYS = 64
VIEW_MAX_KEY = 64
VIEW_MAX_LIST = 256
VIEW_MAX_TEXT = 1024
_document_revision = Atomic(0)


class ViewerTypeTakenError(ValueError):
    """Тип контента уже обслуживает просмотрщик другого модуля."""


class ViewerNotOwnedError(ValueError):
    """Снимать регистрацию может только модуль, который её сделал."""


@dataclasses.dataclass(frozen=True)
class Viewer:
    module: str
    name: str
    folder: str
    #: `interactive`, `wants_wheel`, `event_tool` — как в манифесте.
    options: tuple
    #: Имя публичной функции поставщика или `None`.
    backend: str | None
    #: Явный порядок файлов (`scripts`, `styles` манифеста) или пусто — по именам.
    scripts: tuple = ()
    styles: tuple = ()
    #: Необязательная публичная async-функция сведений о представлении (без тяжёлой подготовки).
    describe: str | None = None
    embedded: bool = False
    preview_limits: str | None = None
    revision: int = dataclasses.field(default=0, compare=False)

    @property
    def id(self):
        return f'{self.module}.{self.name}'

    @property
    def has_backend(self):
        return self.backend is not None

    def as_value(self):
        """Запись для снимка — значение замкнутого набора 078."""
        return {'module': self.module, 'name': self.name, 'folder': self.folder, 'options': dict(self.options),
                'backend': self.backend, 'scripts': list(self.scripts),
                'styles': list(self.styles), 'describe': self.describe, 'embedded': self.embedded,
                'preview_limits': self.preview_limits}

    @classmethod
    def from_value(cls, value):
        return cls(value['module'], value['name'], value['folder'], tuple(sorted(value['options'].items())),
                   value['backend'], tuple(value['scripts']), tuple(value['styles']), value.get('describe'),
                   value.get('embedded', False), value.get('preview_limits'))


def options_of(options):
    """Опции манифеста или вызова → кортеж пар (только известные ключи; неизвестные — ошибка, чтобы опечатка не
    проглатывалась)."""
    options = dict(options or {})
    unknown = sorted(set(options) - set(OPTION_KEYS) - {'backend', 'describe', 'preview_limits'})
    if unknown:
        raise ValueError(f'неизвестные опции просмотрщика: {", ".join(unknown)}')
    out = {'interactive': bool(options.get('interactive', False)), 'wants_wheel': bool(options.get('wants_wheel', False)),
           'event_tool': options.get('event_tool') if isinstance(options.get('event_tool'), str) else None,
           'view': view_of(options.get('view')),
           # показ прямо в ленте (решение владельца 03.11): модуль сказал — так; не сказал (None) — настройка gui
           'inline': options['inline'] if isinstance(options.get('inline'), bool) else None}
    return tuple(sorted(out.items()))


def _simple(value, where):
    if isinstance(value, bool) or isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        if len(value) > VIEW_MAX_TEXT:
            raise ValueError(f'{where}: строка длиннее {VIEW_MAX_TEXT}')
        return value
    raise ValueError(f'{where}: только числа, строки, логические и списки из них')


def view_of(view):
    """Раздел `view` манифеста → кортеж пар `(ключ, значение)` по ключу; значение — число, строка, логическое или
    кортеж из них. Нет раздела — пусто; не словарь, вложенный словарь, лишнее — ошибка."""
    if view is None:
        return ()
    if not isinstance(view, dict):
        raise ValueError('view — раздел ключ = значение')
    if len(view) > VIEW_MAX_KEYS:
        raise ValueError(f'view: больше {VIEW_MAX_KEYS} ключей')
    out = []
    for key, value in view.items():
        if not isinstance(key, str) or not key or len(key) > VIEW_MAX_KEY:
            raise ValueError(f'view: ключ «{key}» — непустая строка до {VIEW_MAX_KEY} знаков')
        if isinstance(value, (list, tuple)):
            if len(value) > VIEW_MAX_LIST:
                raise ValueError(f'view.{key}: список длиннее {VIEW_MAX_LIST}')
            value = tuple(_simple(item, f'view.{key}') for item in value)
        else:
            value = _simple(value, f'view.{key}')
        out.append((key, value))
    return tuple(sorted(out))


def reset():
    state.VIEWERS = ConcurrentDict(name='gui-viewers')
    state.VIEWER_TYPES = ConcurrentDict(name='gui-viewer-types')


def _announce():
    value = {'types': registry_value(), 'documents': document_versions()}
    for server in state.SERVERS.values_snapshot():
        server.broadcaster.queue_notice('viewers', value)


def document_versions():
    """Версии регистраций в этом процессе. В снимок они не входят."""
    return {viewer_id: viewer.revision for viewer_id, viewer in state.VIEWERS.snapshot()}


def _versioned(viewer, previous):
    if viewer == previous:
        return previous
    return dataclasses.replace(viewer, revision=_document_revision.increment() + 1)


def registry_value():
    """Реестр для фронтенда: тип → `{viewer, interactive, wants_wheel, backend, view, native, inline}` (`view` — свободный
    раздел манифеста, кадру как есть; `event_tool` — до обратного канала не отдаётся; `native` — модуль в
    `[views].trusted`: окно может поднять просмотрщик в своей странице, без песочницы — решение владельца 28.10)."""
    trusted = set(state.SETTINGS.views.trusted) if state.SETTINGS is not None else set()
    out = {}
    limits_by_viewer = {}
    for content_type, viewer_id in state.VIEWER_TYPES.snapshot():
        found, viewer = state.VIEWERS.try_get(viewer_id)
        if found:
            options = dict(viewer.options)
            out[content_type] = {'viewer': viewer_id, 'interactive': options['interactive'],
                                 'wants_wheel': options['wants_wheel'], 'backend': viewer.has_backend,
                                 'view': {key: list(value) if isinstance(value, tuple) else value
                                          for key, value in options.get('view', ())},
                                 'native': viewer.module in trusted,
                                 'inline': _inline(options.get('inline'), content_type)}
            if viewer.describe:
                out[content_type]['describe'] = True
            if viewer.preview_limits:
                if viewer_id not in limits_by_viewer:
                    limits_by_viewer[viewer_id] = preview_limits_of(state.CTX, viewer.module, viewer.preview_limits)
                limits = limits_by_viewer[viewer_id]
                if limits is not None:
                    out[content_type]['preview_limits'] = list(limits)
    return out


def _inline(declared, content_type):
    """Показ прямо в ленте: поле `inline` манифеста; нет — маски `[viewer].inline_types` (тип целиком или «вид/*»,
    сравнение — в нормализованной форме ядра)."""
    if declared is not None:
        return declared
    masks = state.SETTINGS.viewer.inline_types if state.SETTINGS is not None else ()
    for mask in masks:
        if not isinstance(mask, str) or not mask or not mask.isascii():
            continue
        if mask.endswith('/*'):
            if content_type.startswith(state.CTX.kernel_normalize_type_hint_atomic(mask[:-2]) + '_'):
                return True
        elif content_type == state.CTX.kernel_normalize_type_hint_atomic(mask):
            return True
    return False


def register(ctx, owner, content_types, viewer):
    """Записать просмотрщик на типы (одна операция в цикле модуля: проверка занятости и запись без уступки)."""
    normalized = [ctx.kernel_normalize_type_hint_atomic(content_type) for content_type in content_types]
    for content_type in normalized:
        found, taken = state.VIEWER_TYPES.try_get(content_type)
        if found and taken.split('.', 1)[0] != owner:
            raise ViewerTypeTakenError(f'тип «{content_type}» уже обслуживает просмотрщик «{taken}»')
    previous = viewer_by_id(viewer.id)
    if previous is not None and previous.embedded and not viewer.embedded:
        viewer = dataclasses.replace(viewer, embedded=True)
    state.VIEWERS.set(viewer.id, _versioned(viewer, previous))
    for content_type in normalized:
        state.VIEWER_TYPES.set(content_type, viewer.id)
    _announce()
    return normalized


def viewer_for_type(content_type):
    found, viewer_id = state.VIEWER_TYPES.try_get(state.CTX.kernel_normalize_type_hint_atomic(content_type))
    if not found:
        return None
    return state.VIEWERS.try_get(viewer_id)[1]


def viewer_by_id(viewer_id):
    return state.VIEWERS.try_get(viewer_id)[1] if isinstance(viewer_id, str) else None


def preview_limits_of(ctx, module, name):
    """Запросить у поставщика настроенные пределы в порядке обычный, по кнопке."""
    if not name or not ctx.kernel_module_exists_atomic(module):
        return None
    try:
        if not any(info.name == name and info.function_class == FUNCTION_ATOMIC and info.signature.startswith('()')
                   for info in ctx.kernel_get_module_public_functions_atomic(module)):
            return None
        limits = ctx.kernel_call_module_function_atomic(module, name)
    except (ModuleNotLoadedError, ModuleUnloadingError, PublicFunctionNotFoundError):
        return None
    if (not isinstance(limits, (tuple, list)) or len(limits) != 2 or any(type(value) is not int for value in limits)
            or not 1024 <= limits[0] <= limits[1] <= (1 << 53) - 1):
        raise ValueError('preview_limits — пара целых байтовых пределов 1024 <= auto <= manual')
    return tuple(limits)


def validate_preview_limits(ctx, module, name):
    if name is not None and (not isinstance(name, str) or preview_limits_of(ctx, module, name) is None):
        raise ValueError('preview_limits — имя атомарной публичной функции модуля без аргументов')
    return name


def _caller(ctx):
    """Модуль, позвавший публичную функцию: ближайший кадр контекста действия не модуля gui."""
    for frame in reversed(ctx.kernel_get_action_context_atomic()):
        module = getattr(frame, 'module', None)
        if module and module != MODULE:
            return module
    raise ValueError('регистрация просмотрщика без модуля-вызывающего')


# --- публичные функции (атомарно-быстрые) ---

def gui_register_chunk_viewer(content_type, viewer_dir, options=None):
    ctx = state.CTX
    owner = _caller(ctx)
    options = dict(options or {})
    folder = viewer_dir if os.path.isabs(viewer_dir) else os.path.join(ctx.kernel_get_module_info_atomic(owner).path,
                                                                          viewer_dir)
    backend = options.get('backend') if isinstance(options.get('backend'), str) and options.get('backend') else None
    describe = options.get('describe')
    if describe is not None and (not isinstance(describe, str) or not describe):
        raise ValueError('describe — имя публичной функции модуля')
    if describe:
        from kernel.modules import FUNCTION_ASYNC
        if not any(info.name == describe and info.function_class == FUNCTION_ASYNC
                   for info in ctx.kernel_get_module_public_functions_atomic(owner)):
            raise ValueError('describe — имя асинхронной публичной функции своего модуля')
    limits = validate_preview_limits(ctx, owner, options.get('preview_limits'))
    viewer = Viewer(owner, os.path.basename(os.path.normpath(folder)), folder, options_of(options), backend,
                    describe=describe, preview_limits=limits)
    register(ctx, owner, (content_type,), viewer)
    return None


def gui_unregister_chunk_viewer(content_type):
    ctx = state.CTX
    owner = _caller(ctx)
    normalized = ctx.kernel_normalize_type_hint_atomic(content_type)
    found, viewer_id = state.VIEWER_TYPES.try_get(normalized)
    if not found:
        return None
    if viewer_id.split('.', 1)[0] != owner:
        raise ViewerNotOwnedError(f'тип «{normalized}» зарегистрировал другой модуль')
    state.VIEWER_TYPES.try_remove(normalized)
    if not viewer_by_id(viewer_id).embedded and viewer_id not in {value for _, value in state.VIEWER_TYPES.snapshot()}:
        state.VIEWERS.try_remove(viewer_id)
    _announce()
    return None


FUNCTIONS = (
    ('gui_register_chunk_viewer', gui_register_chunk_viewer,
     'Зарегистрировать просмотрщик своего типа контента: папка песочной страницы и опции (interactive, wants_wheel, '
     'event_tool, backend — имя своей публичной функции рендера для показа).'),
    ('gui_unregister_chunk_viewer', gui_unregister_chunk_viewer, 'Снять свой просмотрщик типа контента.'),
)


# --- снимок ---

def i_state():
    return {'viewers': [viewer.as_value() for _, viewer in state.VIEWERS.snapshot()],
            'types': dict(state.VIEWER_TYPES.snapshot())}


def restore(value):
    """Реестр из I-состояния снимка. Записи нет — реестр как есть: набор модулей процесса тот же, их скан уже прошёл."""
    if not value:
        return
    previous = dict(state.VIEWERS.snapshot())
    viewers = ConcurrentDict(name='gui-viewers')
    types = ConcurrentDict(name='gui-viewer-types')
    for item in value['viewers']:
        viewer = Viewer.from_value(item)
        viewers.set(viewer.id, _versioned(viewer, previous.get(viewer.id)))
    for content_type, viewer_id in value['types'].items():
        types.set(content_type, viewer_id)
    state.VIEWERS = viewers
    state.VIEWER_TYPES = types
    _announce()
