# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Адаптеры конфигов MCP (арх §2, «Слой адаптеров конфигов»): все общепринятые форматы индустрии.

`McpConfigAdapter` — база: `sniff(text, filename) → bool` («мой ли формат» — по структуре; расширение — подсказка) и
`parse(text, source) → [ServerConfig]`. Наследники по корневому ключу — из `JsonConfigAdapter` (JSON с комментариями
и общая нормализация полей сервера); TOML Codex — `CodexTomlAdapter`; YAML Continue — `ContinueYamlAdapter`
(разбор YAML — дверью ядра, её даёт модуль при сборке реестра: адаптер сам ядра не знает). Новый формат — новый
наследник и строка в `build_registry`; остальной модуль не трогается.

Чужие файлы только читаются: свои пометки модуль держит в своих настройках адресацией по именам.
"""
import dataclasses
import tomllib

from modules.mcp_tools.configs import jsonc
from modules.mcp_tools.configs.model import SSE, STDIO, STREAMABLE_HTTP, ConfigError, ServerConfig

#: Слова типа транспорта в конфигах разных клиентов → транспорт модели.
TRANSPORT_WORDS = {'stdio': STDIO, 'local': STDIO, 'http': STREAMABLE_HTTP, 'streamable-http': STREAMABLE_HTTP,
                   'streamable_http': STREAMABLE_HTTP, 'streamablehttp': STREAMABLE_HTTP, 'remote': STREAMABLE_HTTP,
                   'sse': SSE}
#: Синонимы адреса удалённого сервера: `url` (почти все), `serverUrl` (Windsurf), `httpUrl` (Gemini CLI — всегда
#: Streamable HTTP).
URL_KEYS = ('url', 'serverUrl', 'httpUrl')
#: Поля клиентов, которые модулю не нужны, но законны в своих файлах: в `extra` без доклада (одобрения тулов,
#: сроки и фильтры клиента, оформление) — иначе каждый честный конфиг Cline или Codex сыпал бы предупреждениями.
CLIENT_FIELDS = frozenset((
    'description', 'timeout', 'autoApprove', 'alwaysAllow', 'envFile', 'source', 'settings', 'trust', 'includeTools',
    'excludeTools', 'startup_timeout_sec', 'startup_timeout_ms', 'tool_timeout_sec', 'enabled_tools',
    'disabled_tools', 'connectionTimeout', 'requestOptions', 'oauth', 'gallery', 'version', 'icon', 'name', 'id',
    'networkTimeout', 'transportType', 'schema', 'cwdFromWorkspace', 'dev', 'env_vars',
))


def _text(value, what, source, server):
    if not isinstance(value, str):
        raise ConfigError(f'{what} — строка, получено {value!r}', source, server)
    return value


def _string_list(value, what, source, server):
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ConfigError(f'{what} — список строк', source, server)
    out = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (str, int, float)):
            raise ConfigError(f'{what}: элемент {item!r} — не строка', source, server)
        out.append(str(item))
    return tuple(out)


def _string_map(value, what, source, server):
    """Словарь строк (окружение, заголовки): числа и логика переводятся в текст (так их понимает ОС и HTTP)."""
    if value is None:
        return ()
    if not isinstance(value, dict):
        raise ConfigError(f'{what} — словарь', source, server)
    out = []
    for key, item in value.items():
        if isinstance(item, bool):
            item = 'true' if item else 'false'
        if not isinstance(item, (str, int, float)):
            raise ConfigError(f'{what}.{key} — строка, получено {item!r}', source, server)
        out.append((str(key), str(item)))
    return tuple(out)


def _bool(value, what, source, server):
    if not isinstance(value, bool):
        raise ConfigError(f'{what} — true или false, получено {value!r}', source, server)
    return value


class McpConfigAdapter:
    """База адаптера. `name` — имя формата в докладах."""

    name = None

    def sniff(self, text, filename):
        raise NotImplementedError

    def parse(self, text, source=''):
        raise NotImplementedError

    def server(self, name, fields, source):
        """Запись сервера (словарь полей формата) → `ServerConfig`. Общая нормализация для всех форматов: синонимы
        адреса, слова транспорта, окружение и заголовки, включённость, свои пометки обязательности."""
        if not isinstance(name, str) or not name.strip():
            raise ConfigError(f'имя сервера — непустая строка, получено {name!r}', source)
        name = name.strip()
        if not isinstance(fields, dict):
            raise ConfigError('запись сервера — объект', source, name)
        rest = dict(fields)
        command = rest.pop('command', None)
        args = _string_list(rest.pop('args', None), 'args', source, name)
        env = _string_map(rest.pop('env', None), 'env', source, name)
        cwd = rest.pop('cwd', None)
        cwd = _text(cwd, 'cwd', source, name) if cwd is not None else ''
        urls = [(key, rest.pop(key)) for key in URL_KEYS if key in rest]
        if len(urls) > 1:
            raise ConfigError(f'адрес задан дважды: {", ".join(key for key, _ in urls)}', source, name)
        url_key, url = urls[0] if urls else (None, None)
        headers = _string_map(rest.pop('headers', None), 'headers', source, name)
        kind = rest.pop('type', None)
        if kind is None:
            kind = rest.pop('transport', None)
        disabled = False
        if 'disabled' in rest:
            disabled = _bool(rest.pop('disabled'), 'disabled', source, name)
        if 'enabled' in rest:
            disabled = disabled or not _bool(rest.pop('enabled'), 'enabled', source, name)
        required = rest.pop('required', None)
        if required is not None:
            required = _bool(required, 'required', source, name)
        marks = rest.pop('requiredTools', None)
        required_tools = ()
        if marks is not None:
            if not isinstance(marks, dict):
                raise ConfigError('requiredTools — словарь «тул → true/false»', source, name)
            required_tools = tuple((str(key), _bool(value, f'requiredTools.{key}', source, name))
                                   for key, value in marks.items())
        if command is not None and url is not None:
            raise ConfigError('у сервера и command, и адрес — какой транспорт?', source, name)
        transport = self._transport(kind, command, url, url_key, source, name)
        if transport == STDIO:
            if command is None:
                raise ConfigError('сервер stdio без command', source, name)
            command = _text(command, 'command', source, name)
            if not command.strip():
                raise ConfigError('command пуст', source, name)
            url = ''
        else:
            if url is None:
                raise ConfigError(f'сервер {transport} без адреса', source, name)
            url = _text(url, url_key or 'url', source, name)
            if not (url.startswith('http://') or url.startswith('https://')):
                raise ConfigError(f'адрес сервера — http:// или https://, получено {url!r}', source, name)
            command = ''
        unknown = tuple(sorted(key for key in rest if key not in CLIENT_FIELDS))
        return ServerConfig(name=name, transport=transport, command=command, args=args, env=env, cwd=cwd, url=url,
                            headers=headers, disabled=disabled, required=required, required_tools=required_tools,
                            extra=tuple(sorted(rest.items(), key=lambda pair: pair[0])), unknown=unknown,
                            source=source)

    def _transport(self, kind, command, url, url_key, source, name):
        if kind is not None:
            if not isinstance(kind, str) or kind.strip().lower() not in TRANSPORT_WORDS:
                raise ConfigError(f'тип транспорта {kind!r} неизвестен (знаю: {", ".join(TRANSPORT_WORDS)})',
                                  source, name)
            return TRANSPORT_WORDS[kind.strip().lower()]
        if command is not None:
            return STDIO
        if url is None:
            raise ConfigError('ни command, ни адреса сервера', source, name)
        if url_key == 'httpUrl':
            return STREAMABLE_HTTP
        path = url.split('?', 1)[0].rstrip('/') if isinstance(url, str) else ''
        return SSE if path.endswith('/sse') else STREAMABLE_HTTP


class JsonConfigAdapter(McpConfigAdapter):
    """JSON-форматы: разбор с комментариями, сниф по корневому ключу (`ROOT`) и виду его значения (`SHAPE`)."""

    ROOT = None
    SHAPE = dict

    def _load(self, text, source=''):
        try:
            return jsonc.loads(text)
        except ValueError as error:
            raise ConfigError(f'не JSON: {error}', source) from None

    def _root(self, value):
        return value.get(self.ROOT) if isinstance(value, dict) else None

    def sniff(self, text, filename):
        try:
            value = jsonc.loads(text)
        except ValueError:
            return False
        return isinstance(self._root(value), self.SHAPE)

    def parse(self, text, source=''):
        root = self._root(self._load(text, source))
        if not isinstance(root, self.SHAPE):
            raise ConfigError(f'нет корневого {self.ROOT!r} нужного вида', source)
        return self._servers(root, source)

    def _servers(self, root, source):
        return [self.server(name, fields, source) for name, fields in root.items()]


class McpServersObjectAdapter(JsonConfigAdapter):
    """`{"mcpServers": {имя: запись}}` — LM Studio, Claude Desktop, Claude Code, Cursor, Windsurf, Cline, Gemini
    CLI; свой `mcp.json` модуля — тот же формат (совместим с LM Studio)."""

    name = 'mcpServers'
    ROOT = 'mcpServers'


class VsCodeServersAdapter(JsonConfigAdapter):
    """VS Code: `mcp.json` — `{"servers": {…}, "inputs": […]}`; в `settings.json` — `{"mcp": {"servers": {…}}}`.
    Записи несут явный `type`."""

    name = 'vscode'
    ROOT = 'servers'

    def parse(self, text, source=''):
        """Записи плюс объявленные файлом входы (`inputs`: `{id, description, password}`) — каждой записи, для
        подстановки `${input:id}` при подъёме."""
        value = self._load(text, source)
        root = self._root(value)
        if not isinstance(root, dict):
            raise ConfigError(f'нет корневого {self.ROOT!r} нужного вида', source)
        nested = value.get('mcp') if isinstance(value.get('mcp'), dict) else {}
        declared = value.get('inputs') if isinstance(value.get('inputs'), list) else nested.get('inputs')
        declared = declared if isinstance(declared, list) else []
        inputs = tuple((item['id'], item.get('description') if isinstance(item.get('description'), str) else '')
                       for item in declared if isinstance(item, dict) and isinstance(item.get('id'), str))
        return [dataclasses.replace(server, inputs=inputs) for server in self._servers(root, source)]

    def _root(self, value):
        if not isinstance(value, dict):
            return None
        if isinstance(value.get('servers'), dict):
            return value['servers']
        nested = value.get('mcp')
        return nested.get('servers') if isinstance(nested, dict) else None


class ZedContextServersAdapter(JsonConfigAdapter):
    """Zed: `{"context_servers": {имя: запись}}`; `command` — либо строка с `args`, либо объект `{path, args, env}`
    (прежняя форма)."""

    name = 'zed'
    ROOT = 'context_servers'

    def _servers(self, root, source):
        out = []
        for name, fields in root.items():
            if isinstance(fields, dict) and isinstance(fields.get('command'), dict):
                fields = dict(fields)
                command = fields.pop('command')
                fields['command'] = command.get('path')
                for key in ('args', 'env'):
                    if key in command:
                        fields[key] = command[key]
            out.append(self.server(name, fields, source))
        return out


class ContinueArrayAdapter(JsonConfigAdapter):
    """Continue в JSON: `{"mcpServers": [{"name": …, …}]}` и прежнее
    `{"experimental": {"modelContextProtocolServers": [{"transport": {…}}]}}` (имени нет — `server1`, `server2`, …)."""

    name = 'continue'
    ROOT = 'mcpServers'
    SHAPE = list

    def _root(self, value):
        if not isinstance(value, dict):
            return None
        if isinstance(value.get('mcpServers'), list):
            return value['mcpServers']
        experimental = value.get('experimental')
        if isinstance(experimental, dict) and isinstance(experimental.get('modelContextProtocolServers'), list):
            return experimental['modelContextProtocolServers']
        return None

    def _servers(self, root, source):
        return continue_servers(self, root, source)


def continue_servers(adapter, items, source):
    out = []
    for index, item in enumerate(items, 1):
        if not isinstance(item, dict):
            raise ConfigError(f'запись сервера №{index} — объект', source)
        fields = dict(item)
        transport = fields.pop('transport', None)
        if isinstance(transport, dict):
            fields.update(transport)
        elif transport is not None:
            fields['transport'] = transport
        name = fields.pop('name', None) or f'server{index}'
        out.append(adapter.server(name, fields, source))
    return out


class CodexTomlAdapter(McpConfigAdapter):
    """OpenAI Codex CLI: `config.toml`, таблицы `[mcp_servers.<имя>]` (stdlib `tomllib`). Свои ключи формата:
    `http_headers` — заголовки, `enabled` — включённость."""

    name = 'codex'

    def _load(self, text, source=''):
        try:
            return tomllib.loads(text)
        except tomllib.TOMLDecodeError as error:
            raise ConfigError(f'не TOML: {error}', source) from None

    def sniff(self, text, filename):
        try:
            value = tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            return False
        return isinstance(value.get('mcp_servers'), dict)

    def parse(self, text, source=''):
        root = self._load(text, source).get('mcp_servers')
        if not isinstance(root, dict):
            raise ConfigError('нет таблиц [mcp_servers.<имя>]', source)
        out = []
        for name, fields in root.items():
            if isinstance(fields, dict) and 'http_headers' in fields:
                fields = dict(fields)
                fields['headers'] = fields.pop('http_headers')
            out.append(self.server(name, fields, source))
        return out


class ContinueYamlAdapter(McpConfigAdapter):
    """Continue в YAML: `config.yaml` и блоки `.continue/mcpServers/*.yaml` — `mcpServers:` списком записей с
    `name`. Разбор YAML — дверью ядра (`load(text)` даёт модуль)."""

    name = 'continue_yaml'

    def __init__(self, load):
        self._loader = load

    def _value(self, text):
        return self._loader(text)

    def sniff(self, text, filename):
        if not (filename.endswith('.yaml') or filename.endswith('.yml')):
            return False
        try:
            value = self._value(text)
        except ValueError:
            return False
        return isinstance(value, dict) and isinstance(value.get('mcpServers'), list)

    def parse(self, text, source=''):
        try:
            value = self._value(text)
        except ValueError as error:
            raise ConfigError(f'не YAML: {error}', source) from None
        if not isinstance(value, dict) or not isinstance(value.get('mcpServers'), list):
            raise ConfigError('нет списка mcpServers', source)
        return continue_servers(self, value['mcpServers'], source)


def build_registry(yaml_load):
    """Реестр адаптеров в порядке опроса: специфичные раньше общих (массив `mcpServers` Continue — раньше
    объекта `mcpServers`; TOML и YAML — последними, у них свой сниф)."""
    return (ZedContextServersAdapter(), VsCodeServersAdapter(), ContinueArrayAdapter(), McpServersObjectAdapter(),
            CodexTomlAdapter(), ContinueYamlAdapter(yaml_load))


def parse_config(registry, text, filename, source=''):
    """Текст файла → (адаптер, [ServerConfig]). Ни один адаптер не узнал формат — `ConfigError`. Повтор имени
    сервера в одном файле — `ConfigError` (кто из двух прав — решать человеку)."""
    for adapter in registry:
        if adapter.sniff(text, filename):
            servers = adapter.parse(text, source)
            seen = set()
            for server in servers:
                if server.name in seen:
                    raise ConfigError(f'имя сервера {server.name!r} повторяется', source)
                seen.add(server.name)
            return adapter, servers
    raise ConfigError('формат не узнан ни одним адаптером (mcpServers, servers, context_servers, '
                      '[mcp_servers.*], mcpServers: в YAML)', source)
