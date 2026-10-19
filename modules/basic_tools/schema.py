# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля базовых тулов (арх §13) — валидирует ядро (`kernel_get_module_settings_atomic(schema)`).
Элемент списка защищённых ключей — имя ключа либо таблица `{ key, only_if_empty }`, поэтому список типизирован как
«любое» и нормализуется модулем (`normalize_protected`)."""
import dataclasses
import typing


@dataclasses.dataclass
class SendMessageSettings:
    require_content_check: bool = False


@dataclasses.dataclass
class WaitSettings:
    progress_interval_sec: int = 10
    restore_grace_sec: int = 5


@dataclasses.dataclass
class WaveSettings:
    ack_timeout_sec: int = 30
    max_payload_mb: int = 8


@dataclasses.dataclass
class ProtectedSettings:
    meta_keys: list[typing.Any] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class SearchSettings:
    max_results: int = 32
    max_query_length: int = 199
    context_chars: int = 92


@dataclasses.dataclass
class BasicToolsSettings:
    send_message: SendMessageSettings = dataclasses.field(default_factory=SendMessageSettings)
    wait: WaitSettings = dataclasses.field(default_factory=WaitSettings)
    wave: WaveSettings = dataclasses.field(default_factory=WaveSettings)
    protected: ProtectedSettings = dataclasses.field(default_factory=ProtectedSettings)
    search: SearchSettings = dataclasses.field(default_factory=SearchSettings)


def normalize_protected(items):
    """Список защищённых ключей → кортеж пар `(ключ, only_if_empty)`; элемент не по форме — `ValueError`."""
    out = []
    for item in items:
        if isinstance(item, str) and item:
            out.append((item, False))
        elif isinstance(item, dict) and isinstance(item.get('key'), str) and item['key'] \
                and set(item) <= {'key', 'only_if_empty'} and isinstance(item.get('only_if_empty', False), bool):
            out.append((item['key'], bool(item.get('only_if_empty', False))))
        else:
            raise ValueError(f'[protected].meta_keys: элемент — имя ключа или {{ key, only_if_empty }}, получено {item!r}')
    return tuple(out)
