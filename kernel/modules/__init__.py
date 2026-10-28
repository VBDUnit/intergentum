# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Менеджер модулей и контекст модуля (концепт 060; арх 060; ТЗ 1.13)."""
from kernel.modules.context import CONTEXT_SHAPED_DOORS, JOURNAL_KINDS, KERNEL_ONLY_DOORS, ModuleContext
from kernel.modules.errors import (ModuleContextDeadError, ModuleContextTransferError, ModuleError, ModuleLoadError,
                                   RemoteControlDeadError, RemoteControlShapeError, RemoteControlTransferError,
                                   ProtectedSettingsError, ProtectedSettingsFileError, ProtectedSettingsLimitError,
                                   ProtectedSettingsCorruptedError, ProtectedSettingsKeyError,
                                   ProtectedSettingsUnavailableError,
                                   ModuleNotLoadedError, ModuleSettingsError, ModuleUnloadingError,
                                   ModulesAlreadyLoadedError, PublicFunctionClassError, PublicFunctionNotFoundError,
                                   PublicFunctionRegistrationError, SettingsChangedError, SettingsSecretTextError, SettingsValueError,
                                   SettingsTextError)
from kernel.modules.manager import KernelModuleManager
from kernel.modules.model import (ALL_MODULES_LOADED, FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_CLASSES,
                                  FUNCTION_NON_ATOMIC, LIFECYCLE_EVENTS, MODULE_LOADED, MODULE_LOADING,
                                  MODULE_SETTINGS_CHANGED, MODULE_UNLOADED, MODULE_UNLOADING, OPTIONAL_FUNCTIONS, PREPARE_UNLOAD, PROTOCOL_FUNCTIONS,
                                  STATE_DISABLED,
                                  STATE_DISCOVERED, STATE_FAILED, STATE_LOADED, STATE_LOADING, STATE_UNLOADED, STATE_UNLOADING,
                                  STATES, SYSTEM_SHUTTING_DOWN, LoadReport, ModuleEventPayload, ModuleInfo,
                                  ModuleManifest, ModuleSettingsChangedPayload, ModulesPayload, ModulesTable,
                                  ModuleTableEntry,
                                  PublicFunctionInfo, SettingsStamp, SettingsWriteOutcome)
from kernel.modules.protocol import ModuleContextProtocol
from kernel.modules.settings_model import (STORAGE_CHANGES as SETTINGS_STORAGE_CHANGES,
                                           STORAGE_FULL_COPY as SETTINGS_STORAGE_FULL_COPY, Settings, SettingsNode,
                                           SettingsSection)
from kernel.modules.remote import RemoteControl, remote_control

__all__ = (
    'KernelModuleManager', 'ModuleContext', 'ModuleContextProtocol', 'KERNEL_ONLY_DOORS', 'CONTEXT_SHAPED_DOORS',
    'remote_control', 'RemoteControl', 'RemoteControlShapeError', 'RemoteControlDeadError', 'RemoteControlTransferError',
    'ProtectedSettingsError', 'ProtectedSettingsFileError', 'ProtectedSettingsLimitError',
    'ProtectedSettingsCorruptedError', 'ProtectedSettingsKeyError', 'ProtectedSettingsUnavailableError',
    'JOURNAL_KINDS', 'ModuleError', 'ModuleLoadError', 'ModulesAlreadyLoadedError', 'ModuleNotLoadedError',
    'ModuleUnloadingError', 'PublicFunctionNotFoundError', 'PublicFunctionClassError',
    'PublicFunctionRegistrationError', 'ModuleContextDeadError', 'ModuleContextTransferError', 'ModuleSettingsError',
    'SettingsTextError', 'SettingsSecretTextError', 'SettingsChangedError', 'SettingsValueError', 'SettingsStamp', 'SettingsWriteOutcome',
    'Settings', 'SettingsNode', 'SettingsSection', 'SETTINGS_STORAGE_CHANGES', 'SETTINGS_STORAGE_FULL_COPY',
    'FUNCTION_ATOMIC', 'FUNCTION_NON_ATOMIC', 'FUNCTION_ASYNC', 'FUNCTION_CLASSES', 'PROTOCOL_FUNCTIONS',
    'OPTIONAL_FUNCTIONS', 'PREPARE_UNLOAD',
    'STATE_DISCOVERED', 'STATE_DISABLED', 'STATE_LOADING', 'STATE_FAILED', 'STATE_LOADED', 'STATE_UNLOADING', 'STATE_UNLOADED',
    'STATES', 'MODULE_LOADING', 'MODULE_LOADED', 'MODULE_UNLOADING', 'MODULE_UNLOADED', 'ALL_MODULES_LOADED',
    'SYSTEM_SHUTTING_DOWN', 'LIFECYCLE_EVENTS', 'MODULE_SETTINGS_CHANGED', 'ModuleSettingsChangedPayload',
    'ModuleEventPayload', 'ModulesPayload', 'ModuleManifest',
    'ModulesTable', 'ModuleTableEntry', 'ModuleInfo', 'PublicFunctionInfo', 'LoadReport',
)
