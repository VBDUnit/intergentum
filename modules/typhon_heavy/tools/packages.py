# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы `list_packages` и `describe_package` (арх §7): чтение готового каталога пакетов, без внешнего взаимодействия.

Три ступени описания выходят сами (арх §7 «Про `section`»): имена пакетов — в описании `run_python`; обзор пакета —
`describe_package` без раздела; раздел целиком — с разделом. Тела — две ветки одной функции модуля `_package_prompt`
(арх §7 DRY). Разделы и их промпты собирает воркер библиотеки (`catalog_async`, поля `groups` и `group_prompts`
записи каталога); раздела, которого у пакета нет, — ответ с перечнем тех, что есть.

Ответ — с меткой `import`: описание пакета написал автор фасада, это код чужого модуля."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.tools import ToolArgument
from modules.typhon_heavy import state, texts

GROUP = 'python'
MODULE = 'typhon_heavy'
IMPORT_KEY = 'import'
#: Таймаут жизни тулов чтения каталога, секунды: чтение готового каталога в памяти мгновенно; минута — с запасом на
#: нагруженную машину (принцип таймаутов 19.10).
DEFAULT_TIMEOUT = 60
META = {'auto_export_mark': [], 'auto_import_mark': []}


def _argument(name, ru, en, *, optional=False):
    return ToolArgument(name, 'text', {'ru': ru, 'en': en}, optional=optional)


CONTEXT = _argument('context', 'зачем — что хотим узнать (для сжатия больших ответов)',
                    'why — what we want to learn (used to compress large answers)', optional=True)


def _imported(text):
    message = Message((TextChunk(text),))
    message.meta.set(AREA_GLOBAL, IMPORT_KEY, MODULE)
    return message


def _package_prompt(name=None, section=None):
    """Каталог (без имени) или описание пакета (с именем; с разделом — раздел)."""
    catalog = state.CATALOG
    if catalog is None:
        return texts.text('catalog_not_ready')
    if name is None:
        if not catalog.packages:
            return texts.text('no_packages')
        return '\n'.join(texts.text('package_source', name=package.name, module=package.module or '—',
                                    description=package.description) for package in catalog.packages)
    package = catalog.find(name)
    if package is None:
        known = ', '.join(catalog.names()) or texts.text('no_packages_known')
        return texts.text('unknown_package', name=name, known=known)
    if section is None or not section.strip():
        return package.prompt
    prompts = dict(package.group_prompts)
    wanted = section.strip()
    if wanted not in prompts:
        known = ', '.join(name for name, _ in package.groups) or '—'
        return texts.text('no_section', name=package.name, section=wanted, known=known)
    return prompts[wanted]


async def list_packages(context=None):
    return _imported(_package_prompt())


async def describe_package(package, section=None, context=None):
    return _imported(_package_prompt(package, section))


def build_list_descriptor():
    return dict(
        name='list_packages',
        description={'ru': 'Перечень пакетов для скриптов run_python: имя, что делает, из какого модуля пришёл.',
                     'en': 'List the packages available to run_python scripts: name, what it does, which module '
                           'brought it.'},
        arguments=(CONTEXT,), group=GROUP, external=False, meta=META, required=False,
        default_timeout=DEFAULT_TIMEOUT)


def build_describe_descriptor():
    return dict(
        name='describe_package',
        description={'ru': 'Подробное описание пакета для скриптов run_python: типы, методы, свойства. Без раздела — '
                           'обзор; с разделом — раздел целиком.',
                     'en': 'Describe a run_python package in detail: types, methods, properties. Without a section — '
                           'an overview; with a section — that section in full.'},
        arguments=(_argument('package', 'имя пакета из list_packages', 'package name from list_packages'),
                   _argument('section', 'раздел описания пакета', 'section of the package description', optional=True),
                   CONTEXT),
        group=GROUP, external=False, meta=META, required=False, default_timeout=DEFAULT_TIMEOUT)


TOOLS = ((build_list_descriptor, list_packages), (build_describe_descriptor, describe_package))
