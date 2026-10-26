# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сведения регистрации аватара по MCP-тулу (арх §7, §15): описание, аргументы из `inputSchema`, группа,
обязательность, мета. Регистрирует `main.py` (шаг модуля), здесь — только данные.

- Описание — `description` MCP-тула (у MCP один язык — язык сервера; `ru` и `en` — один текст); пусто — служебная
  строка «тул X сервера Y».
- Аргументы — верхние свойства `inputSchema`: вид `text` (агент пишет значение строкой, а число, логику, объект и
  список — JSON-текстом; тело переводит обратно по схеме), байтовые свойства (`contentEncoding`) — `chunks`;
  обязательные — из `required`. Имя аргумента — по алфавиту системы (`naming.to_system_name`), повтор после приведения
  без регистра — числовой хвост; соответствие «имя аргумента → имя свойства» хранит аватар.
- Группа — имя сервера из рукопожатия (поле `serverInfo.name`), нет его — имя записи конфига.
- Обязательность — каскад: точечная настройка `[tools].required.<сервер>.<тул>` → пометка тула в конфиге
  (`requiredTools`) → пометка сервера в конфиге (`required`) → порог `[tools].optional_over` (сервер с большим числом
  тулов — опциональные) → настройка файла `[configs].file_required.<путь>` → `[tools].required_default`.
"""
import dataclasses

from kernel.tools import CHUNKS, TEXT, ToolArgument
from modules.mcp_tools import texts
from modules.mcp_tools.avatars.naming import to_system_name
from modules.mcp_tools.lib.mcpwire import schema as wire_schema
from modules.mcp_tools.lib.mcpwire.jsonrpc import VERSION as JSONRPC_VERSION
from modules.mcp_tools.lib.mcpwire.tools import ANNOTATION_HINTS

#: Имена аргументов, зарезервированные ядром (арх 044 §2.1: `tool` — ключ имени тула во всех колеях вызова); такое
#: свойство схемы получает хвост.
RESERVED = ('tool',)
#: Метка потоков `export`/`import` вызова и ответа аватара (арх §7, v26.28): `MCP.<имя тула>`.
MARK_PREFIX = 'MCP.'


@dataclasses.dataclass(frozen=True)
class AvatarPlan:
    """Что регистрировать по одному MCP-тулу. `arguments` — `ToolArgument`, `mapping` — пары «имя аргумента → имя
    свойства схемы», `specs` — `ArgumentSpec` по тем же именам аргументов."""

    server: str
    mcp_name: str
    descriptor: object
    description: dict
    arguments: tuple
    mapping: tuple
    specs: tuple
    group: str
    required: bool
    meta_without_marks: tuple

    def meta(self, name):
        mark = (MARK_PREFIX + name,)
        return self.meta_without_marks + (('auto_export_mark', mark), ('auto_import_mark', mark))

    def registration(self, name, timeout):
        """Всё, что идёт в регистрацию, кроме тела, — для сравнения при пересинхронизации."""
        return (self.description, self.arguments, self.meta(name), self.group, self.required, timeout)


@dataclasses.dataclass(frozen=True)
class Avatar:
    """Зарегистрированный аватар: имя в системе, сведения, по которым зарегистрирован, и их снимок для сравнения."""

    name: str
    plan: AvatarPlan
    registration: tuple

    @property
    def key(self):
        return self.name.casefold()

    def property_of(self, argument):
        return dict(self.plan.mapping).get(argument.casefold())

    def spec_of(self, argument):
        return dict(self.plan.specs).get(argument.casefold())


def _arguments(descriptor):
    specs = wire_schema.arguments(descriptor.input_schema)
    used = set()
    arguments, mapping, named_specs = [], [], []
    for spec in specs:
        base = to_system_name(spec.name)
        if base.casefold() in RESERVED:
            base = f'{base}_arg'
        name = base
        index = 1
        while name.casefold() in used:
            index += 1
            name = f'{base}{index}'
        used.add(name.casefold())
        text = spec.description.strip()
        description = {'ru': text, 'en': text} if text else texts.both('argument_description', argument=spec.name)
        arguments.append(ToolArgument(name, CHUNKS if spec.binary else TEXT, description, optional=not spec.required))
        mapping.append((name.casefold(), spec.name))
        named_specs.append((name.casefold(), spec))
    return tuple(arguments), tuple(mapping), tuple(named_specs)


def _required(record, mcp_name, tool_count, settings):
    server = record.config
    marks = settings.tools.required.get(server.name, {})
    if mcp_name in marks:
        return marks[mcp_name]
    config_marks = dict(server.required_tools)
    if mcp_name in config_marks:
        return config_marks[mcp_name]
    if server.required is not None:
        return server.required
    if tool_count > settings.tools.optional_over:
        return False
    file_default = settings.configs.file_required.get(record.file)
    if file_default is not None:
        return file_default
    return settings.tools.required_default


def _named(items):
    return {item['name']: item.get('description') if isinstance(item.get('description'), str) else ''
            for item in items}


def plans(record, connection, settings):
    """Сведения регистрации по всем MCP-тулам поднятого сервера → (кортеж `AvatarPlan`, кортеж (имя MCP-тула,
    причина) непригодных: битая схема)."""
    info = connection.info
    group = info.name.strip() or record.config.name
    prompts, resources = _named(connection.prompts), _named(connection.resources)
    additional = tuple(('prompt', name, text) for name, text in prompts.items()) + tuple(
        ('resource', name, text) for name, text in resources.items())
    common = (('mcp', True), ('mcp.prompts', prompts), ('mcp.resources', resources),
              ('additionalmessages', additional), ('mcp.jsonrpc', JSONRPC_VERSION), ('mcp.id', info.request_id),
              ('mcp.server.name', info.name), ('mcp.server.version', info.server_version),
              ('mcp.config', record.config.name))
    out, refused = [], []
    count = len(connection.tools)
    for descriptor in connection.tools:
        try:
            arguments, mapping, specs = _arguments(descriptor)
        except wire_schema.SchemaError as error:
            refused.append((descriptor.name, f'inputSchema не читается: {error}'))
            continue
        text = (descriptor.description or '').strip()
        description = {'ru': text, 'en': text} if text else texts.both(
            'tool_description', tool=descriptor.name, server=record.config.name)
        annotations = {key: descriptor.annotations[key] for key in ANNOTATION_HINTS
                       if isinstance(descriptor.annotations.get(key), bool)}
        meta = common + (('mcp.tool', descriptor.name), ('mcp.annotations', annotations))
        if descriptor.output_schema is not None:
            meta += (('mcp.output_schema', descriptor.output_schema),)
        out.append(AvatarPlan(record.config.name, descriptor.name, descriptor, description, arguments,
                              mapping, specs, group, _required(record, descriptor.name, count, settings), meta))
    return tuple(out), tuple(refused)
