# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Имя аватара (арх §7 «Правило порождения аватара»): каскад «своё имя из настроек → префикс сервера + имя MCP-тула →
имя MCP-тула как есть»; коллизия своего или префиксного имени — ошибка (волю человека авторазводом не подменяем),
автоматического — `mcp_<имя>`, затем `mcp_<имя>1`, `mcp_<имя>2`, …

Имя тула системы — латиница, цифры и `_`, не с цифры (гейт менеджера тулов, арх 044 §2); имя MCP-тула законно
шире (дефис, точка — спека MCP). Знаки вне алфавита заменяются на `_`, ведущая цифра получает `mcp_`.
# CANON-QUESTION: концепт велит «имя тула = имя MCP-тула, 1 в 1», а гейт имён ядра дефис и точку не пропускает —
# временно имя переводится в алфавит системы (`get-weather` → `get_weather`); вопрос в отчёте М1.
"""

AUTO_PREFIX = 'mcp_'
#: Сколько числовых хвостов перебирать: сотня одноимённых тулов разных серверов — далеко за любым законным набором,
#: а бесконечный перебор при сломанном имени (длиннее потолка) крутился бы вечно.
MAX_SUFFIX = 99


def to_system_name(name):
    """Имя MCP-тула или свойства схемы → имя по алфавиту системы (регистр — как был: сравнение в системе без него)."""
    out = ''.join(ch if (ch.isascii() and ch.isalnum()) or ch == '_' else '_' for ch in name)
    if not out or not (out[0].isascii() and out[0].isalpha()):
        out = AUTO_PREFIX + out
    return out


def candidates(server, mcp_name, settings):
    """→ (кортеж имён по очереди, задано ли имя человеком). Человеческое — одно, без перебора."""
    rename = settings.tools.rename.get(server, {}).get(mcp_name)
    if rename:
        return (rename,), True
    prefix = settings.configs.prefix.get(server)
    if prefix:
        return (prefix + to_system_name(mcp_name),), True
    base = to_system_name(mcp_name)
    auto = AUTO_PREFIX + base if not base.startswith(AUTO_PREFIX) else base
    names = [base, auto] if auto != base else [base]
    names.extend(f'{auto}{index}' for index in range(1, MAX_SUFFIX + 1))
    return tuple(names), False
