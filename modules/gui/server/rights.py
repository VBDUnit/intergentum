# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Права GUI-активности (ответы архитектора на В2, 23.10; концепт 110 §4: инструментальная активность вправе писать
себе права сама — у неё исполняется доверенный код модуля).

При первом старте `launch_gui` печатает в свою ленту сообщения-права (мета `type=tool`, формат — приложение
распознавателя): на свои тулы (`[rights].tools`) и готовые права модулей из их `.gui/rights/` (только на тулы самого
модуля — проверено при скане). Тул не зарегистрирован — права на него нет (механики нет — нет и кнопки).

Свои права — «можно всё» по каждому аргументу тула (`const.true`): ограничивать человека в его же интерфейсе нечем;
что можно вообще, решают запреты по родословной (запрет где угодно сильнее права) и выбор тула (обычный — только своя
комната). Автор права — не сама GUI-активность (иначе шапка `tool:` была бы её вызовом): тот, кто её поднял."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.tools import ToolNotFoundError

from modules.gui import state

TYPE_KEY = 'type'
TYPE_TOOL = 'tool'
TABOOS = ('untrusted', 'confidential', 'external')


def own_right_text(info):
    """Право «можно всё» на тул: шапка, соблюдённые табу, `const.true` у каждого аргумента схемы. Строгий YAML ядра —
    короткий шаблон из имён тула и аргументов (имена — snake_case по гейту ядра, экранировать нечего); печатной двери
    строгого YAML у ядра пока нет (просьба головной 23.10)."""
    lines = [f'tool: {info.name}', 'taboo_kept:'] + [f'  - {taboo}' for taboo in TABOOS]
    if info.arguments:
        lines.append('arguments:')
        for argument in info.arguments:
            lines += [f'  {argument.name}:', '    constraint: |', '      assert: const.true']
    return '\n'.join(lines) + '\n'


def _message(text, author):
    message = Message((TextChunk(text),), author=author)
    message.meta.set(AREA_GLOBAL, TYPE_KEY, TYPE_TOOL)
    # CANON-QUESTION: сильные или слабые права GUI печатает себе (В-П1 письма канонической сессии 23.10: сильные дают
    # человеку больше, чем умеет поднявший GUI агент; слабые у корня главной комнаты не работают). До вердикта — сильные.
    return message


def giver(ctx, activity):
    """Автор прав — тот, кто поднял GUI (эмиттер): автор права — не сама получательница (приложение распознавателя
    §1). GUI без эмиттера (её поднял старт системы) — автором ляжет она сама: ядро подставляет автора по кадру тула."""
    # CANON-QUESTION: кто автор прав, которые инструментальная активность пишет себе сама (концепт 110 §4), когда
    # эмиттера нет: приложение распознавателя запрещает автора-получателя, служебного автора для этого у ядра нет.
    return ctx.kernel_get_activity_info_atomic(activity.id).emitter_id


def grant(ctx, activity):
    """Напечатать права в свою ленту → сколько прав легло."""
    author = giver(ctx, activity)
    count = 0
    for name in state.SETTINGS.rights.tools:
        try:
            info = ctx.kernel_get_tool_info_atomic(name)
        except ToolNotFoundError:
            continue                                             # механики нет — права нет
        activity.add_message_atomic(_message(own_right_text(info), author))
        count += 1
    contributions = state.CONTRIBUTIONS
    for module, tool, text in (contributions.rights if contributions is not None else ()):
        activity.add_message_atomic(_message(text, author))
        count += 1
    return count
