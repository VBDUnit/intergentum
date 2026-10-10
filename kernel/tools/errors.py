# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки менеджера тулов — диагностируемые, с именем тула и причиной (концепт 044; арх 044)."""


class ToolError(Exception):
    """База ошибок менеджера тулов."""


class ToolRegistrationError(ToolError, ValueError):
    """Гейт регистрации или изменения отверг запрос: имя, алиасы, тело, аргументы, описания, коллизии, владелец."""


class ToolNotFoundError(ToolError, LookupError):
    """Тула с таким именем нет для вызывающего: не зарегистрирован, удалён, скрыт чужой или удаляется."""


class ToolDeletingError(ToolNotFoundError):
    """Тул в процессе асинхронного удаления: новые вызовы отклонены, строки имени и алиасов заняты."""


class ToolDisabledError(ToolError, RuntimeError):
    """Тул выключен (`kernel_set_tool_enabled_atomic`): зарегистрирован и виден, но невызываем."""


class ToolInUseError(ToolError, RuntimeError):
    """Атомарное удаление при живых инструментальных активностях тула — их идентификаторы в `activity_ids`."""

    def __init__(self, name, activity_ids):
        self.name = name
        self.activity_ids = tuple(activity_ids)
        super().__init__(f'тул «{name}» используется: живые инструментальные активности '
                         f'{[item.value for item in self.activity_ids]} — дождись их или зови kernel_delete_tool_async')


class ToolArgumentsError(ToolError, ValueError):
    """Аргументы вызова не по схеме регистрации: неизвестное имя, нет обязательного, не тот вид."""


class NotInToolBodyError(ToolError, RuntimeError):
    """`kernel_get_current_activity_atomic()` вне тела тула: в контексте действия нет кадра «тело тула»."""


class ExecutionAliveError(ToolError, RuntimeError):
    """Воскрешение из снимка (1.15в): у активности с этим идентификатором уже есть живая, не завершающаяся запись
    исполнения — по построению не наступает (предочистка отменяет тела), отдельный класс — чтобы редкий случай был
    виден сразу по имени (вердикт архитектора к отчёту 1.15в, вопрос 4)."""


class RestoredBodyError(ToolError, RuntimeError):
    """Тело, которое ядро подставило при воскрешении из снимка (1.15в; записка §8.4), штатно завершает активность
    исходом «ошибка»: текст — замечание в ленту и `error_text` события «завершила исполнение»; обвязка не считает
    это падением тела модуля (оповещения `tools.body_error` нет)."""
