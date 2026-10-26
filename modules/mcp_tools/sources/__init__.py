# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Конфиги чужих клиентов MCP на этой машине (ТЗ модуля М5; решение Р4: импорт — ссылкой и переключателем).

`ConfigSource` — база: имя (ключ сущности `[imports.<имя>]`), подпись и места файла по ОС. По наследнику на клиента:
LM Studio, Claude Desktop, Claude Code, Cursor, Windsurf, VS Code, Cline, Zed, Continue, Codex, Gemini CLI. Места
считаются от домашней папки и папок приложений, которые дают акты окружения (`HOME` / `USERPROFILE`, `APPDATA`,
`XDG_CONFIG_HOME`) и платформы (`sys.platform`); существование файла — акт `fs.file.exists`. Сам чужой файл при
поиске не читается никогда: найденный клиент становится выключенной сущностью настроек, читать его модуль начнёт,
только когда человек её включит. Новый клиент — наследник и строка в `SOURCES`.
"""
import dataclasses
import os

from kernel.acts import names as act_names
from modules.mcp_tools.transports.base import HINTS

LINUX = 'Linux'
MAC = 'Darwin'
WINDOWS = 'Windows'


@dataclasses.dataclass(frozen=True)
class Places:
    """Папки, от которых считаются места конфигов: домашняя, конфигов приложений, данных приложений Windows."""

    system: str
    home: str
    config: str
    appdata: str

    @property
    def app_support(self):
        """Папка настроек приложений: macOS — `~/Library/Application Support`, Windows — `%APPDATA%`, Linux —
        `$XDG_CONFIG_HOME` (умолчание `~/.config`)."""
        if self.system == MAC:
            return os.path.join(self.home, 'Library', 'Application Support')
        if self.system == WINDOWS:
            return self.appdata
        return self.config


class ConfigSource:
    name = None
    title = None

    def candidates(self, places):
        raise NotImplementedError


class LmStudio(ConfigSource):
    name, title = 'lmstudio', 'LM Studio'

    def candidates(self, places):
        return [os.path.join(places.home, '.lmstudio', 'mcp.json')]


class ClaudeDesktop(ConfigSource):
    name, title = 'claude_desktop', 'Claude Desktop'

    def candidates(self, places):
        return [os.path.join(places.app_support, 'Claude', 'claude_desktop_config.json')]


class ClaudeCode(ConfigSource):
    name, title = 'claude_code', 'Claude Code'

    def candidates(self, places):
        return [os.path.join(places.home, '.claude.json')]


class Cursor(ConfigSource):
    name, title = 'cursor', 'Cursor'

    def candidates(self, places):
        return [os.path.join(places.home, '.cursor', 'mcp.json')]


class Windsurf(ConfigSource):
    name, title = 'windsurf', 'Windsurf'

    def candidates(self, places):
        return [os.path.join(places.home, '.codeium', 'windsurf', 'mcp_config.json')]


class VsCode(ConfigSource):
    name, title = 'vscode', 'VS Code'

    def candidates(self, places):
        return [os.path.join(places.app_support, 'Code', 'User', 'mcp.json')]


class Cline(ConfigSource):
    name, title = 'cline', 'Cline'

    def candidates(self, places):
        return [os.path.join(places.app_support, 'Code', 'User', 'globalStorage', 'saoudrizwan.claude-dev', 'settings',
                             'cline_mcp_settings.json')]


class Zed(ConfigSource):
    name, title = 'zed', 'Zed'

    def candidates(self, places):
        if places.system == WINDOWS:
            return [os.path.join(places.appdata, 'Zed', 'settings.json')]
        return [os.path.join(places.config, 'zed', 'settings.json')]


class Continue(ConfigSource):
    name, title = 'continue', 'Continue'

    def candidates(self, places):
        return [os.path.join(places.home, '.continue', 'config.yaml'),
                os.path.join(places.home, '.continue', 'config.json')]


class Codex(ConfigSource):
    name, title = 'codex', 'OpenAI Codex'

    def candidates(self, places):
        return [os.path.join(places.home, '.codex', 'config.toml')]


class Gemini(ConfigSource):
    name, title = 'gemini', 'Gemini CLI'

    def candidates(self, places):
        return [os.path.join(places.home, '.gemini', 'settings.json')]


SOURCES = tuple(cls() for cls in (LmStudio, ClaudeDesktop, ClaudeCode, Cursor, Windsurf, VsCode, Cline, Zed,
                                  Continue, Codex, Gemini))


def places(ctx):
    """Папки этой машины актами окружения и платформы; домашней нет — `None` (искать негде)."""
    env = ctx.kernel_get_act_atomic(act_names.ENV_GET_ACT_NAME)
    system = ctx.kernel_get_act_atomic(act_names.PLATFORM_ACT_NAME).run(hints=HINTS).value.system

    def get(name):
        value = env.run(name, hints=HINTS).value
        return value if isinstance(value, str) and value else ''
    home = get('USERPROFILE') if system == WINDOWS else get('HOME')
    if not home:
        return None
    config = get('XDG_CONFIG_HOME') or os.path.join(home, '.config')
    appdata = get('APPDATA') or os.path.join(home, 'AppData', 'Roaming')
    return Places(system, home, config, appdata)


def discover(ctx, where):
    """Найденные клиенты → кортеж пар (источник, путь первого существующего файла). Файлы не читаются."""
    if where is None:
        return ()
    exists = ctx.kernel_get_act_atomic(act_names.FS_FILE_EXISTS_ACT_NAME)
    found = []
    for source in SOURCES:
        for path in source.candidates(where):
            if exists.run(path, hints=HINTS).value:
                found.append((source, path))
                break
    return tuple(found)
