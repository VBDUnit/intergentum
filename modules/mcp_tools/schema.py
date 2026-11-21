# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля подключения внешних тулов MCP (арх §13; ТЗ модуля §4.2) — валидирует ядро
(`kernel_get_module_settings_atomic(schema)`). Умолчания совпадают с `#@ default` в `settings.toml`."""
import dataclasses

#: Порядок предпочтения версий протокола по умолчанию: новейшая первой (её клиент предлагает в `initialize`).
DEFAULT_VERSIONS = ('2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05')
#: Переменные окружения хозяина, которые получает сервер stdio сверх своих из конфига: тот же набор, что у
#: эталонных клиентов MCP, — без них `npx`, `uvx` и интерпретаторы не находят себя и домашнюю папку, а остальное
#: окружение (ключи, токены) чужому процессу не отдаётся.
DEFAULT_INHERIT_ENV = ('HOME', 'LOGNAME', 'PATH', 'SHELL', 'TERM', 'USER', 'APPDATA', 'HOMEDRIVE', 'HOMEPATH',
                       'LOCALAPPDATA', 'PROCESSOR_ARCHITECTURE', 'SYSTEMDRIVE', 'SYSTEMROOT', 'TEMP', 'USERNAME',
                       'USERPROFILE', 'PROGRAMFILES')


@dataclasses.dataclass
class ConfigsSettings:
    files: list[str] = dataclasses.field(default_factory=lambda: ['mcp.json'])
    watch: bool = True
    discover: bool = True
    file_required: dict[str, bool] = dataclasses.field(default_factory=dict)
    lift_default: str = 'when_possible'


@dataclasses.dataclass
class ToolsSettings:
    required_default: bool = True
    optional_over: int = 20
    timeout_sec: int = 60
    max_output_kib: int = 16
    required: dict[str, dict[str, bool]] = dataclasses.field(default_factory=dict)
    rename: dict[str, dict[str, str]] = dataclasses.field(default_factory=dict)
    trust_annotations: bool = True
    resolve_resource_links: bool = True
    restore: dict[str, dict[str, str]] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class ProtocolSettings:
    versions: list[str] = dataclasses.field(default_factory=lambda: list(DEFAULT_VERSIONS))
    request_timeout_sec: int = 60
    max_frame_mb: int = 64
    max_pending: int = 1000


@dataclasses.dataclass
class StdioSettings:
    kill_grace_sec: int = 5
    inherit_env: list[str] = dataclasses.field(default_factory=lambda: list(DEFAULT_INHERIT_ENV))
    stderr_tail_kb: int = 4


@dataclasses.dataclass
class HttpSettings:
    read_timeout_sec: int = 600
    listen: bool = True
    reconnect_sec: int = 5


@dataclasses.dataclass
class AuthEntry:
    token: str = ''
    header: str = 'Authorization'
    scheme: str = 'Bearer'
    client_id: str = ''
    client_secret: str = ''
    client_auth: str = 'client_secret_post'
    scope: str = ''


@dataclasses.dataclass
class OAuthSettings:
    enabled: bool = True
    redirect_host: str = '127.0.0.1'
    redirect_port: int = 33418
    login_timeout_sec: int = 600
    client_name: str = 'Agent tools over MCP'
    open_browser: bool = True
    listener_idle_sec: int = 3600


@dataclasses.dataclass
class InputEntry:
    value: str = ''
    description: str = ''


@dataclasses.dataclass
class ServerEntry:
    enabled: bool = True
    source: str = ''
    status: str = ''
    lift: str = ''
    prefix: str = ''
    include_in_skill: bool = True
    timeout_sec: str = 'default'
    max_output_kib: str = 'default'


@dataclasses.dataclass
class SkillToolEntry:
    included: bool = True
    timeout_sec: str = 'default'
    max_output_kib: str = 'default'


AUTO_CONSTRAINT = 'auto'


@dataclasses.dataclass
class SkillArgumentEntry:
    constraint: str = AUTO_CONSTRAINT


@dataclasses.dataclass
class ImportEntry:
    title: str = ''
    enabled: bool = False
    path: str = ''
    status: str = ''


@dataclasses.dataclass
class RootsSettings:
    paths: list[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class OverflowSettings:
    ignore_after: int = 0
    kill_after: int = 0


@dataclasses.dataclass
class LimitsSettings:
    max_notifications: int = 10000
    max_notifications_per_min: int = 600
    max_llm_requests: int = 100
    max_llm_requests_per_min: int = 10
    max_requests: int = 10000
    max_requests_per_min: int = 600
    max_notification_len: int = 4096
    max_llm_request_len: int = 100000
    max_llm_answer_len: int = 100000
    max_binary_in_bytes: int = 64 * 1024 * 1024
    max_binary_out_bytes: int = 8 * 1024 * 1024
    overflow: OverflowSettings = dataclasses.field(default_factory=OverflowSettings)


@dataclasses.dataclass
class InhibitorSettings:
    enabled: bool = True
    free_notifications_per_min: int = 300
    free_requests_per_min: int = 60
    free_llm_per_min: int = 5
    step_sec: float = 2.0
    max_pause_sec: int = 30


@dataclasses.dataclass
class LoggingSettings:
    forward: bool = True
    level: str = 'warning'


@dataclasses.dataclass
class SamplingSettings:
    max_tokens_per_answer: int = 4096
    timeout_sec: int = 300


@dataclasses.dataclass
class McpToolsSettings:
    configs: ConfigsSettings = dataclasses.field(default_factory=ConfigsSettings)
    tools: ToolsSettings = dataclasses.field(default_factory=ToolsSettings)
    protocol: ProtocolSettings = dataclasses.field(default_factory=ProtocolSettings)
    stdio: StdioSettings = dataclasses.field(default_factory=StdioSettings)
    http: HttpSettings = dataclasses.field(default_factory=HttpSettings)
    auth: dict[str, AuthEntry] = dataclasses.field(default_factory=dict)
    oauth: OAuthSettings = dataclasses.field(default_factory=OAuthSettings)
    limits: LimitsSettings = dataclasses.field(default_factory=LimitsSettings)
    sampling: SamplingSettings = dataclasses.field(default_factory=SamplingSettings)
    logging: LoggingSettings = dataclasses.field(default_factory=LoggingSettings)
    inhibitor: InhibitorSettings = dataclasses.field(default_factory=InhibitorSettings)
    roots: RootsSettings = dataclasses.field(default_factory=RootsSettings)
    servers: dict[str, ServerEntry] = dataclasses.field(default_factory=dict)
    imports: dict[str, ImportEntry] = dataclasses.field(default_factory=dict)
    inputs: dict[str, InputEntry] = dataclasses.field(default_factory=dict)
    skill_tools: dict[str, SkillToolEntry] = dataclasses.field(default_factory=dict)
    skill_arguments: dict[str, SkillArgumentEntry] = dataclasses.field(default_factory=dict)


#: Судьбы вызова при восстановлении из снимка (арх §7, каскад: ступень 1).
RESTORE_FATES = ('restart', 'abort')
#: Политики подъёма сервера после падения (вопрос В1): не поднимать / поднимать, если транспорт умеет.
LIFT_POLICIES = ('never', 'when_possible')
#: Уровни журнала спеки MCP (RFC 5424).
LOG_LEVELS = ('debug', 'info', 'notice', 'warning', 'error', 'critical', 'alert', 'emergency')
#: Потолки обратной связи (0 — без потолка).
LIMIT_NAMES = ('max_notifications', 'max_notifications_per_min', 'max_llm_requests', 'max_llm_requests_per_min',
               'max_requests', 'max_requests_per_min', 'max_notification_len', 'max_llm_request_len',
               'max_llm_answer_len')


def settings_key(*parts):
    """Устойчивый ключ записи по исходным именам MCP."""
    return '-'.join(part.encode('utf-8').hex() for part in parts)


def _inherit(value, default):
    return default if value == 'default' else int(value)


def server_limits(settings, server):
    entry = settings.servers.get(server)
    timeout, output = settings.tools.timeout_sec, settings.tools.max_output_kib
    if entry is not None:
        timeout = _inherit(entry.timeout_sec, timeout)
        output = _inherit(entry.max_output_kib, output)
    return timeout, output


def tool_limits(settings, server, tool):
    timeout, output = server_limits(settings, server)
    entry = settings.skill_tools.get(settings_key(server, tool))
    if entry is not None:
        timeout = _inherit(entry.timeout_sec, timeout)
        output = _inherit(entry.max_output_kib, output)
    return timeout, output


def _check_limit_overrides(section, entries):
    for name, entry in entries.items():
        for field, minimum in (('timeout_sec', 0), ('max_output_kib', 1)):
            value = getattr(entry, field)
            if value == 'default':
                continue
            if not (len(value) <= 9 and value.isascii() and value.isdecimal() and int(value) >= minimum):
                raise ValueError(f'настройка mcp_tools {section}.{name}.{field} — default или целое ≥ {minimum}, '
                                 f'получено {value!r}')


def check(settings):
    """Физика чисел: потолки ≥ 1, сроки ≥ 0, версии протокола — известные либе; иначе — ошибка загрузки с именем
    ключа."""
    from modules.mcp_tools.lib.mcpwire import versions
    for name, value in (('protocol.request_timeout_sec', settings.protocol.request_timeout_sec),
                        ('tools.max_output_kib', settings.tools.max_output_kib),
                        ('protocol.max_frame_mb', settings.protocol.max_frame_mb),
                        ('protocol.max_pending', settings.protocol.max_pending),
                        ('tools.optional_over', settings.tools.optional_over),
                        ('http.reconnect_sec', settings.http.reconnect_sec),
                        ('sampling.max_tokens_per_answer', settings.sampling.max_tokens_per_answer),
                        ('sampling.timeout_sec', settings.sampling.timeout_sec)):
        if value < 1:
            raise ValueError(f'настройка mcp_tools {name} — не меньше 1, получено {value}')
    for name, value in (('tools.timeout_sec', settings.tools.timeout_sec),
                        ('stdio.kill_grace_sec', settings.stdio.kill_grace_sec),
                        ('stdio.stderr_tail_kb', settings.stdio.stderr_tail_kb),
                        ('http.read_timeout_sec', settings.http.read_timeout_sec),

                        ('limits.max_binary_in_bytes', settings.limits.max_binary_in_bytes),
                        ('limits.max_binary_out_bytes', settings.limits.max_binary_out_bytes),
                        *((f'limits.{name}', getattr(settings.limits, name)) for name in LIMIT_NAMES),
                        ('limits.overflow.ignore_after', settings.limits.overflow.ignore_after),
                        ('limits.overflow.kill_after', settings.limits.overflow.kill_after)):
        if value < 0:
            raise ValueError(f'настройка mcp_tools {name} — не меньше 0, получено {value}')
    versions.preferred(settings.protocol.versions)
    for server, tools in settings.tools.restore.items():
        for tool, fate in tools.items():
            if fate not in RESTORE_FATES:
                raise ValueError(f'настройка mcp_tools tools.restore.{server}.{tool} — одно из {RESTORE_FATES}, '
                                 f'получено {fate!r}')
    inhibitor = settings.inhibitor
    for name in ('free_notifications_per_min', 'free_requests_per_min', 'free_llm_per_min'):
        if getattr(inhibitor, name) < 1:
            raise ValueError(f'настройка mcp_tools inhibitor.{name} — не меньше 1, получено {getattr(inhibitor, name)}')
    if inhibitor.step_sec < 0 or inhibitor.max_pause_sec < 0:
        raise ValueError('настройки mcp_tools inhibitor.step_sec и inhibitor.max_pause_sec — не меньше 0')
    for name, policy in [('configs.lift_default', settings.configs.lift_default)] + [
            (f'servers.{server}.lift', entry.lift) for server, entry in settings.servers.items() if entry.lift]:
        if policy not in LIFT_POLICIES:
            raise ValueError(f'настройка mcp_tools {name} — одно из {LIFT_POLICIES}, получено {policy!r}')
    if settings.logging.level not in LOG_LEVELS:
        raise ValueError(f'настройка mcp_tools logging.level — одно из {LOG_LEVELS}, получено {settings.logging.level!r}')
    if not settings.configs.files:
        raise ValueError('настройка mcp_tools configs.files пуста: нужен хотя бы один файл конфигов')
    _check_limit_overrides('servers', settings.servers)
    _check_limit_overrides('skill_tools', settings.skill_tools)
    return settings
