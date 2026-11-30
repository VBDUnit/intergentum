# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки железного модуля."""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class CollectSettings:
    display_count: bool = True
    display_resolution: bool = True
    display_refresh_hz: bool = True
    display_model: bool = True
    display_surround: bool = True
    display_hdr_active: bool = False
    display_bits_per_channel: bool = False
    display_color_encoding: bool = False
    display_quantization_range: bool = False
    cpu_model: bool = True
    cpu_frequency: bool = True
    cpu_physical_cores: bool = True
    gpu_count: bool = True
    gpu_model: bool = True
    gpu_dedicated_bytes: bool = True
    board_model: bool = True
    storage_model: bool = True
    storage_capacity_bytes: bool = True
    system_volume_total_bytes: bool = True
    system_volume_available_bytes: bool = True
    ram_total_bytes: bool = True
    ram_type: bool = True
    os_name: bool = True
    os_version: bool = True
    os_build: bool = True
    cpu_vendor: bool = True
    cpu_logical_count: bool = True
    gpu_vendor: bool = True
    gpu_board_vendor: bool = True
    gpu_vendor_id: bool = False
    gpu_device_id: bool = False
    gpu_unified_memory: bool = False
    storage_kind: bool = False
    ram_available_bytes: bool = False
    os_architecture: bool = True
    os_distribution: bool = False
    os_distribution_version: bool = False
    environment_vm: bool = False
    environment_container: bool = False
    environment_wsl: bool = False


@dataclass(frozen=True)
class CollectorSettings:
    request_timeout_sec: int = 10


@dataclass(frozen=True)
class HardwareSettings:
    collect: CollectSettings = field(default_factory=CollectSettings)
    collector: CollectorSettings = field(default_factory=CollectorSettings)
