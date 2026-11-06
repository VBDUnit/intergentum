# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Файлы копии системы, которыми управляет смоук (арх §II.2; ТЗ `TZ_module_smoke` §4.3, §5) — чистые функции.

Файлы собираются **по шаблону**: значения — наши и пути прогона; чужих файлов шаблон не правит (вариант А владельца
05.11). Строки — только литералами TOML: путь — `'…'`, текст файла для аргумента корня — `'''…'''`. Экранирования
нет, значит, и писателя TOML нет: литерал, которому мешает его кавычка, — отказ. Собранный файл разбирается
`tomllib` и сверяется с задуманным значением — расхождение есть ошибка шаблона, не сценария (`TemplateError`).

Табель копии — табель системы с одной заменой: `critical = true` в секции `[gui]` → `critical = false`; разбором
сверяется, что отличается только `gui.critical`."""
import tomllib

from modules.diag_smoke.scenario import ROOT_AGENT, FileArgument

INFERENCE = 'inference'
BOOTSTRAP = 'bootstrap'
FILES = 'files'
ROLES = 'roles'
RECORDER = 'recorder'
GUI = 'gui'
SMOKE = 'diag_smoke'
#: Модули, файл настроек которых у копии всегда смоука (в режиме `user` файл пользователя для них не копируется).
MANAGED_MODULES = (INFERENCE, BOOTSTRAP, FILES, ROLES, RECORDER, GUI, SMOKE)
PROVIDER = 'scenario'
TABLE_GUI_CRITICAL = '[gui]\ncritical = true\n'
TABLE_GUI_OPTIONAL = '[gui]\ncritical = false\n'


class TemplateError(ValueError):
    """Файл смоука не собрался: значение не ложится в литерал или разбор не совпал с задуманным."""


def literal(value):
    """Строка → литерал TOML `'…'`; одинарная кавычка или перевод строки внутри — отказ."""
    if not isinstance(value, str) or "'" in value or '\n' in value or '\r' in value:
        raise TemplateError(f'the value {value!r} cannot be written as a TOML literal string (a quote or a line '
                            f'break inside)')
    return f"'{value}'"


def text_literal(value):
    """Текст файла → многострочный литерал TOML `'''…'''`; тройная одинарная кавычка внутри — отказ."""
    if not isinstance(value, str) or "'''" in value or value.endswith("'"):
        raise TemplateError("a text with ''' inside or ending with ' cannot be written as a TOML literal")
    return f"'''\n{value}'''"


def _checked(text, expected):
    try:
        parsed = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise TemplateError(f'a file of the copy does not parse: {error}') from None
    if parsed != expected:
        raise TemplateError(f'a file of the copy parses into {parsed!r}, expected {expected!r}')
    return text


def inference(script_path, stock_providers):
    """Инференс копии: единственный провайдер — сценарный; у провайдеров умолчаний поставки — `enabled = false`."""
    lines = [f'default_provider = "{PROVIDER}"', '', f'[providers.{PROVIDER}]', 'family = "SCENARIO"',
             'dialect = "scenario"', 'placement = "local"', 'default_model = "scenario"',
             f'extra = {{ script = {literal(script_path)} }}']
    providers = {PROVIDER: {'family': 'SCENARIO', 'dialect': 'scenario', 'placement': 'local',
                            'default_model': 'scenario', 'extra': {'script': script_path}}}
    for name in sorted(stock_providers):
        if name == PROVIDER or not name.replace('_', '').replace('-', '').isalnum():
            raise TemplateError(f'a stock provider name {name!r} cannot stand in a table header')
        lines += ['', f'[providers.{name}]', 'enabled = false']
        providers[name] = {'enabled': False}
    return _checked('\n'.join(lines) + '\n', {'default_provider': PROVIDER, 'providers': providers})


def bootstrap(root, texts):
    """Модуль старта копии: корень из сценария; задача пуста — её даёт первая строка stdin. `texts` — путь файла
    аргумента → его текст (для `{ file = … }`)."""
    lines = ['[root]', f'kind = "{root.kind}"', 'task = ""']
    table = {'kind': root.kind, 'task': ''}
    if root.kind == ROOT_AGENT:
        lines.append(f'role = {literal(root.role)}')
        table['role'] = root.role
    else:
        lines.append(f'name = {literal(root.name)}')
        table['name'] = root.name
        args = {}
        lines += ['', '[root.args]']
        for key, value in root.args:
            if not key.replace('_', '').isalnum():
                raise TemplateError(f'an argument name {key!r} of the root tool cannot stand as a TOML key')
            text = texts[value.path] if isinstance(value, FileArgument) else value
            written = text_literal(text) if '\n' in text else literal(text)
            lines.append(f'{key} = {written}')
            args[key] = text
        table['args'] = args
    return _checked('\n'.join(lines) + '\n', {'root': table})


def files(workdir):
    return _checked(f'[working_dir]\noverride = {literal(workdir)}\n', {'working_dir': {'override': workdir}})


def roles():
    return _checked('[scan]\ninclude_working_dir = true\n', {'scan': {'include_working_dir': True}})


def recorder():
    return _checked('[record]\nautostart = true\n', {'record': {'autostart': True}})


def disabled_module():
    """Модуль выключен в копии: окно (сервер, браузер, порт) и сам смоук (решение владельца 05.11: смоук внутри
    смоука — лавина копий системы)."""
    return _checked('[module]\ndisabled = true\n', {'module': {'disabled': True}})


def kernel(swap_dir, key_path):
    """Ядро копии (ответ владельца В10 — (а)): своп блоков и главный ключ защищённых настроек — в папке прогона: две
    системы в одной папке свопа прибирали бы файлы друг друга, а ключ в хранилище ОС копии не нужен."""
    text = f'block_swap_dir = {literal(swap_dir)}\nprotected_settings_key_path = {literal(key_path)}\n'
    return _checked(text, {'block_swap_dir': swap_dir, 'protected_settings_key_path': key_path})


def modules_table(text):
    """Табель копии: у `gui` снята критичность — выключенный критический модуль ядро считает фатальной ошибкой
    запуска. Замена ровно в одном месте; разбором сверяется, что изменилось только `gui.critical`."""
    if text.count(TABLE_GUI_CRITICAL) != 1:
        raise TemplateError('the module table has no single «[gui] critical = true» section to switch off')
    result = text.replace(TABLE_GUI_CRITICAL, TABLE_GUI_OPTIONAL)
    try:
        before, after = tomllib.loads(text), tomllib.loads(result)
    except tomllib.TOMLDecodeError as error:
        raise TemplateError(f'the module table does not parse: {error}') from None
    before.setdefault(GUI, {})['critical'] = False
    if before != after:
        raise TemplateError('switching gui off changed more of the module table than gui.critical')
    return result
