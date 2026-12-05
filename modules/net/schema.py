# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля сетевых протоколов (арх §13) — валидирует ядро (`kernel_get_module_settings_atomic(schema)`).
Умолчания совпадают с `#@ default` в `settings.toml`."""
import dataclasses

#: Шифры TLS 1.2 в порядке Chrome (TLS 1.3 OpenSSL выбирает сам): клиент HTTP говорит, как браузер, — сайты с защитой
#: от роботов реже режут (решения владельца 09.11). Пусто в настройке — порядок OpenSSL.
CHROME_CIPHERS = ':'.join((
    'ECDHE-ECDSA-AES128-GCM-SHA256', 'ECDHE-RSA-AES128-GCM-SHA256', 'ECDHE-ECDSA-AES256-GCM-SHA384',
    'ECDHE-RSA-AES256-GCM-SHA384', 'ECDHE-ECDSA-CHACHA20-POLY1305', 'ECDHE-RSA-CHACHA20-POLY1305',
    'ECDHE-RSA-AES128-SHA', 'ECDHE-RSA-AES256-SHA', 'AES128-GCM-SHA256', 'AES256-GCM-SHA384', 'AES128-SHA',
    'AES256-SHA'))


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
class ClientSettings:
    request_timeout_sec: int = 120
    connect_timeout_sec: int = 30
    proxy: str = ''
    pool_max_idle_per_host: int = 8
    pool_idle_sec: int = 50
    stale_retries: int = 1
    tls_ciphers: str = CHROME_CIPHERS
    tls_alpn: list[str] = dataclasses.field(default_factory=lambda: ['http/1.1'])
    wire: str = 'stdlib'


@dataclasses.dataclass
class LimitsSettings:
    curl_buffer_mb: int = 8
    max_body_mb: int = 64
    max_request_line_kb: int = 8
    max_header_kb: int = 64
    max_ws_message_mb: int = 16


@dataclasses.dataclass
class NetSettings:
    server: ServerSettings = dataclasses.field(default_factory=ServerSettings)
    client: ClientSettings = dataclasses.field(default_factory=ClientSettings)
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
                'max_header': int(limits.max_header_kb) * 1024,
                'max_ws_message': int(limits.max_ws_message_mb) * 1024 * 1024}

    def client_numbers(self):
        """Числа клиента для тел актов: сроки, пул, повторы, потолки (прокси — отдельно, это строка выбора)."""
        client, limits = self.client, self.limits
        return {'timeout': float(client.request_timeout_sec), 'connect_timeout': float(client.connect_timeout_sec),
                'pool_max_idle': int(client.pool_max_idle_per_host), 'pool_idle': float(client.pool_idle_sec),
                'stale_retries': int(client.stale_retries), 'max_body': int(limits.max_body_mb) * 1024 * 1024,
                'max_line': int(limits.max_request_line_kb) * 1024, 'max_header': int(limits.max_header_kb) * 1024,
                'max_ws_message': int(limits.max_ws_message_mb) * 1024 * 1024,
                'tls_ciphers': str(client.tls_ciphers), 'tls_alpn': tuple(str(item) for item in client.tls_alpn),
                'wire': str(client.wire)}


def check(settings):
    """Физика чисел: потолки ≥ 1, сроки ≥ 0; иначе — ошибка загрузки с именем ключа."""
    server, client, limits = settings.server, settings.client, settings.limits
    for name, value in (('server.max_connections', server.max_connections),
                        ('client.request_timeout_sec', client.request_timeout_sec),
                        ('client.connect_timeout_sec', client.connect_timeout_sec),
                        ('client.pool_idle_sec', client.pool_idle_sec),
                        ('server.max_connections_per_listener', server.max_connections_per_listener),
                        ('server.handshake_timeout_sec', server.handshake_timeout_sec),
                        ('limits.max_body_mb', limits.max_body_mb),
                        ('limits.curl_buffer_mb', limits.curl_buffer_mb),
                        ('limits.max_request_line_kb', limits.max_request_line_kb),
                        ('limits.max_header_kb', limits.max_header_kb),
                        ('limits.max_ws_message_mb', limits.max_ws_message_mb)):
        if value < 1:
            raise ValueError(f'настройка net {name} — не меньше 1, получено {value}')
    for name, value in (('server.idle_timeout_sec', server.idle_timeout_sec),
                        ('server.inbound_idle_timeout_sec', server.inbound_idle_timeout_sec),
                        ('server.outbound_idle_timeout_sec', server.outbound_idle_timeout_sec),
                        ('client.pool_max_idle_per_host', client.pool_max_idle_per_host),
                        ('client.stale_retries', client.stale_retries)):
        if value < 0:
            raise ValueError(f'настройка net {name} — не меньше 0, получено {value}')
    for item in client.tls_alpn:
        if not item or len(item.encode('ascii', 'replace')) > 255:
            raise ValueError(f'настройка net client.tls_alpn — имена протоколов длиной 1–255, получено {item!r}')
    return settings
