# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Окно настроек ядра и модулей (арх gui, «Настройки»; ТЗ gui §13; `protocol.md` §5).

Сделано сейчас:
- **`settings_list`** (функция): файлы настроек — ядро и загруженные модули; `read` / `write` — есть ли у GUI-активности
  право на тулы `read_settings` / `write_settings` (`recognizer_is_tool_allowed`; нет распознавателя или тула — нет);
  `pending` — ждёт ли файл перезапуска: без чтения не известно (`None`); `icon` / `icon_type` — иконка настроек модуля
  из его `.gui/settings_icon.svg|png` (нет — `None`: окно рисует обычную шестерёнку; иконку окно показывает картинкой
  как есть, не перекрашивая — золото остаётся золотом).
- **Маска секретов** — `mask_for_browser` / `unmask_from_browser` поверх либы `lib/markup` (канон
  `appendix_gui_settings_markup.md` §7): в браузер секреты уходят маской `•••`, при записи маска значит «не менять».

Не сделано и ждёт решений архитектора (ТЗ §20): чтение и запись тулами `read_settings` / `write_settings` — формат
ответа тула как данные (В1: единая конвенция ответов тулов) и секреты в собственной ленте GUI, которая уходит в браузер
кадрами (В11). До них намерения `read_settings` / `write_settings` — `unavailable`."""
from kernel.modules import STATE_LOADED

from modules.gui import state
from modules.gui.lib import markup
from modules.gui.server.commands import FUNCTION, Refused

KERNEL = 'kernel'
READ_TOOL = 'read_settings'
WRITE_TOOL = 'write_settings'
IS_ALLOWED = 'recognizer_is_tool_allowed'


class SettingsWindow:
    def __init__(self, ctx, server):
        self._ctx = ctx
        self._server = server

    def register(self, commands):
        commands.add('settings_list', FUNCTION, self.settings_list)

    def _allowed(self, tool):
        if not self._ctx.kernel_tool_exists_atomic(tool):
            return False
        verdict = self._server.reach.recognizer(IS_ALLOWED, self._server.activity_id, tool)
        return bool(isinstance(verdict, dict) and verdict.get('allowed'))

    async def settings_list(self, args, command):
        icons = state.CONTRIBUTIONS.settings_icons if state.CONTRIBUTIONS is not None else {}
        files = [{'name': KERNEL, 'kind': KERNEL, 'pending': None, 'icon': None, 'icon_type': None}]
        for info in sorted(self._ctx.kernel_get_modules_atomic(STATE_LOADED), key=lambda item: item.name):
            icon_type, icon = icons.get(info.name, (None, None))
            files.append({'name': info.name, 'kind': 'module', 'pending': None, 'icon': icon, 'icon_type': icon_type})
        return {'files': files, 'read': self._allowed(READ_TOOL), 'write': self._allowed(WRITE_TOOL)}


def mask_for_browser(text):
    """Текст файла настроек → текст для браузера: секреты маской. Текст не TOML — отказ `bad_settings` с местом."""
    try:
        return markup.mask(text)
    except markup.MarkupSyntaxError as error:
        raise Refused('bad_settings', str(error)) from None


def unmask_from_browser(new_text, old_text):
    """Текст из браузера → текст для записи: маска — прежнее значение. Маска без прежнего значения — `secret_missing`."""
    try:
        return markup.unmask(new_text, old_text)
    except markup.MaskWithoutValueError as error:
        raise Refused('secret_missing', str(error)) from None
    except markup.MarkupSyntaxError as error:
        raise Refused('bad_settings', str(error)) from None
