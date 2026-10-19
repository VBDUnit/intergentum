# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`tool_room` — комнатный тул с корнем-тулом (арх §7, ТЗ 2.6 §2.11): тела нет, ядро создаёт комнату с корневой из
следующего вызова и вешает ждуна; все три режима изоляции разрешены (вердикт 9) — отказ даёт среда, не модуль."""
from kernel.tools import RoomToolRootCreateParameters
from modules.basic_tools.lib.common import argument

ISOLATION_ARGUMENT = 'isolation'

TOOL_ROOM = dict(
    name='tool_room',
    description={'ru': 'Запустить следующий вызов тула в отдельной комнате: локальной, в отдельном процессе или в '
                       'контейнере; ответ комнаты — ответ корневого тула.',
                 'en': 'Run the next tool call in a separate room: local, in a separate process or in a container; the '
                       'answer of the room is the answer of the root tool.'},
    arguments=(argument(ISOLATION_ARGUMENT, 'local | process | container (по умолчанию local)',
                        'local | process | container (default local)', optional=True),),
    root=RoomToolRootCreateParameters(isolation_argument=ISOLATION_ARGUMENT, allow_local=True, allow_process=True,
                                      allow_container=True),
    required=True, default_timeout=0)
