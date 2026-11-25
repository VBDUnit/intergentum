# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля навыков (ТЗ 2.7 §1.9) — валидирует ядро (`kernel_get_module_settings_atomic(schema)`);
допустимые значения выбора — здесь же, их проверяет `init`."""
import dataclasses

DEFECTIVE_DROP = 'drop'
DEFECTIVE_MARK = 'mark'
DEFECTIVE_FOOTNOTE = 'footnote'
DEFECTIVE_MODES = (DEFECTIVE_DROP, DEFECTIVE_MARK, DEFECTIVE_FOOTNOTE)


@dataclasses.dataclass
class AnnounceSettings:
    defective_mode: str = DEFECTIVE_FOOTNOTE


@dataclasses.dataclass
class GrantSettings:
    skill_folder_auto: bool = True
    reapply_dynamic: bool = True
    folder_tool: str = 'read_file'
    folder_argument: str = 'path'
    restricted_shelves: list[str] = dataclasses.field(default_factory=lambda: ['hardware_inspector=hardware'])
    forbidden: list[str] = dataclasses.field(default_factory=lambda: [
        'set_role', 'assign_role', 'assign_role_interroom', 'remove_role', 'revoke_role', 'revoke_role_interroom',
        'list_all_tools', 'load_skill_for', 'load_skill_for_interroom', 'create_agent', 'create_agent_extended',
        'create_agent_room'])


@dataclasses.dataclass
class AuthoringSettings:
    """Советы `check_skill` по размеру (навык `agent-skills` §3–§4): анонс, тело — советом и пределом."""
    description_advice_min: int = 200
    description_advice_max: int = 400
    body_advice_lines: int = 200
    body_max_lines: int = 500


@dataclasses.dataclass
class InterroomSettings:
    """Дальняя ветка `load_skill_for_interroom`: сколько ждать ответов миров дерева."""
    reply_timeout_sec: int = 30


@dataclasses.dataclass
class PaletteSettings:
    """Палитра «Скиллы»: бросок на ноду GUI рождает агента этой роли и учит его навыку (решение владельца 29.10)."""
    new_agent_role: str = 'concierge'


@dataclasses.dataclass
class SkillsSettings:
    announce: AnnounceSettings = dataclasses.field(default_factory=AnnounceSettings)
    grant: GrantSettings = dataclasses.field(default_factory=GrantSettings)
    authoring: AuthoringSettings = dataclasses.field(default_factory=AuthoringSettings)
    interroom: InterroomSettings = dataclasses.field(default_factory=InterroomSettings)
    palette: PaletteSettings = dataclasses.field(default_factory=PaletteSettings)
