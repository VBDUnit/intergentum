# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Скан папок `.gui` всех загруженных модулей (арх gui §4, справочный блок «Папка `.gui`»; ТЗ gui §11.1).

Модуль про интерфейс не знает: он кладёт файлы в `.gui`, gui сам их находит. Скан — по «все модули загружены»:
горячей загрузки модулей нет, набор вкладов приходит один раз. Файлы читаются актами `fs.*` (затенение модуля файлов
прозрачно); TOML — `tomllib` (это чужие файлы данных, не свои настройки); шапка — первый блок строк `#@` файла.

Тексты человеку — на всех языках модуля (`texts.LANGUAGES`): строкой (одна на все языки) или таблицей языков. Нет
языка, текст пуст, TOML битый, нет обязательного поля, повтор id пункта — вклад отклонён, WARNING
`gui.gui_file_invalid` (модуль, файл, причина); остальные вклады модуля живут.

Итог — неизменяемый `Contributions`: читатели берут его одним чтением `state.CONTRIBUTIONS`, пересборка подменяет
целиком (полусобранного реестра никто не видит)."""
import dataclasses
import os
import tomllib

from kernel.modules import FUNCTION_ASYNC, STATE_LOADED
from kernel.notifications import SEVERITY_WARNING

from modules.gui import texts
from modules.gui.lib.markup import blocks, scan

GUI_DIR = '.gui'
LIST_ACT = 'fs.dir.list_async'
INFO_ACT = 'fs.file.info_async'
READ_ACT = 'fs.file.read_async'
FOR_KINDS = ('agent', 'tool')
#: На чём показывать пункт меню дерева файлов (`.gui/files_menu/`): файл, папка, корень рабочей папки, корень тома.
FILE_KINDS = ('file', 'dir', 'workdir', 'disk')
ITEM_KINDS = ('item', 'divider', 'header')
ICON_TYPES = {'.svg': 'image/svg+xml', '.png': 'image/png'}
#: Признаки кадра для условия `when` строк субтитров (арх gui, «Папка `.gui`», `subtitles/`; канон v26.103) — словарь
#: замкнутый, расширяет только модуль gui. Считает их фронтенд по тому, что в кадре.
FRAME_TAGS = frozenset(('always', 'agent', 'tool', 'gui', 'beadAgent', 'beadTool', 'room', 'nestedRoom', 'many', 'small',
                        'kin', 'link', 'wait', 'media', 'birth', 'calm'))
#: Иконка настроек модуля в `.gui` — по порядку предпочтения.
SETTINGS_ICONS = ('settings_icon.svg', 'settings_icon.png')


class InvalidContribution(ValueError):
    """Файл `.gui` не по форме — причина словами (уходит в оповещение)."""


@dataclasses.dataclass(frozen=True)
class Tab:
    module: str
    tab: str
    title: dict
    for_: tuple
    tools: tuple
    order: int
    template: str
    fields: frozenset
    readonly: frozenset


@dataclasses.dataclass(frozen=True)
class MenuGroup:
    module: str
    group: str
    order: int
    items: tuple          # кортеж словарей пунктов (как в файле, тексты проверены)


@dataclasses.dataclass(frozen=True)
class Palette:
    module: str
    palette: str
    title: dict
    help: dict
    hint: dict
    icon: bytes | None
    icon_type: str | None
    order: int
    color: str | None


@dataclasses.dataclass(frozen=True)
class ToolView:
    """Свой вид ноды тула (`.gui/tool_views/<имя>/`, решение владельца 28.10): `view.js` — модуль скрипта с
    `mount(host, api)`; окно поднимает его вместо чата у тулов модуля по маскам `tools`."""
    module: str
    name: str
    folder: str
    tools: tuple
    title: dict | None = None
    wants_wheel: bool = False

    @property
    def id(self):
        return f'{self.module}.{self.name}'


@dataclasses.dataclass(frozen=True)
class CustomTab:
    """Вкладка модуля (`.gui/custom_tabs/<имя>/`, решение владельца 29.10): кнопка рядом с палитрами, вкладка правой
    панели — `view.js` модуля (`mount(host, api)`). Модель вкладки — состояние модуля в кадрах снимков (I и P), действия
    человека — публичная функция модуля `gui_custom_tab_call` с пультом."""
    module: str
    name: str
    folder: str
    title: dict
    help: dict
    icon: bytes | None
    icon_type: str | None
    order: int
    color: str | None
    #: Запасные значки кнопки (`icons` в `tab.toml`, решение владельца 03.11): кортеж `(имя, байты, тип)`; какой
    #: показать — решает `badge.js` вкладки в окне.
    icons: tuple = ()
    #: Есть `badge.js` — скрипт окна, который по кадрам состояния модуля выбирает вид кнопки.
    badge: bool = False

    @property
    def id(self):
        return f'{self.module}.{self.name}'


@dataclasses.dataclass(frozen=True)
class About:
    module: str
    title: dict
    summary: dict


@dataclasses.dataclass(frozen=True)
class Contributions:
    tabs: tuple = ()
    menus: tuple = ()
    palettes: tuple = ()
    about: tuple = ()
    #: Строки субтитров: кортежи `(модуль, {язык: текст}, when)`; `when` — кортеж вариантов (кортежей признаков) или None.
    subtitles: tuple = ()
    #: Строки анонсов: кортежи `(модуль, {язык: текст})`.
    announcements: tuple = ()
    #: Тексты модулей: ключ → {язык: текст}.
    texts: dict = dataclasses.field(default_factory=dict)
    #: Права для GUI-активности из `.gui/rights/`: кортежи `(модуль, имя файла, список прав)`.
    rights: tuple = ()
    #: Просмотрщики из `.gui/viewers/<имя>/`: кортежи `(типы, Viewer)`.
    viewers: tuple = ()
    #: Виды нод тулов из `.gui/tool_views/<имя>/`.
    tool_views: tuple = ()
    #: Вкладки модулей из `.gui/custom_tabs/<имя>/`.
    custom_tabs: tuple = ()
    #: Иконки настроек модулей из `.gui/settings_icon.svg|png`: модуль → `(тип, байты)`.
    settings_icons: dict = dataclasses.field(default_factory=dict)
    #: Модули, подписанные на щелчки в дереве файлов (`.gui/files_tree.toml`, `[clicks] enabled = true`).
    tree_clicks: tuple = ()
    #: Группы пунктов меню дерева файлов (`.gui/files_menu/<группа>.toml`).
    files_menus: tuple = ()

    def tab(self, module, tab):
        return next((item for item in self.tabs if item.module == module and item.tab == tab), None)

    def palette(self, module, palette):
        return next((item for item in self.palettes if item.module == module and item.palette == palette), None)

    def custom_tab(self, module, name):
        return next((item for item in self.custom_tabs if item.module == module and item.name == name), None)

    def menu_item(self, module, item_id, files=False):
        for group in self.files_menus if files else self.menus:
            if group.module == module:
                found = _find_item(group.items, item_id)
                if found is not None:
                    return found
        return None


def _find_item(items, item_id):
    for item in items:
        if item.get('id') == item_id:
            return item
        found = _find_item(item.get('items', ()), item_id)
        if found is not None:
            return found
    return None


# --- разбор ------------------------------------------------------------------------------------------------------------

def text_bank(value, what):
    """Текст человеку: строка (одна на все языки) или таблица языков → {язык: текст}; нет языка или пусто — отказ."""
    if isinstance(value, str) and value.strip():
        return {language: value for language in texts.LANGUAGES}
    if isinstance(value, dict):
        missing = [language for language in texts.LANGUAGES
                   if not isinstance(value.get(language), str) or not value[language].strip()]
        if not missing:
            return {language: value[language] for language in texts.LANGUAGES}
        raise InvalidContribution(f'{what}: нет текста на языках {missing}')
    raise InvalidContribution(f'{what}: текст — строка или таблица языков {list(texts.LANGUAGES)}')


def header_of(text):
    """Шапка — первый блок строк `#@` файла (до пустой строки или не-`#@`) → словарь TOML."""
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith('#@'):
            lines.append(stripped[2:].strip())
        elif lines or (stripped and not stripped.startswith('#')):
            break
    try:
        return tomllib.loads('\n'.join(lines))
    except tomllib.TOMLDecodeError as error:
        raise InvalidContribution(f'шапка #@ не разобрана: {error}') from None


def _toml(text):
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise InvalidContribution(f'TOML не разобран: {error}') from None


def _order(value):
    if value is None:
        return 0
    if type(value) is not int:
        raise InvalidContribution(f'order — целое, получено {value!r}')
    return value


def _kinds(value, allowed=FOR_KINDS):
    kinds = tuple(value) if isinstance(value, list) else ((value,) if isinstance(value, str) else ())
    if not kinds or any(kind not in allowed for kind in kinds):
        raise InvalidContribution(f'for — из {list(allowed)} (можно несколько), получено {value!r}')
    return kinds


def _masks(value):
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise InvalidContribution('tools — список масок имён тулов')
    return tuple(value)


def parse_tab(module, tab, text):
    header = header_of(text)
    _toml(text)                                            # тело — валидный TOML (шаблон уходит фронтенду текстом)
    markup = scan(text)
    field_blocks = tuple(block for block in blocks(markup) if block.kind in ('key', 'spare'))
    fields = {'.'.join(map(str, target.path)) for target in markup.targets.values() if target.kind == 'key'}
    fields.update('.'.join(block.path) for block in field_blocks if block.kind == 'spare' and block.data.get('type') != 'entities')
    readonly = frozenset('.'.join(map(str, block.path)) for block in field_blocks if block.data.get('readonly') is True)
    if 'title' not in header:
        raise InvalidContribution('в шапке нет title')
    return Tab(module, tab, text_bank(header['title'], 'title'), _kinds(header.get('for')), _masks(header.get('tools')),
               _order(header.get('order')), text, frozenset(fields), readonly)


def _items(items, ids, what, kinds=FOR_KINDS):
    out = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise InvalidContribution(f'{what}[{index}]: пункт — таблица')
        kind = item.get('kind', 'item')
        if kind not in ITEM_KINDS:
            raise InvalidContribution(f'{what}[{index}]: kind — одно из {list(ITEM_KINDS)}')
        clean = dict(item, kind=kind)
        if kind != 'divider':
            item_id = item.get('id')
            if not isinstance(item_id, str) or not item_id:
                raise InvalidContribution(f'{what}[{index}]: нет id')
            if item_id in ids:
                raise InvalidContribution(f'{what}: id «{item_id}» повторяется в модуле')
            ids.add(item_id)
            clean['title'] = text_bank(item.get('title'), f'{item_id}.title')
            if 'help' in item:
                clean['help'] = text_bank(item['help'], f'{item_id}.help')
            if 'for' in item:
                clean['for'] = list(_kinds(item['for'], kinds))
            if 'tools' in item and kinds is FOR_KINDS:
                clean['tools'] = list(_masks(item['tools']))
            if 'tool' in item:
                # Канон v26.81: поля `tool` у пункта нет — действие только через контекст действия пользователя.
                raise InvalidContribution(f'{item_id}: поля tool у пункта нет — действие делает функция модуля через action')
            if 'items' in item:
                clean['items'] = _items(item['items'], ids, f'{item_id}.items', kinds)
        out.append(clean)
    return out


def parse_menu(module, group, text, ids, kinds=FOR_KINDS):
    """Группа пунктов меню: `.gui/activity_menu/` (`for` — agent / tool, `tools` — маски) или `.gui/files_menu/`
    (`for` — file / dir / workdir / disk, `tools` нет)."""
    header = header_of(text)
    body = _toml(text)
    items = body.get('item', [])
    if not isinstance(items, list):
        raise InvalidContribution('[[item]] — массив таблиц')
    return MenuGroup(module, group, _order(header.get('order')), tuple(_items(items, ids, 'item', kinds)))


def _color(value):
    if value is not None and (not isinstance(value, str) or len(value) != 7 or not value.startswith('#')):
        raise InvalidContribution('color — #rrggbb')
    return value


def parse_palette(module, palette, text):
    header = header_of(text)
    if 'title' not in header:
        raise InvalidContribution('в шапке нет title')
    return Palette(module, palette, text_bank(header['title'], 'title'),
                   text_bank(header['help'], 'help') if 'help' in header else {},
                   text_bank(header['hint'], 'hint') if 'hint' in header else {}, None, None,
                   _order(header.get('order')), _color(header.get('color'))), header.get('icon')


def parse_custom_tab(module, name, folder, text):
    """`tab.toml` вкладки модуля: `title` (обязателен), `help`, `icon` (путь в папке вкладки), `order`, `color`,
    `icons` (запасные значки: таблица «имя = путь в папке вкладки») → `(вкладка, icon, {имя: путь})`."""
    manifest = _toml(text)
    if 'title' not in manifest:
        raise InvalidContribution('нет title')
    icons = manifest.get('icons', {})
    if not isinstance(icons, dict) or not all(isinstance(key, str) and key and isinstance(value, str) and value
                                               for key, value in icons.items()):
        raise InvalidContribution('icons — таблица «имя = путь к SVG/PNG»')
    return (CustomTab(module, name, folder, text_bank(manifest['title'], 'title'),
                      text_bank(manifest['help'], 'help') if 'help' in manifest else {}, None, None,
                      _order(manifest.get('order')), _color(manifest.get('color'))), manifest.get('icon'), icons)


def parse_files_tree(module, text):
    """`.gui/files_tree.toml` → подписан ли модуль на щелчки в дереве файлов (`[clicks] enabled`, по умолчанию нет)."""
    data = _toml(text)
    clicks = data.get('clicks', {})
    if not isinstance(clicks, dict):
        raise InvalidContribution('[clicks] — таблица')
    enabled = clicks.get('enabled', False)
    if not isinstance(enabled, bool):
        raise InvalidContribution('[clicks].enabled — true или false')
    return enabled


def parse_lines(text, what):
    body = _toml(text)
    lines = body.get('line', [])
    if not isinstance(lines, list):
        raise InvalidContribution('[[line]] — массив таблиц')
    return [text_bank(line, f'{what}[{index}]') for index, line in enumerate(lines)]


def when_of(value, what):
    """Условие кадра строки субтитров: список вариантов, вариант — непустой список признаков из FRAME_TAGS (ИЛИ вариантов,
    И признаков). Нет поля — None (строка уместна в любом кадре)."""
    if value is None:
        return None
    if not isinstance(value, list) or not value:
        raise InvalidContribution(f'{what}: when — непустой список вариантов, вариант — список признаков кадра')
    out = []
    for variant in value:
        if not isinstance(variant, list) or not variant or not all(isinstance(tag, str) for tag in variant):
            raise InvalidContribution(f'{what}: when — вариант не непустой список признаков: {variant!r}')
        unknown = sorted(set(variant) - FRAME_TAGS)
        if unknown:
            raise InvalidContribution(f'{what}: незнакомые признаки кадра {unknown} (словарь: {sorted(FRAME_TAGS)})')
        out.append(tuple(variant))
    return tuple(out)


def parse_subtitles(text, what):
    """Строки субтитров файла → (строки [(текст, when)], отказы [причина]). Битая строка (текст, незнакомый признак
    кадра) — отказ и мимо, остальные строки файла берутся (канон v26.103: «строка не берётся»)."""
    body = _toml(text)
    lines = body.get('line', [])
    if not isinstance(lines, list):
        raise InvalidContribution('[[line]] — массив таблиц')
    out, problems = [], []
    for index, line in enumerate(lines):
        where = f'{what}[{index}]'
        try:
            if not isinstance(line, dict):
                raise InvalidContribution(f'{where}: строка — таблица с ru, en и, по желанию, when')
            bank = {key: value for key, value in line.items() if key != 'when'}
            out.append((text_bank(bank, where), when_of(line.get('when'), where)))
        except InvalidContribution as error:
            problems.append(str(error))
    return out, problems


def parse_about(module, text):
    body = _toml(text)
    for key in ('title', 'summary'):
        if key not in body:
            raise InvalidContribution(f'нет {key}')
    return About(module, text_bank(body['title'], 'title'), text_bank(body['summary'], 'summary'))


def parse_texts(module, text):
    body = _toml(text)
    out = {}
    for key, value in body.items():
        if not key.startswith(module + '.'):
            raise InvalidContribution(f'ключ «{key}» — без приставки имени модуля «{module}.»')
        out[key] = text_bank(value, key)
    return out


def parse_right(ctx, module, name, text):
    """Права из `.gui/rights/<имя>.yaml` (канон v26.95): список прав в формате секции `tools:` файла роли (строгий YAML
    ядра). Каждый тул — **свой** у модуля: модуль выдаёт GUI права только на свои тулы — иначе любой модуль раздал бы GUI
    права на чужие опасные тулы. Полную проверку прав делает модуль ролей при выдаче (`server/rights.py`).
    → `(модуль, имя файла, список прав)`."""
    try:
        documents = ctx.kernel_parse_strict_yaml_non_atomic(text)
    except ValueError as error:
        raise InvalidContribution(f'права — не строгий YAML: {error}') from None
    rights = documents[0] if len(documents) == 1 else None
    if not isinstance(rights, list) or not rights:
        raise InvalidContribution('права — непустой список в формате секции «tools:» файла роли')
    from kernel.tools import ToolNotFoundError
    for right in rights:
        tool = right.get('tool') if isinstance(right, dict) else None
        if not isinstance(tool, str) or not tool:
            raise InvalidContribution('у права в списке нет «tool»')
        try:
            owner = ctx.kernel_get_tool_info_atomic(tool).owner
        except ToolNotFoundError:
            raise InvalidContribution(f'тула «{tool}» нет') from None
        if owner != module:
            raise InvalidContribution(f'тул «{tool}» — модуля «{owner}», не «{module}»: права только на свои тулы')
    return module, name, tuple(rights)


# --- обход ------------------------------------------------------------------------------------------------------------

class Scanner:
    def __init__(self, ctx):
        self._ctx = ctx

    async def _run(self, act, *args):
        return (await self._ctx.kernel_get_act_atomic(act).run_async(*args)).value

    async def _is_dir(self, path):
        try:
            return (await self._run(INFO_ACT, path))[3]
        except OSError:
            return False

    async def _files(self, folder, extension):
        """Файлы папки с расширением, по имени; папки нет — пусто."""
        if not await self._is_dir(folder):
            return []
        entries = await self._run(LIST_ACT, folder)
        return sorted(entry[0] for entry in entries if entry[2] and entry[0].endswith(extension))

    async def _read_text(self, path):
        return (await self._run(READ_ACT, path)).decode('utf-8')

    async def _settings_icon(self, module, root):
        """Иконка настроек модуля (по желанию): `settings_icon.svg` или `settings_icon.png` в `.gui` → `(тип, байты)`;
        нет — `None` (окно рисует обычную шестерёнку). Оба файла сразу — WARNING, берётся SVG."""
        found = []
        for name in SETTINGS_ICONS:
            path = os.path.join(root, name)
            if await self._exists(path):
                found.append((name, path))
        if not found:
            return None
        if len(found) > 1:
            self._invalid(module, found[1][0], 'две иконки настроек — взята первая (SVG)')
        name, path = found[0]
        try:
            data = await self._run(READ_ACT, path)
        except OSError as error:
            self._invalid(module, name, error)
            return None
        return ICON_TYPES[os.path.splitext(name)[1]], bytes(data)

    async def _exists(self, path):
        try:
            await self._run(INFO_ACT, path)
            return True
        except OSError:
            return False

    async def _viewers(self, module, folder):
        """Просмотрщики модуля: подпапка на просмотрщик с `viewer.toml` и `index.html` (арх gui §4). Негодный —
        WARNING `gui.viewer_manifest_invalid` (модуль, папка, причина), остальные живут."""
        if not await self._is_dir(folder):
            return []
        out, seen = [], {}
        for entry in sorted(await self._run(LIST_ACT, folder)):
            name, is_file = entry[0], entry[2]
            if is_file:
                continue
            path = os.path.join(folder, name)
            try:
                types, viewer = await self._viewer(module, name, path)
            except (ValueError, OSError) as error:
                self._viewer_invalid(module, name, error)
                continue
            twice = sorted(set(types) & set(seen))
            if twice:
                self._viewer_invalid(module, name, f'тип {twice[0]} уже у просмотрщика «{seen[twice[0]]}» этого модуля')
                continue
            seen.update({content_type: name for content_type in types})
            out.append((types, viewer))
        return out

    async def _viewer(self, module, name, path):
        from modules.gui.public.viewers import Viewer, options_of, validate_preview_limits
        manifest = _toml(await self._read_text(os.path.join(path, 'viewer.toml')))
        embedded = manifest.get('embedded', False)
        types = manifest.get('types', [])
        if not isinstance(embedded, bool):
            raise InvalidContribution('embedded — логическое значение')
        if not isinstance(types, list) or (not types and not embedded) or not all(isinstance(item, str) and item for item in types):
            raise InvalidContribution('types — непустой список подсказок типа')
        if not await self._exists(os.path.join(path, 'index.html')):
            raise InvalidContribution('нет index.html')
        backend = manifest.get('backend')
        if backend is not None and (not isinstance(backend, str) or not backend):
            raise InvalidContribution('backend — имя публичной функции модуля')
        if await self._exists(os.path.join(path, 'backend.py')):
            # решение владельца 28.10: бекенд-часть — только публичная функция модуля (код модуля со своим контекстом);
            # файл, который gui исполнял бы у себя, больше не принимается — громко, чтобы автор не гадал, почему молчит
            raise InvalidContribution('backend.py не поддерживается: бекенд-часть — публичная функция модуля '
                                      '(backend = "имя" в манифесте)')
        if backend and not any(info.name == backend and info.function_class == FUNCTION_ASYNC
                               for info in self._ctx.kernel_get_module_public_functions_atomic(module)):
            raise InvalidContribution(f'backend «{backend}» — не асинхронная публичная функция модуля')
        lists = {}
        for key in ('scripts', 'styles'):
            value = manifest.get(key, [])
            if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
                raise InvalidContribution(f'{key} — список имён файлов папки')
            lists[key] = tuple(value)
        options = options_of(manifest.get('options'))
        types = tuple(self._ctx.kernel_normalize_type_hint_atomic(item) for item in types)
        describe = manifest.get('describe')
        if describe is not None and (not isinstance(describe, str) or not describe or not any(
                info.name == describe and info.function_class == FUNCTION_ASYNC
                for info in self._ctx.kernel_get_module_public_functions_atomic(module))):
            raise InvalidContribution('describe — имя асинхронной публичной функции модуля')
        limits = validate_preview_limits(self._ctx, module, manifest.get('preview_limits'))
        return types, Viewer(module, name, path, options, backend, lists['scripts'], lists['styles'], describe,
                             embedded, limits)

    async def _tool_views(self, module, folder):
        """Виды нод тулов модуля: подпапка на вид с `view.toml` и `view.js`. Маски `tools` — только тулы этого же
        модуля: маска, под которую попал чужой тул, — вид негоден. Негодный — WARNING `gui.gui_file_invalid`."""
        if not await self._is_dir(folder):
            return []
        out = []
        for entry in sorted(await self._run(LIST_ACT, folder)):
            name, is_file = entry[0], entry[2]
            if is_file:
                continue
            path = os.path.join(folder, name)
            try:
                out.append(await self._tool_view(module, name, path))
            except (ValueError, OSError) as error:
                self._invalid(module, os.path.join('tool_views', name), error)
        return out

    async def _tool_view(self, module, name, path):
        manifest = _toml(await self._read_text(os.path.join(path, 'view.toml')))
        tools = _masks(manifest.get('tools'))
        if not tools:
            raise InvalidContribution('tools — непустой список масок имён своих тулов')
        for mask in tools:
            foreign = sorted(info.name for info in self._ctx.kernel_find_tools_atomic(mask, 256) if info.owner != module)
            if foreign:
                raise InvalidContribution(f'маска «{mask}» задевает чужой тул «{foreign[0]}»')
        if not await self._exists(os.path.join(path, 'view.js')):
            raise InvalidContribution('нет view.js')
        title = manifest.get('title')
        if title is not None:
            title = text_bank(title, 'title')
        wants_wheel = manifest.get('wants_wheel', False)
        if not isinstance(wants_wheel, bool):
            raise InvalidContribution('wants_wheel — true или false')
        return ToolView(module, name, path, tools, title, wants_wheel)

    async def _icon_file(self, icon, folder, what):
        """Путь значка в папке вклада → `(байты, тип)`; путь вне папки, не SVG/PNG — отказ."""
        icon_path = self._ctx.kernel_sanitize_path_atomic(str(icon), folder)
        kind = ICON_TYPES.get(os.path.splitext(icon_path)[1].lower())
        if kind is None:
            raise InvalidContribution(f'{what} — SVG или PNG')
        return bytes(await self._run(READ_ACT, icon_path)), kind

    async def _with_icon(self, parsed, icon, folder):
        """Значок вклада (палитры, вкладки): путь в папке вклада → байты и тип."""
        if icon is None:
            return parsed
        data, kind = await self._icon_file(icon, folder, 'icon')
        return dataclasses.replace(parsed, icon=data, icon_type=kind)

    async def _custom_tabs(self, module, folder):
        """Вкладки модуля: подпапка на вкладку с `tab.toml` и `view.js`. Негодная — WARNING `gui.gui_file_invalid`."""
        if not await self._is_dir(folder):
            return []
        out = []
        for entry in sorted(await self._run(LIST_ACT, folder)):
            name, is_file = entry[0], entry[2]
            if is_file:
                continue
            path = os.path.join(folder, name)
            try:
                parsed, icon, icons = parse_custom_tab(module, name, path,
                                                       await self._read_text(os.path.join(path, 'tab.toml')))
                if not await self._exists(os.path.join(path, 'view.js')):
                    raise InvalidContribution('нет view.js')
                extra = []
                for key, file in sorted(icons.items()):
                    extra.append((key, *await self._icon_file(file, path, f'icons.{key}')))
                parsed = dataclasses.replace(parsed, icons=tuple(extra),
                                             badge=await self._exists(os.path.join(path, 'badge.js')))
                out.append(await self._with_icon(parsed, icon, path))
            except (ValueError, OSError) as error:
                self._invalid(module, os.path.join('custom_tabs', name), error)
        return out

    def _viewer_invalid(self, module, name, reason):
        self._ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.viewer_manifest_invalid',
                                       {'module': module, 'folder': name, 'reason': str(reason)})

    def _invalid(self, module, path, reason):
        self._ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.gui_file_invalid',
                                       {'module': module, 'file': path, 'reason': str(reason)})

    async def _each(self, module, folder, extension, parse):
        """Разобрать каждый файл папки; битый — оповещение и мимо."""
        out = []
        for name in await self._files(folder, extension):
            path = os.path.join(folder, name)
            try:
                out.append(await parse(name[:-len(extension)], await self._read_text(path), path))
            except (ValueError, OSError) as error:
                # Не по форме (в том числе путь значка вне папки, битая кодировка) или файл не читается — вклада нет.
                self._invalid(module, os.path.relpath(path, folder), error)
        return out

    async def scan(self):
        found = Contributions()
        tabs, menus, palettes, about, subtitles, announcements, bank, rights = [], [], [], [], [], [], {}, []
        viewers, tool_views, custom_tabs, tree_clicks, files_menus = [], [], [], [], []
        settings_icons = {}
        for info in self._ctx.kernel_get_modules_atomic(STATE_LOADED):
            root = os.path.join(info.path, GUI_DIR)
            if not await self._is_dir(root):
                continue
            module = info.name

            async def tab(name, text, path):
                return parse_tab(module, name, text)
            tabs += await self._each(module, os.path.join(root, 'activity_settings'), '.toml', tab)

            ids = set()

            async def menu(name, text, path):
                return parse_menu(module, name, text, ids)
            menus += await self._each(module, os.path.join(root, 'activity_menu'), '.toml', menu)

            file_ids = set()

            async def files_menu(name, text, path):
                return parse_menu(module, name, text, file_ids, FILE_KINDS)
            files_menus += await self._each(module, os.path.join(root, 'files_menu'), '.toml', files_menu)

            folder = os.path.join(root, 'palettes')

            async def palette(name, text, path, folder=folder):
                parsed, icon = parse_palette(module, name, text)
                return await self._with_icon(parsed, icon, folder)
            palettes += await self._each(module, folder, '.toml', palette)

            async def subtitle(name, text, path):
                lines, problems = parse_subtitles(text, name)
                for problem in problems:
                    self._invalid(module, os.path.join('subtitles', name + '.toml'), problem)
                return [(module, bank, when) for bank, when in lines]
            for lines in await self._each(module, os.path.join(root, 'subtitles'), '.toml', subtitle):
                subtitles += lines

            async def announcement(name, text, path):
                return [(module, line) for line in parse_lines(text, name)]
            for lines in await self._each(module, os.path.join(root, 'announcements'), '.toml', announcement):
                announcements += lines

            async def right(name, text, path):
                return parse_right(self._ctx, module, name, text)
            rights += await self._each(module, os.path.join(root, 'rights'), '.yaml', right)

            viewers += await self._viewers(module, os.path.join(root, 'viewers'))
            tool_views += await self._tool_views(module, os.path.join(root, 'tool_views'))
            custom_tabs += await self._custom_tabs(module, os.path.join(root, 'custom_tabs'))
            icon = await self._settings_icon(module, root)
            if icon is not None:
                settings_icons[module] = icon

            for name, parse, target in (('about.toml', parse_about, about), ('texts.toml', parse_texts, None),
                                        ('files_tree.toml', parse_files_tree, tree_clicks)):
                path = os.path.join(root, name)
                try:
                    text = await self._read_text(path)
                except OSError:
                    continue                                     # нет файла — нет вклада
                try:
                    value = parse(module, text)
                except ValueError as error:
                    self._invalid(module, name, error)
                    continue
                if target is None:
                    bank.update(value)
                elif target is tree_clicks:
                    if value:
                        tree_clicks.append(module)
                else:
                    target.append(value)
        return dataclasses.replace(found, tabs=tuple(sorted(tabs, key=lambda t: (t.order, t.module, t.tab))),
                                   menus=tuple(sorted(menus, key=lambda m: (m.order, m.module, m.group))),
                                   palettes=tuple(sorted(palettes, key=lambda p: (p.order, p.module, p.palette))),
                                   about=tuple(about), subtitles=tuple(subtitles), announcements=tuple(announcements),
                                   texts=bank, rights=tuple(rights), viewers=tuple(viewers),
                                   tool_views=tuple(tool_views), settings_icons=settings_icons,
                                   tree_clicks=tuple(tree_clicks),
                                   files_menus=tuple(sorted(files_menus, key=lambda m: (m.order, m.module, m.group))),
                                   custom_tabs=tuple(sorted(custom_tabs, key=lambda t: (t.order, t.module, t.name))))
