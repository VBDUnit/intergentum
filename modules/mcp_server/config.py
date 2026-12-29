# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки и аргументы сервера."""

from dataclasses import dataclass, field
from ipaddress import ip_address

from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC

from modules.mcp_server import state

NAME = 'launch_mcp_server'


@dataclass
class Protocol:
    name: str
    version: str


@dataclass
class Network:
    bind: str
    tls_cert: str
    tls_key: str
    token: str = ''


@dataclass
class Limits:
    max_request_bytes: int
    max_response_bytes: int
    init_tools_cap: int
    max_sessions: int
    max_pending: int
    request_body_timeout: int

    def __post_init__(self):
        if min(self.max_request_bytes, self.max_response_bytes, self.init_tools_cap,
               self.max_sessions, self.max_pending, self.request_body_timeout) < 1:
            raise ValueError('MCP server limits must be positive')


@dataclass
class Settings:
    protocol: Protocol
    server: Network
    limits: Limits


def has_door(module, name, kind, parameters):
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(module):
        return False
    return any(info.name == name and info.function_class == kind and info.signature == parameters
               for info in ctx.kernel_get_module_public_functions_atomic(module))


def main_root():
    ctx = state.CTX
    room_id = ctx.kernel_get_main_room_atomic()
    room = ctx.kernel_find_activity_atomic(room_id) if room_id is not None else None
    return room.root_id if room is not None else None


def yaml_value(text, kind, label):
    # Строгий профиль ядра принимает flow внутри документа, но не пустую коллекцию в корне.
    if (kind, text.strip()) in ((list, '[]'), (dict, '{}')):
        return kind()
    documents = state.CTX.kernel_parse_strict_yaml_non_atomic(text)
    if len(documents) != 1 or not isinstance(documents[0], kind):
        raise ValueError(f'{label}: expected one YAML {kind.__name__}')
    return documents[0]


@dataclass
class Export:
    names: tuple
    prompts: dict = field(default_factory=dict)
    resources: dict = field(default_factory=dict)


async def configure_export(activity_id, tools, prompts, resources, restored):
    ctx = state.CTX
    rights = yaml_value(tools, list, 'tools')
    names = tuple(dict.fromkeys(item['tool'] for item in rights
                               if isinstance(item, dict) and isinstance(item.get('tool'), str)))
    if len(names) > state.SETTINGS.limits.init_tools_cap:
        raise ValueError('Tool export exceeds the configured limit')
    if not has_door('recognizer', 'recognizer_list_allowed_tools', FUNCTION_ATOMIC, '(activity_id)'):
        raise ValueError('The tool recognizer is unavailable')
    if not ctx.kernel_module_exists_atomic('forwarding'):
        raise ValueError('The result forwarding module is unavailable')
    prompt_map = yaml_value(prompts, dict, 'prompts') if prompts is not None else {}
    resource_map = yaml_value(resources, dict, 'resources') if resources is not None else {}
    if not all(isinstance(name, str) and isinstance(value, str) for name, value in prompt_map.items()):
        raise ValueError('prompts: expected a map from name to text')
    if not all(isinstance(uri, str) and (isinstance(value, str) or
               (isinstance(value, dict) and set(value) == {'path'} and isinstance(value['path'], str)))
               for uri, value in resource_map.items()):
        raise ValueError('resources: expected a map from URI to text or {path: file}')
    if not restored:
        if not has_door('roles', 'roles_build_rights', FUNCTION_ASYNC, '(rights, strong=True)'):
            raise ValueError('The tool rights builder is unavailable')
        messages = await ctx.kernel_call_module_function_async(
            'roles', 'roles_build_rights', rights, strong=activity_id == main_root())
        ctx.kernel_add_multi_messages_atomic(tuple((activity_id, message) for message in messages))
    return Export(names, prompt_map, resource_map)


async def configure_network(bind, port):
    network = state.SETTINGS.server
    address = ip_address(bind or network.bind)
    if port is None or not port.isascii() or not port.isdecimal() or not 1 <= int(port) <= 65535:
        raise ValueError('port must be an integer from 1 to 65535')
    found, token = await state.CTX.kernel_get_settings_secret_async(('server', 'token'))
    token = token if found else ''
    if bool(network.tls_cert) != bool(network.tls_key):
        raise ValueError('HTTPS requires both a certificate and its private key')
    if not address.is_loopback and not (network.tls_cert and token):
        raise ValueError('Listening outside loopback requires HTTPS and a bearer token')
    return str(address), int(port), network.tls_cert or None, network.tls_key or None, token
