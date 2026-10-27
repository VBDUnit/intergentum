# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Нормализованная модель конфига сервера (арх «Слой адаптеров конфигов»): единственное, что видит остальной модуль.

Менеджер серверов о форматах не знает: адаптер переводит запись чужого файла в `ServerConfig`, неизвестные поля
сохраняет в `extra` (модуль доложит `mcp_tools.config_unknown_fields`, ничего не теряется молча).
"""
import dataclasses

STDIO = 'stdio'
STREAMABLE_HTTP = 'streamable_http'
SSE = 'sse'
TRANSPORTS = (STDIO, STREAMABLE_HTTP, SSE)


class ConfigError(ValueError):
    """Конфиг не читается или запись сервера битая: `source` — файл, `server` — имя записи (или `None`)."""

    def __init__(self, reason, source=None, server=None):
        self.reason = reason
        self.source = source
        self.server = server
        where = ' / '.join(part for part in (source, server) if part)
        super().__init__(f'{where}: {reason}' if where else reason)


@dataclasses.dataclass(frozen=True)
class ServerConfig:
    """Сервер MCP из конфига. `transport` — один из `TRANSPORTS`; для stdio — `command`, `args`, `env`, `cwd`; для
    сетевых — `url`, `headers`. `disabled` — запись выключена в своём клиенте. `required` — пометка обязательности
    всех тулов сервера (`None` — не сказано), `required_tools` — пометки по тулам. `extra` — поля, которых модель не
    знает, как были (кортеж пар); `unknown` — имена из них, незнакомые ни одному клиенту (о них — доклад); `source` —
    откуда запись; `inputs` — объявленные файлом входы VS Code (пары «id → описание») для подстановки `${input:id}`
    (`configs.variables`)."""

    name: str
    transport: str
    command: str = ''
    args: tuple = ()
    env: tuple = ()
    cwd: str = ''
    url: str = ''
    headers: tuple = ()
    disabled: bool = False
    required: object = None
    required_tools: tuple = ()
    extra: tuple = ()
    unknown: tuple = ()
    source: str = ''
    inputs: tuple = ()

    def env_dict(self):
        return dict(self.env)

    def headers_dict(self):
        return dict(self.headers)

    def same_launch(self, other):
        """Тот же ли способ подключения (пересинхронизация конфига: сменился способ — сервер переподнять)."""
        keys = ('transport', 'command', 'args', 'env', 'cwd', 'url', 'headers')
        return all(getattr(self, key) == getattr(other, key) for key in keys)
