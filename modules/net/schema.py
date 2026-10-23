# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля сетевых протоколов (арх §13) — валидирует ядро (`kernel_get_module_settings_atomic(schema)`).
Умолчания совпадают с `#@ default` в `settings.toml`."""
import dataclasses


@dataclasses.dataclass
class ServerSettings:
    default_bind: str = '127.0.0.1'
    max_connections: int = 256
    max_connections_per_listener: int = 64
    idle_timeout_sec: int = 120
    inbound_idle_timeout_sec: int = 120
    outbound_idle_timeout_sec: int = 120
    handshake_timeout_sec: int = 15


@dataclasses.dataclass
class LimitsSettings:
    max_body_mb: int = 64
    max_request_line_kb: int = 8
    max_header_kb: int = 64


@dataclasses.dataclass
class NetSettings:
    server: ServerSettings = dataclasses.field(default_factory=ServerSettings)
    limits: LimitsSettings = dataclasses.field(default_factory=LimitsSettings)

    def server_numbers(self):
        """Числа сервера для тел актов (тело настроек не читает — навык `acts` §8): словарь значений границы."""
        server, limits = self.server, self.limits
        return {'max_connections': int(server.max_connections),
                'max_connections_per_listener': int(server.max_connections_per_listener),
                'idle_timeout': float(server.idle_timeout_sec),
                'inbound_idle_timeout': float(server.inbound_idle_timeout_sec),
                'outbound_idle_timeout': float(server.outbound_idle_timeout_sec),
                'handshake_timeout': float(server.handshake_timeout_sec),
                'max_request_line': int(limits.max_request_line_kb) * 1024,
                'max_header': int(limits.max_header_kb) * 1024}


def check(settings):
    """Физика чисел: потолки ≥ 1, сроки ≥ 0; иначе — ошибка загрузки с именем ключа."""
    server, limits = settings.server, settings.limits
    for name, value in (('server.max_connections', server.max_connections),
                        ('server.max_connections_per_listener', server.max_connections_per_listener),
                        ('server.handshake_timeout_sec', server.handshake_timeout_sec),
                        ('limits.max_body_mb', limits.max_body_mb),
                        ('limits.max_request_line_kb', limits.max_request_line_kb),
                        ('limits.max_header_kb', limits.max_header_kb)):
        if value < 1:
            raise ValueError(f'настройка net {name} — не меньше 1, получено {value}')
    for name, value in (('server.idle_timeout_sec', server.idle_timeout_sec),
                        ('server.inbound_idle_timeout_sec', server.inbound_idle_timeout_sec),
                        ('server.outbound_idle_timeout_sec', server.outbound_idle_timeout_sec)):
        if value < 0:
            raise ValueError(f'настройка net {name} — не меньше 0, получено {value}')
    return settings
