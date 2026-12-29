# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее для конвейера: ключи меты (реестр 120) и чтение меты снимка сообщения."""
SCANNED_KEY = 'recognizer.scanned'
IMPORT_KEY = 'import'
#: Метка потока «отсюда ушло наружу» сообщению вызова — из `auto_export_mark` тула (концепт 044, реестр 120).
EXPORT_KEY = 'export'
AUTO_EXPORT_MARK_KEY = 'auto_export_mark'
ANSWER_KEY = 'answer'
TYPE_KEY = 'type'
TYPE_TOOL = 'tool'
TYPE_SYSTEM = 'system'
#: Документы, а не волеизъявление (решение 03.11, ТЗ контракта вызова §2.1): право на тул и проза роли не
#: сканируются, даже если автор — сама активность (до «вызова по имени без молчания» их глушила клетка «И»).
DECLARATION_TYPES = frozenset((TYPE_TOOL, TYPE_SYSTEM))
EXTENDED_KEY = 'extended_tool'
ONLY_DIRECT_KEY = 'only_direct_resolution'
TOKEN_RECEIVING_KEY = 'inference.token_receiving'
#: Скрыть сообщение от трансляции в LLM (реестр мета-ключей 120: писатель — любой, читатель — инференс).
HIDDEN_KEY = 'inference.hidden'
WHO_CAN_LAUNCH_KEY = 'who_can_launch_tools'
FIELD_KEY = 'inference.field'
CALL_ID_KEY = 'inference.call_id'
AUTHOR_OVERRIDE_KEY = 'inference.author_override'
COMPRESS_DISABLE_KEY = 'compress.disable'
FORWARD_GROUP_KEY = 'forward_group'
TOOL_KEY = 'recognizer.tool'
CALL_INDEX_KEY = 'recognizer.call_index'
ANSWER_CALL_ID_KEY = 'recognizer.call_id'
PRIVATE_CONSTRAINTS = 'recognizer.private_constraints'
ARGS_KEY = 'recognizer.args'
FINGERPRINT_KEY = 'recognizer.call_fingerprint'
REFUSED_KEY = 'recognizer.refused'
REMARK_DEBT_KEY = 'recognizer.remark_debt'
#: Ошибок записи вызова подряд у агента (полулокальный ключ активности; ТЗ контракта вызова §2.2): дошёл до
#: `[remarks].sample_after` — к отказу и замечанию прикладывается образец печати ядра; исполненный вызов — ноль.
ERROR_STREAK_KEY = 'recognizer.error_streak'
#: Подпись отправителя для инференса (глобальный ключ сообщения; ТЗ контракта вызова §2.5, §3.1): реплики
#: распознавателя — без автора, подпись — «разбор вызовов».
FROM_KEY = 'inference.from'
MALFORMED_KEY = 'recognizer.malformed_suspect'
#: Прерывание тула чужим сообщением под слотом (канон v26.100): мета тула и метка сообщения-сигнала в его ленте.
INTERRUPT_ON_NEWER_KEY = 'interrupt_on_newer_message'
INTERRUPT_KEY = 'recognizer.interrupt'
INTERRUPT_COMMAND = '/interrupt'
AUTHOR_OVERRIDE_USER = 'user'


def mark_scanned(message):
    """Распознавание одноразово (арх §4 гейт 0): отсканированное сообщение помечается всегда."""
    from kernel.entities.meta import AREA_SEMILOCAL
    message.meta.set(AREA_SEMILOCAL, SCANNED_KEY, True)


def snapshot_meta(message):
    """Мета снимка сообщения (`MessageSnapshot.meta` — пары `(MetaKey, значение)`) → «имя → значение»."""
    return {key.name: value for key, value in message.meta}
