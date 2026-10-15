# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Классы ошибок и действия политики (арх 080 §3–§4; записка `design_errors.md` §2).

Класса «прочее» не существует: каждая точка перехвата передаёт свой класс, а новая точка — новый класс здесь (080 §3).
"""
import enum


class ErrorKind(enum.StrEnum):
    """Класс ошибки — по точке перехвата, не по типу исключения."""

    EVENT_HANDLER_ERROR = 'event_handler_error'          # обработчик события упал или нарушил протокол ответа
    TOOL_BODY_ERROR = 'tool_body_error'                  # тело тула
    TOOL_LAUNCH_CHECK_ERROR = 'tool_launch_check_error'  # проверка перед запуском тула (код модуля)
    ROOM_CONFIGURE_ERROR = 'room_configure_error'        # функция настройки корневой комнатного тула
    MODULE_INIT_ERROR = 'module_init_error'
    MODULE_UNLOAD_ERROR = 'module_unload_error'          # подготовка к выгрузке и unload
    MODULE_STATE_ERROR = 'module_state_error'            # функции состояния модуля и его тулов
    PUBLIC_FUNCTION_ERROR = 'public_function_error'      # публичная функция, зарегистрированная с перехватом
    ACT_ERROR = 'act_error'                              # поломка кода тела или обёртки акта модуля
    EFFECTOR_ERROR = 'effector_error'
    BACKGROUND_TASK_ERROR = 'background_task_error'      # задача модуля без своего разбора исхода
    EVENT_RECURSION = 'event_recursion'                  # детектор каскада событий (050 §5)
    INTERNAL_KERNEL_ERROR = 'internal_kernel_error'      # упало само ядро — виновник `kernel`, критический всегда


class ErrorAction(enum.StrEnum):
    """Действие политики (080 §4): `return_error` в точках, где вызывающий и так получает исключение, — как `log`
    (вердикт 3 открытия 1.16)."""

    LOG = 'log'
    SHUTDOWN = 'shutdown'
    RETURN_ERROR = 'return_error'


#: Код выхода аварийной остановки по политике (070 §6 п.3; вердикт 7 открытия 1.16): не пересекается с 0 (штатный
#: конец Run), 1 (корневую не поднять), 2 (запуск не состоялся) и 128+сигнал.
EXIT_CODE_ERROR_POLICY = 92
